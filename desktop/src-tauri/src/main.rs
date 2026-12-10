#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod updates;

use serde_json::{json, Value};
use std::{
    fs,
    io::{self, BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Mutex, TryLockError,
    },
    thread,
    time::{Duration, Instant},
};
use tauri::{AppHandle, Manager, WebviewWindowBuilder};
use tauri_plugin_dialog::DialogExt;

type Roundtrip = (Value, mpsc::Sender<io::Result<Value>>);

struct Engine {
    process: Child,
    requests: Option<mpsc::Sender<Roundtrip>>,
    request_id: u64,
}

struct Workspace(PathBuf);

#[cfg(debug_assertions)]
fn development_workspace() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(2)
        .expect("FableSpool project directory")
        .join("data")
        .join("desktop")
}

#[cfg(windows)]
fn show_startup_error(message: &str) {
    #[link(name = "user32")]
    extern "system" {
        fn MessageBoxW(owner: isize, text: *const u16, caption: *const u16, flags: u32) -> i32;
    }
    let text: Vec<u16> = message.encode_utf16().chain(std::iter::once(0)).collect();
    let caption: Vec<u16> = "FableSpool"
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect();
    // Both UTF-16 strings stay alive until the synchronous dialog closes.
    unsafe { MessageBoxW(0, text.as_ptr(), caption.as_ptr(), 0x10) };
}

impl Engine {
    fn start(app: &AppHandle) -> Result<Self, String> {
        let resource_dir = app.path().resource_dir().map_err(|e| e.to_string())?;
        let executable = resource_dir.join("engine").join("fablespool-engine.exe");
        #[cfg(debug_assertions)]
        let executable = if executable.is_file() {
            executable
        } else {
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("engine-payload")
                .join("fablespool-engine")
                .join("fablespool-engine.exe")
        };
        let state = app.state::<Workspace>();
        let workspace = &state.0;
        let mut command = Command::new(executable);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut process = command
            .env("TMP", workspace.join("temp"))
            .env("TEMP", workspace.join("temp"))
            .env(
                "FABLESPOOL_STARTUP_GATE",
                if app.get_webview_window("main").is_none() {
                    "1"
                } else {
                    "0"
                },
            )
            .env(
                "FABLESPOOL_APP_VERSION",
                app.package_info().version.to_string(),
            )
            .arg("--workspace")
            .arg(workspace.join("imported"))
            .arg("--production-workspace")
            .arg(workspace)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .map_err(|_| "生产引擎无法启动，请重新运行安装包或检查开发构建。".to_string())?;
        let mut input = process.stdin.take().expect("piped engine input");
        let mut output = BufReader::new(process.stdout.take().expect("piped engine output"));
        let (requests, work) = mpsc::channel::<Roundtrip>();
        thread::spawn(move || {
            for (message, reply_to) in work {
                let response = (|| {
                    serde_json::to_writer(&mut input, &message)?;
                    input.write_all(b"\n")?;
                    input.flush()?;
                    let mut line = String::new();
                    if output.read_line(&mut line)? == 0 {
                        return Err(io::Error::from(io::ErrorKind::UnexpectedEof));
                    }
                    let reply: Value = serde_json::from_str(&line)?;
                    if reply.get("request_id").is_some()
                        && reply["request_id"] != message["request_id"]
                    {
                        return Err(io::Error::new(
                            io::ErrorKind::InvalidData,
                            "wrong engine reply",
                        ));
                    }
                    Ok(reply)
                })();
                let failed = response.is_err();
                let _ = reply_to.send(response);
                if failed {
                    break;
                }
            }
        });
        Ok(Self {
            process,
            requests: Some(requests),
            request_id: 0,
        })
    }

    fn call(&mut self, op: &str, args: Value) -> io::Result<Value> {
        self.request_id += 1;
        let (send, receive) = mpsc::channel();
        self.requests
            .as_ref()
            .expect("open engine request channel")
            .send((
                json!({ "op": op, "args": args, "request_id": self.request_id }),
                send,
            ))
            .map_err(|_| io::Error::from(io::ErrorKind::BrokenPipe))?;
        match receive.recv_timeout(Duration::from_secs(20)) {
            Ok(reply) => reply,
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                Err(io::Error::from(io::ErrorKind::BrokenPipe))
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                let _ = self.process.kill();
                Err(io::Error::from(io::ErrorKind::TimedOut))
            }
        }
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.requests.take();
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            match self.process.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) => thread::sleep(Duration::from_millis(50)),
                Err(_) => break,
            }
        }
        let _ = self.process.kill();
        let _ = self.process.wait();
    }
}

