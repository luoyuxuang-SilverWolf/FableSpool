use std::{
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    time::Duration,
};

use serde_json::{json, Value};
use tauri::{AppHandle, Manager};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

use crate::{call_engine, ipc_error, run_blocking, Session};

#[derive(Default)]
pub struct State {
    offered: Mutex<Option<Update>>,
    package: Mutex<Option<(String, Vec<u8>)>>,
    progress: Mutex<Value>,
    installing: AtomicBool,
}

struct FlagGuard<'a>(&'a AtomicBool);

impl Drop for FlagGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::Release);
    }
}

fn expected_asset(update: &Update) -> bool {
    let url = &update.download_url;
    let name = format!(
        "/luoyuxuang-SilverWolf/FableSpool/releases/download/v{0}/FableSpool_{0}_x64-setup.exe",
        update.version
    );
    url.scheme() == "https"
        && url.host_str() == Some("github.com")
        && url.username().is_empty()
        && url.password().is_none()
        && url.port().is_none()
        && url.path() == name
        && url.query().is_none()
        && url.fragment().is_none()
}

#[tauri::command]
pub async fn check_update(app: AppHandle) -> Result<Value, Value> {
    let current = app.package_info().version.to_string();
    if cfg!(debug_assertions) {
        return Ok(json!({ "current": current, "available": null, "enabled": false }));
    }
    let state = app.state::<State>();
    if state.installing.load(Ordering::Acquire) {
        return Err(ipc_error("update_busy", "正在处理安装包，请稍候。"));
    }
    let mut offered = app
        .updater_builder()
        .timeout(Duration::from_secs(12))
        .version_comparator(|current, release| {
            release.version > current && release.version.pre.is_empty()
        })
        .build()
        .map_err(|_| ipc_error("update_config", "无法初始化更新检查。"))?
        .check()
        .await
        .map_err(|_| {
            ipc_error(
                "update_check",
                "无法读取 GitHub 更新清单。请检查网络后重试，或手动查看发布页。",
            )
        })?;
    if let Some(update) = offered.as_mut() {
        if !expected_asset(update) {
            return Err(ipc_error(
                "update_asset",
                "更新清单中的安装包与本应用版本或平台不匹配。",
            ));
        }
        update.timeout = Some(Duration::from_secs(30 * 60));
    }
    let result = offered.as_ref().map(|update| {
        json!({
            "version": update.version,
            "notes": update.body,
            "size": update.raw_json["size"],
        })
    });
    let mut saved = state.offered.lock().expect("update offer lock");
    let mut package = state.package.lock().expect("update package lock");
    if package
        .as_ref()
        .is_some_and(|(version, _)| offered.as_ref().map(|offer| &offer.version) != Some(version))
    {
        package.take();
    }
    *saved = offered;
    Ok(json!({ "current": current, "available": result, "enabled": true }))
}

#[tauri::command]
pub fn update_progress(app: AppHandle) -> Value {
    app.state::<State>()
        .progress
        .lock()
        .expect("update progress lock")
        .clone()
}

fn download_error(error: Error) -> Value {
    match error {
        Error::Minisign(_)
        | Error::Base64(_)
        | Error::SignatureUtf8(_)
        | Error::SignedVersionMismatch { .. }
        | Error::MissingSignedVersion => ipc_error(
            "update_signature",
            "安装包签名或版本校验失败。请检查官方发布页。",
        ),
        _ => ipc_error("update_download", "更新下载失败。请检查网络后重试。"),
    }
}

#[tauri::command]
pub async fn install_update(app: AppHandle, version: String) -> Result<(), Value> {
    if cfg!(debug_assertions) {
        return Err(ipc_error(
            "update_config",
            "请使用正式安装版检查和安装更新。",
        ));
    }
    let state = app.state::<State>();
    if state.installing.swap(true, Ordering::AcqRel) {
        return Err(ipc_error("update_busy", "正在处理安装包，请稍候。"));
    }
    let _activity = FlagGuard(&state.installing);
    let update = state
        .offered
        .lock()
        .expect("update offer lock")
        .as_ref()
        .filter(|offer| offer.version == version)
        .cloned()
        .ok_or_else(|| ipc_error("update_missing", "更新记录已过期，请重新检查版本。"))?;
    let cached = state.package.lock().expect("update package lock").take();
    let bytes = if let Some((cached_version, bytes)) = cached.filter(|(saved, _)| saved == &version)
    {
        if update.verify(&bytes).is_ok() {
            bytes
        } else {
            return Err(ipc_error(
                "update_signature",
                &format!("缓存的 {cached_version} 安装包校验失败，请重新下载。"),
            ));
        }
    } else {
        *state.progress.lock().expect("update progress lock") =
            json!({"phase":"downloading","received":0});
        let mut received = 0_u64;
        update
            .download(
                |length, total| {
                    received += length as u64;
                    *state.progress.lock().expect("update progress lock") =
                        json!({"phase":"downloading","received":received,"total":total});
                },
                || {
                    *state.progress.lock().expect("update progress lock") =
                        json!({"phase":"verifying"})
                },
            )
            .await
            .map_err(download_error)?
    };
    *state.progress.lock().expect("update progress lock") = json!({"phase":"preparing"});
    let app = app.clone();
    run_blocking(move || {
        let engine = app.state::<Session>();
        engine.1.store(true, Ordering::Release);
        let _closing = FlagGuard(&engine.1);
        if let Err(error) = call_engine(&app, "prepare_update", json!({}), true) {
            app.state::<State>()
                .package
                .lock()
                .expect("update package lock")
                .replace((version, bytes));
            return Err(error);
        }
        let process = engine.0.lock().expect("engine session lock").take();
        drop(process);
        update.install(&bytes).map_err(|_| {
            ipc_error(
                "update_install",
                "无法启动安装包。可从 GitHub 发布页下载后手动覆盖安装。",
            )
        })
    })
    .await
}
