# FableSpool Windows 客户端

可在本地或 API 模式生成手办与尺寸件，也可导入 STL、OBJ、GLB 或 3MF，预览原件后运行打印检查和修复。 [本地模型配置](../README.md#本地模型服务)

`desktop/frontend/` 使用 React、TypeScript 和 Vite 构建桌面界面，Three.js 在模型视窗中渲染生成资产和修复项目。Tauri 将界面请求通过标准输入输出传给本机 Python 引擎。

## 设置

- **模型服务**管理云端凭据与服务参数，测试连接。
- **默认模型**选择新建任务的常用模型。
- **本地模型**管理权重下载、校验和试跑。
- **内置工具**按任务类型检测依赖。一键配置会从官方源下载缺少的工具，已收到的数据可在重启后续传。切换设置页时，检测结果和下载进度会保留。也可导入官方 Ollama ZIP 或 ComfyUI 便携 7z，应用会校验并配置。模型权重在「本地模型」页管理。
- **通用**调整日志跟随、任务启动后的面板切换和 A1 热床网格等工作台偏好。
- **外观**调整主题、缩放和任务列表位置。
- **数据**设置导出目录，扫描并迁移旧工作区。
- **归档**查看凭据保存记录，导入或导出早期版本的单任务归档。
- **操作日志**将页面操作、后台操作、耗时和错误类型记录在本机。可导出 ZIP 供开发者排查。
- **关于与更新**查看当前版本、手动检查最新稳定版和下载安装包。

## 本机开发

准备 x64 Rust MSVC 工具链、Visual Studio C++ Build Tools、WebView2、Node.js 22 和 Python 3.13 x64。源码放在较短的路径下，避免 Windows 路径长度限制。首次构建在项目根目录执行以下命令。

```powershell
npm.cmd ci --prefix desktop
npm.cmd ci --prefix desktop/frontend
powershell -NoProfile -ExecutionPolicy Bypass -File desktop/bootstrap-build.ps1
& ".\Start FableSpool.cmd"
& ".\Start FableSpool.cmd" build
& ".\Start FableSpool.cmd" check
```

`check` 显示当前项目、工作区和工具路径。双击或运行 `npm.cmd run dev` 会启动已有的内部调试程序，首次缺少程序时会先构建。修改源码后，通过 `build` 更新内部调试程序 `desktop/src-tauri/target/debug/fablespool-desktop.exe`，然后重新启动。直接打开该程序也会使用当前开发根目录的 `data/desktop`。测试可为单次进程设置 `FABLE_DESKTOP_DATA_DIR` 指向隔离目录。

`bootstrap-build.ps1` 在 `desktop/.build` 安装锁定的构建依赖，并校验来自 python.org 的嵌入式 Python ZIP。打包脚本以此构建 Python 引擎和 CPU 几何运行时。日常桌面任务、加密配置和界面偏好放在 `data/desktop`，Ollama、ComfyUI、Blender 和权重默认从 `data/tools` 读取。默认导出目录为 `data/desktop/exports`。

## 构建 Windows 安装包

在项目根目录执行以下命令。首次构建需要取得 Tauri 的 NSIS 打包工具。

```powershell
npm.cmd --prefix desktop run build:installer:local -- -- --locked
```

安装包生成在 `desktop/src-tauri/target/release/bundle/nsis/`。版本号来自 `desktop/src-tauri/tauri.conf.json`。安装包包含客户端和生产引擎。Ollama、ComfyUI、Blender 和模型权重沿用本机工具目录。

### 签名和发布

正式发布使用与客户端内嵌公钥匹配的 Tauri 私钥。将 `TAURI_SIGNING_PRIVATE_KEY` 设为私钥文件路径或密钥内容，按需设置 `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`。维护者也可以在 GitHub Actions 手动运行 Windows build 并启用 release 选项，由流水线生成草稿。

```powershell
npm.cmd --prefix desktop run build:installer -- -- --locked
powershell -NoProfile -ExecutionPolicy Bypass -File desktop/release-assets.ps1 -Notes docs/release-v0.3.6.md
```

将 `desktop/.build/releases/v0.3.6/` 下的安装包、签名、`latest.json` 和 `SHA256SUMS.txt` 一同附到 `v0.3.6` 草稿。审核附件与升级结果后，将它发布为最新稳定版。后续更新需继续使用同一密钥，并为对应版本生成签名和清单。

### 首次安装

1. 关闭开发版。将安装包保存到工作区外的普通目录，例如「下载」，从日常 Windows 桌面会话运行安装向导。选择当前账户可写的安装目录，并创建桌面快捷方式。
2. 通过新快捷方式启动。安装版将任务和设置存放在 `%LOCALAPPDATA%\app.fablespool.desktop`，默认模型保存位置是该目录下的 `exports`。用测试模型确认可以打开保存位置并另存到下载目录。
3. 如需接续旧任务，先备份开发工作区的 `data/desktop`。在「设置 → 数据」中扫描旧工作区的 `data/desktop/production`，按迁移预览导入任务和产物。同一 Windows 账户可以按需导入加密的云端配置。单独导出的 ZIP 可从原 `data/desktop/exports` 复制到所需目录。
4. 在「设置 → 内置工具」运行一键配置。已有便携环境或模型权重时，可先选择原工作区的 `data/tools`。在「设置 → 数据」可调整安装版的默认导出位置。

### 覆盖升级与回退

从 v0.3.1 开始可以在应用内检查和安装后续稳定版。用户触发安装后，客户端校验签名和版本，检查后台操作，暂停调度并备份任务数据库，再关闭生产引擎。v0.3.0 及以前的版本先按下列步骤覆盖安装一次。

1. 保留上一个可用安装包。等任务和导出完成，关闭客户端及其引擎，备份安装版用户数据目录。
2. 更新项目版本号，构建并双击新版安装包。保持应用标识 `app.fablespool.desktop`、产品名、发布者和安装范围一致。检测到现有版本时，在安装向导选择「请勿卸载」，沿用原来的安装位置。
3. 从原快捷方式启动，核对任务、模型预览、工具目录、默认导出位置和另存功能。
4. 如果需要回退，先退出新版并保存升级后新增的数据，再用上一版安装包恢复程序。若数据结构已变更，同时恢复对应的升级前备份。

## 验收

1. 打开桌面版，在「设置 → 内置工具」运行环境检测。
2. 在「生成」打开一条已完成任务，拖动模型并滚轮缩放。
3. 打开「修复」并导入 STL、OBJ、GLB 或 3MF，确认原件可在分析前预览。
4. 导出已完成任务的模型 ZIP，解包核对文件与任务产物。
5. 关闭并重新打开应用，检查任务和修复项目仍可预览。

执行 `python -B -m unittest discover -s tests -q` 运行回归测试。使用
`python tests/blender_asset_acceptance.py <Blender 路径> <新建验收目录>`
验收 Blender 的保真、部件和最终文件回读。使用
`python tests/run_pipeline_acceptance.py <验收目录> <Blender 路径> --freecad <FreeCAD 路径>`
执行 80 × 60 × 100 mm、24 mm 通孔的真实尺寸件任务。该测试会保存任务详情、质量报告和 ZIP。