#[derive(Default)]
struct Session(Mutex<Option<Engine>>, AtomicBool);

fn ipc_error(code: &str, message: &str) -> Value {
    json!({"code": code, "message": message, "error": message, "retriable": code == "engine_busy"})
}

fn call(app: &AppHandle, op: &str, args: Value) -> Result<Value, Value> {
    call_engine(app, op, args, false)
}

fn call_engine(
    app: &AppHandle,
    op: &str,
    args: Value,
    preparing_update: bool,
) -> Result<Value, Value> {
    let state = app.state::<Session>();
    let queued_at = Instant::now();
    let mut session = loop {
        match state.0.try_lock() {
            Ok(session) => break session,
            Err(TryLockError::WouldBlock) if queued_at.elapsed() < Duration::from_secs(4) => {
                thread::sleep(Duration::from_millis(20));
            }
            Err(TryLockError::WouldBlock) => {
                return Err(ipc_error(
                    "engine_busy",
                    "生产引擎正在响应其他请求。此次请求尚未发送，请稍后重试。",
                ));
            }
            Err(TryLockError::Poisoned(_)) => {
                return Err(ipc_error("engine_unavailable", "生产引擎会话不可用。"));
            }
        }
    };
    if state.1.load(Ordering::Acquire) && !preparing_update {
        return Err(ipc_error(
            "update_installing",
            "正在安装更新，请等待 FableSpool 重新打开。",
        ));
    }
    if session.is_none() {
        *session =
            Some(Engine::start(app).map_err(|error| ipc_error("engine_unavailable", &error))?);
    }
    let reply = match session.as_mut().expect("initialized engine").call(op, args) {
        Ok(reply) => reply,
        Err(error) => {
            *session = None;
            let code = if error.kind() == io::ErrorKind::TimedOut {
                "engine_timeout"
            } else {
                "engine_disconnected"
            };
            return Err(ipc_error(code, "生产引擎响应中断，操作结果可能未能确认。"));
        }
    };
    if let Some(error) = reply["error"].as_str() {
        return Err(reply
            .get("error_info")
            .cloned()
            .unwrap_or_else(|| ipc_error("invalid_request", error)));
    }
    Ok(reply["result"].clone())
}

async fn run_blocking<T: Send + 'static>(
    work: impl FnOnce() -> Result<T, Value> + Send + 'static,
) -> Result<T, Value> {
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|error| ipc_error("engine_unavailable", &error.to_string()))?
}

fn start_operation(app: &AppHandle, operation: &str, arguments: Value) -> Result<Value, Value> {
    call(
        app,
        "operation_start",
        json!({ "operation": operation, "arguments": arguments }),
    )
}

fn allow_assets(
    app: &AppHandle,
    paths: impl Iterator<Item = impl AsRef<std::path::Path>>,
) -> Result<(), Value> {
    let scope = app.asset_protocol_scope();
    for path in paths {
        scope
            .allow_file(path)
            .map_err(|error| ipc_error("asset_access_failed", &error.to_string()))?;
    }
    Ok(())
}

#[tauri::command]
async fn engine_operation_status(app: AppHandle, id: String) -> Result<Value, Value> {
    run_blocking(move || {
        let reply = call(&app, "operation_status", json!({ "identifier": id }))?;
        if let Some(assets) = reply["value"]["assets"].as_object() {
            allow_assets(&app, assets.values().filter_map(Value::as_str))?;
        }
        Ok(reply)
    })
    .await
}

fn allow_preview(app: &AppHandle, job: &Value) -> Result<(), Value> {
    let paths = ["model_path", "poster_path"]
        .into_iter()
        .filter_map(|name| job[name].as_str());
    allow_assets(app, paths)
}

#[tauri::command]
async fn engine_status(app: AppHandle) -> Result<Value, Value> {
    run_blocking(move || {
        let status = call(&app, "status", json!({}))?;
        if status["protocol"] != 1 {
            return Err(ipc_error(
                "engine_protocol_mismatch",
                "桌面端与生产引擎的接口版本不匹配。",
            ));
        }
        if let Some(imports) = status["imports"].as_array() {
            for job in imports {
                allow_preview(&app, job)?;
            }
        }
        Ok(status)
    })
    .await
}

#[tauri::command]
async fn choose_source(app: AppHandle) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let Some(directory) = app
            .dialog()
            .file()
            .set_title("选择旧工作台的 data 目录")
            .blocking_pick_folder()
        else {
            return Ok(None);
        };
        let directory = directory
            .into_path()
            .map_err(|error| ipc_error("invalid_request", &error.to_string()))?;
        start_operation(&app, "select_source", json!({ "directory": directory })).map(Some)
    })
    .await
}

#[tauri::command]
async fn import_job(app: AppHandle, id: String) -> Result<Value, Value> {
    run_blocking(move || {
        let job = call(&app, "import_job", json!({ "identifier": id }))?;
        allow_preview(&app, &job)?;
        Ok(job)
    })
    .await
}

#[tauri::command]
async fn workbench_request(
    app: AppHandle,
    path: String,
    body: Option<Value>,
) -> Result<Value, Value> {
    run_blocking(move || {
        let route = path.split('?').next().unwrap_or(&path);
        let background = matches!(
            route,
            "/api/diagnostics" | "/api/diagnostics/repair" | "/api/cloud-settings/test"
        ) || route == "/api/repair/from-job"
            || (body.is_some()
                && (route == "/api/jobs"
                    || (route.starts_with("/api/jobs/")
                        && (route.ends_with("/retry") || route.ends_with("/clone")))))
            || (route.starts_with("/api/repair/")
                && ["/analyze", "/apply", "/adopt", "/rollback"]
                    .iter()
                    .any(|&action| route.ends_with(action)))
            || (route.starts_with("/api/local-models/")
                && (route.ends_with("/probe") || route.ends_with("/smoke")));
        let arguments = json!({ "path": path, "body": body });
        if background {
            return start_operation(&app, "workbench", arguments);
        }
        let reply = call(&app, "workbench", arguments)?;
        if let Some(assets) = reply["assets"].as_object() {
            allow_assets(&app, assets.values().filter_map(Value::as_str))?;
        }
        Ok(reply)
    })
    .await
}

#[tauri::command]
async fn choose_repair_model(app: AppHandle) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let Some(file) = app
            .dialog()
            .file()
            .set_title("导入打印修复模型")
            .add_filter("3D 模型", &["stl", "obj", "glb", "3mf"])
            .blocking_pick_file()
        else {
            return Ok(None);
        };
        let source = file
            .into_path()
            .map_err(|error| ipc_error("repair_import_failed", &error.to_string()))?;
        start_operation(&app, "repair_import", json!({ "source": source })).map(Some)
    })
    .await
}

#[tauri::command]
async fn choose_tools(app: AppHandle) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let Some(folder) = file_picker(&app)
            .set_title("选择本机 tools 文件夹")
            .blocking_pick_folder()
        else {
            return Ok(None);
        };
        let directory = folder
            .into_path()
            .map_err(|error| ipc_error("invalid_request", &error.to_string()))?;
        call(&app, "select_tools", json!({ "directory": directory })).map(Some)
    })
    .await
}

#[tauri::command]
async fn choose_tool_archive(app: AppHandle) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let Some(file) = file_picker(&app)
            .set_title("选择 Ollama ZIP 或 ComfyUI 便携 7z")
            .add_filter("官方工具包", &["zip", "7z"])
            .blocking_pick_file()
        else {
            return Ok(None);
        };
        let source = file
            .into_path()
            .map_err(|error| ipc_error("invalid_request", &error.to_string()))?;
        start_operation(&app, "install_tool_archive", json!({ "source": source })).map(Some)
    })
    .await
}

#[tauri::command]
async fn record_activity(app: AppHandle, events: Vec<Value>) -> Result<(), Value> {
    run_blocking(move || call(&app, "activity_events", json!({ "events": events })).map(|_| ()))
        .await
}

#[tauri::command]
async fn activity_preview(
    app: AppHandle,
    component: Option<String>,
    errors_only: Option<bool>,
    case_id: Option<String>,
) -> Result<Value, Value> {
    run_blocking(move || {
        call(&app, "activity_preview", json!({
            "component": component, "errors_only": errors_only.unwrap_or(false), "case_id": case_id
        }))
    })
    .await
}

#[tauri::command]
async fn export_activity(app: AppHandle, case_id: Option<String>) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let filename = if case_id.is_some() {
            "FableSpool-diagnostic.zip"
        } else {
            "FableSpool-activity.zip"
        };
        let Some(destination) = pick_export_destination(&app, filename, true)? else {
            return Ok(None);
        };
        start_operation(
            &app,
            "export_activity",
            json!({ "destination": destination, "case_id": case_id }),
        )
        .map(Some)
    })
    .await
}

#[tauri::command]
async fn export_startup_failure(app: AppHandle, code: Option<String>) -> Result<bool, Value> {
    run_blocking(move || {
        let known_code = match code.as_deref() {
            Some("engine_busy") => "engine_busy",
            Some("engine_disconnected") => "engine_disconnected",
            Some("engine_timeout") => "engine_timeout",
            Some("engine_unavailable") => "engine_unavailable",
            Some("engine_io") => "engine_io",
            Some("startup_not_ready") => "startup_not_ready",
            Some("main_window_failed") => "main_window_failed",
            _ => "startup_check_failed",
        };
        let at = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let selected = file_picker(&app)
            .set_title("导出启动日志")
            .set_file_name(format!("FableSpool-startup-{at}.txt"))
            .add_filter("启动日志", &["txt"])
            .blocking_save_file();
        let Some(selected) = selected else {
            return Ok(false);
        };
        let mut path = selected
            .into_path()
            .map_err(|_| ipc_error("export_location_failed", "无法读取日志保存位置。"))?;
        if path.extension().is_none() {
            path.set_extension("txt");
        }
        if !path.extension().and_then(|ext| ext.to_str()).is_some_and(|ext| ext.eq_ignore_ascii_case("txt")) {
            return Err(ipc_error("export_location_failed", "请选择 TXT 日志文件。"));
        }
        let report = format!(
            "FableSpool 启动诊断\n客户端版本 {}\n记录时间（Unix 秒）{at}\n启动检查错误 {known_code}\n启动检查未能从桌面引擎取得诊断记录。\n",
            app.package_info().version,
        );
        fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(path)
            .and_then(|mut file| file.write_all(report.as_bytes()))
            .map_err(|_| ipc_error("export_location_failed", "无法保存启动日志，请使用新的文件名和可写目录。"))?;
        Ok(true)
    })
    .await
}

#[tauri::command]
async fn choose_blender(app: AppHandle, folder: Option<bool>) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let picker = file_picker(&app);
        let selected = if folder.unwrap_or(false) {
            picker
                .set_title("选择 Blender 安装文件夹")
                .blocking_pick_folder()
        } else {
            picker
                .set_title("选择 Blender 可执行文件")
                .add_filter("可执行文件", &["exe"])
                .blocking_pick_file()
        };
        let Some(selected) = selected else {
            return Ok(None);
        };
        let source = selected
            .into_path()
            .map_err(|error| ipc_error("invalid_request", &error.to_string()))?;
        call(&app, "select_blender", json!({ "source": source })).map(Some)
    })
    .await
}

#[tauri::command]
async fn choose_startup_folder(app: AppHandle, tool: String) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let (title, command) = match tool.as_str() {
            "freecad" => ("选择 FreeCAD 安装文件夹", "select_freecad"),
            "ollama_models" => ("选择 Ollama 模型存放文件夹", "select_ollama_models"),
            _ => return Err(ipc_error("invalid_request", "请选择受支持的目录类型。")),
        };
        let Some(folder) = file_picker(&app).set_title(title).blocking_pick_folder() else {
            return Ok(None);
        };
        let source = folder
            .into_path()
            .map_err(|_| ipc_error("invalid_request", "无法读取所选目录。"))?;
        call(&app, command, json!({ "source": source })).map(Some)
    })
    .await
}

#[tauri::command]
async fn migration_source(app: AppHandle) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let Some(folder) = app
            .dialog()
            .file()
            .set_title("选择旧工作台的 data 目录")
            .blocking_pick_folder()
        else {
            return Ok(None);
        };
        let directory = folder
            .into_path()
            .map_err(|error| ipc_error("invalid_request", &error.to_string()))?;
        start_operation(&app, "migration_scan", json!({ "directory": directory })).map(Some)
    })
    .await
}

#[tauri::command]
async fn migration_action(
    app: AppHandle,
    action: String,
    args: Option<Value>,
) -> Result<Value, Value> {
    run_blocking(move || {
        let operation = match action.as_str() {
            "status" => "migration_status",
            "start" => "migration_start",
            "resume" => "migration_resume",
            "rollback" => "migration_rollback",
            "discard" => "migration_discard",
            _ => return Err(ipc_error("invalid_request", "迁移操作无效。")),
        };
        let arguments = args.unwrap_or_else(|| json!({}));
        if action == "status" {
            call(&app, operation, arguments)
        } else {
            start_operation(&app, operation, arguments)
        }
    })
    .await
}

#[tauri::command]
async fn open_provider(app: AppHandle, url: String) -> Result<(), Value> {
    run_blocking(move || call(&app, "open_provider", json!({ "url": url })).map(|_| ())).await
}

fn suggested_filename(filename: &str) -> String {
    let sanitized: String = filename
        .chars()
        .take(100)
        .map(|c| {
            if c.is_control() || "<>:\"/\\|?*".contains(c) {
                '_'
            } else {
                c
            }
        })
        .collect();
    let name = sanitized.trim_matches([' ', '.']);
    if name.is_empty() {
        "FableSpool".into()
    } else {
        name.into()
    }
}

fn file_picker(app: &AppHandle) -> tauri_plugin_dialog::FileDialogBuilder<tauri::Wry> {
    let picker = app.dialog().file();
    match app
        .get_webview_window("startup")
        .or_else(|| app.get_webview_window("main"))
    {
        Some(window) => picker.set_parent(&window),
        None => picker,
    }
}

fn pick_export_destination(
    app: &AppHandle,
    filename: &str,
    bundle: bool,
) -> Result<Option<PathBuf>, Value> {
    let logs = matches!(
        filename,
        "FableSpool-diagnostic.zip" | "FableSpool-activity.zip"
    );
    let suffix = filename
        .rsplit_once('.')
        .map(|(_, ext)| ext.to_ascii_lowercase());
    let format = match (bundle, suffix.as_deref()) {
        (true, _) => Some(("ZIP 压缩包", "zip")),
        (_, Some("stl")) => Some(("STL 模型", "stl")),
        (_, Some("3mf")) => Some(("3MF 模型", "3mf")),
        _ => None,
    };
    let basename = if let (Some(suffix), Some((_, extension))) = (suffix.as_deref(), format) {
        if suffix == extension {
            &filename[..filename.len() - suffix.len() - 1]
        } else {
            filename
        }
    } else {
        filename
    };
    let suggested = suggested_filename(basename);
    let picker = file_picker(app);
    let picker = if logs {
        picker.set_title("导出日志")
    } else {
        let location = call(app, "export_location", json!({}))?;
        let directory = location["path"]
            .as_str()
            .ok_or_else(|| ipc_error("export_location_failed", "无法读取模型保存目录。"))?;
        picker.set_title("另存模型资产").set_directory(directory)
    };
    let picker = match format {
        Some((label, extension)) => picker
            .add_filter(label, &[extension])
            .set_file_name(format!("{suggested}.{extension}")),
        None => picker.set_file_name(suggested),
    };
    let Some(file) = picker.blocking_save_file() else {
        return Ok(None);
    };
    let mut destination = file
        .into_path()
        .map_err(|error| ipc_error("export_location_failed", &error.to_string()))?;
    if let (None, Some((_, extension))) = (destination.extension(), format) {
        destination.set_extension(extension);
    }
    Ok(Some(destination))
}

#[tauri::command]
async fn export_location(app: AppHandle) -> Result<Value, Value> {
    run_blocking(move || call(&app, "export_location", json!({}))).await
}

#[tauri::command]
async fn open_export_location(app: AppHandle) -> Result<(), Value> {
    run_blocking(move || {
        let location = call(&app, "export_location", json!({}))?;
        let folder = location["path"]
            .as_str()
            .ok_or_else(|| ipc_error("export_location_failed", "无法读取模型保存目录。"))?;
        open_folder(folder).map_err(|error| ipc_error("export_location_failed", &error))
    })
    .await
}

#[cfg(windows)]
fn open_folder(folder: &str) -> Result<(), String> {
    use windows::{
        core::{w, PCWSTR},
        Win32::{
            System::Com::{
                CoInitializeEx, CoUninitialize, COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE,
            },
            UI::{
                Shell::{
                    ShellExecuteExW, SEE_MASK_FLAG_NO_UI, SEE_MASK_NOASYNC, SHELLEXECUTEINFOW,
                },
                WindowsAndMessaging::SW_SHOWNORMAL,
            },
        },
    };

    let path: Vec<u16> = folder.encode_utf16().chain(std::iter::once(0)).collect();
    let mut launch = SHELLEXECUTEINFOW {
        cbSize: std::mem::size_of::<SHELLEXECUTEINFOW>() as u32,
        fMask: SEE_MASK_FLAG_NO_UI | SEE_MASK_NOASYNC,
        lpVerb: w!("open"),
        lpFile: PCWSTR(path.as_ptr()),
        nShow: SW_SHOWNORMAL.0,
        ..Default::default()
    };
    let open = unsafe {
        CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE)
            .ok()
            .map_err(|error| {
                format!(
                    "无法初始化 Windows 文件夹接口（{}）。\n{folder}",
                    error.code()
                )
            })?;
        let result = ShellExecuteExW(&mut launch);
        CoUninitialize();
        result
    };
    open.map_err(|error| {
        format!(
            "Windows 无法打开模型保存位置（{}）。可复制路径到资源管理器地址栏。\n{folder}",
            error.code()
        )
    })
}

#[cfg(not(windows))]
fn open_folder(_: &str) -> Result<(), String> {
    Err("模型保存位置入口适用于 Windows。".into())
}

#[tauri::command]
async fn configure_export_location(app: AppHandle, reset: bool) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        if reset {
            return call(&app, "configure_export_location", json!({})).map(Some);
        }
        let initial = call(&app, "export_location", json!({})).ok();
        let picker = app.dialog().file().set_title("选择默认导出文件夹");
        let picker = match initial.as_ref().and_then(|value| value["path"].as_str()) {
            Some(path) => picker.set_directory(path),
            None => picker,
        };
        let Some(folder) = picker.blocking_pick_folder() else {
            return Ok(None);
        };
        let folder = folder
            .into_path()
            .map_err(|error| ipc_error("export_location_failed", &error.to_string()))?;
        call(
            &app,
            "configure_export_location",
            json!({ "folder": folder }),
        )
        .map(Some)
    })
    .await
}

#[tauri::command]
async fn save_asset(
    app: AppHandle,
    path: String,
    filename: String,
) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let bundle =
            path.ends_with("/bundle") || path.ends_with("/backup") || path.ends_with("/parts.zip");
        let Some(destination) = pick_export_destination(&app, &filename, bundle)? else {
            return Ok(None);
        };
        start_operation(
            &app,
            "save_asset",
            json!({ "path": path, "destination": destination }),
        )
        .map(Some)
    })
    .await
}

#[tauri::command]
async fn export_zip(app: AppHandle, id: String, filename: String) -> Result<Option<Value>, Value> {
    run_blocking(move || {
        let Some(destination) = pick_export_destination(&app, &filename, true)? else {
            return Ok(None);
        };
        start_operation(
            &app,
            "save_bundle",
            json!({ "identifier": id, "destination": destination }),
        )
        .map(Some)
    })
    .await
}

fn build_window(app: &AppHandle, label: &str) -> tauri::Result<tauri::WebviewWindow> {
    let config = app
        .config()
        .app
        .windows
        .iter()
        .find(|window| window.label == label)
        .expect("window configuration");
    let window = WebviewWindowBuilder::from_config(app, config)?
        .data_directory(app.state::<Workspace>().0.join("webview"))
        .on_navigation(|url| {
            #[cfg(debug_assertions)]
            if matches!(
                (url.scheme(), url.host_str()),
                ("http", Some("localhost" | "127.0.0.1"))
            ) {
                return true;
            }
            matches!(
                (url.scheme(), url.host_str()),
                ("http" | "https", Some("tauri.localhost")) | ("tauri", Some("localhost"))
            )
        })
        .build()?;
    if label == "startup" {
        if let Some(monitor) = window.current_monitor()?.or(window.primary_monitor()?) {
            let area = monitor.work_area();
            let scale = monitor.scale_factor();
            let width = (config.width * scale).round().min(area.size.width as f64) as u32;
            let height = (config.height * scale).round().min(area.size.height as f64) as u32;
            window.set_size(tauri::PhysicalSize::new(width, height))?;
            window.set_position(tauri::PhysicalPosition::new(
                area.position.x + ((area.size.width - width) / 2) as i32,
                area.position.y + ((area.size.height - height) / 2) as i32,
            ))?;
        }
        window.show()?;
        window.set_focus()?;
    }
    Ok(window)
}

#[tauri::command]
async fn finish_startup(app: AppHandle, window: tauri::WebviewWindow) -> Result<(), Value> {
    if window.label() != "startup" {
        return Err(ipc_error("invalid_request", "只能在启动窗口完成环境检查。"));
    }
    run_blocking(move || {
        let reply = call(&app, "workbench", json!({ "path": "/api/startup" }))?;
        if reply["value"]["phase"] != "ready" {
            return Err(ipc_error("startup_not_ready", "环境尚未通过检查。"));
        }
        let (sender, receiver) = std::sync::mpsc::channel();
        let handle = app.clone();
        app.run_on_main_thread(move || {
            let result = (|| -> tauri::Result<()> {
                if handle.get_webview_window("startup").is_none() {
                    return Ok(());
                }
                if handle.get_webview_window("main").is_none() {
                    build_window(&handle, "main")?;
                }
                window.close()
            })();
            let _ = sender.send(result);
        })
        .map_err(|_| ipc_error("main_window_failed", "无法初始化主窗口，请重新检查。"))?;
        receiver
            .recv()
            .map_err(|_| ipc_error("main_window_failed", "无法初始化主窗口，请重新检查。"))?
            .map_err(|_| ipc_error("main_window_failed", "无法打开主窗口，请重新检查。"))
    })
    .await
}

fn main() {
    #[cfg(debug_assertions)]
    let workspace = {
        let path = match std::env::var_os("FABLE_DESKTOP_DATA_DIR") {
            Some(value) if !value.is_empty() => PathBuf::from(value),
            _ => development_workspace(),
        };
        let temp = path.join("temp");
        if !path.is_absolute() || fs::create_dir_all(&temp).is_err() {
            #[cfg(windows)]
            show_startup_error(
                "无法打开开发工作区。请通过 Start FableSpool.cmd 启动，或检查指定目录。",
            );
            return;
        }
        std::env::set_var("TMP", &temp);
        std::env::set_var("TEMP", &temp);
        path
    };
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app
                .get_webview_window("main")
                .or_else(|| app.get_webview_window("startup"))
            {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Session::default())
        .manage(updates::State::default())
        .setup(move |app| {
            #[cfg(not(debug_assertions))]
            let workspace = {
                let path = app.path().app_local_data_dir()?;
                fs::create_dir_all(path.join("temp")).map_err(|error| {
                    io::Error::new(
                        error.kind(),
                        format!("无法打开数据目录 {}（{error}）", path.display()),
                    )
                })?;
                path
            };
            app.manage(Workspace(workspace));
            let window = build_window(app.handle(), "startup");
            if let Err(error) = window {
                let message = format!("FableSpool 无法初始化窗口。\n{error}");
                eprintln!("{message}");
                #[cfg(windows)]
                show_startup_error(&message);
                app.handle().exit(1);
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            engine_status,
            choose_source,
            import_job,
            export_zip,
            workbench_request,
            engine_operation_status,
            choose_tools,
            choose_tool_archive,
            record_activity,
            activity_preview,
            export_activity,
            export_startup_failure,
            finish_startup,
            choose_blender,
            choose_startup_folder,
            choose_repair_model,
            migration_source,
            migration_action,
            save_asset,
            export_location,
            open_export_location,
            configure_export_location,
            open_provider,
            updates::check_update,
            updates::install_update,
            updates::update_progress
        ])
        .build(tauri::generate_context!());
    let app = match app {
        Ok(app) => app,
        Err(error) => {
            let message = format!("FableSpool 无法启动。\n{error}");
            eprintln!("{message}");
            #[cfg(windows)]
            show_startup_error(&message);
            std::process::exit(1);
        }
    };
    app.run(|app, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            let state = app.state::<Session>();
            if let Ok(mut session) = state.0.try_lock() {
                session.take();
            };
        }
    });
}
