# FableSpool Windows 客户端

新建任务可选本地模式或 API 模式。在「设置 → 本地模型」下载、暂停或删除权重，检查权重和环境，或用内置图片进行一次本机试跑。「运行环境」提供各生产工具的状态。模型须在本地安装，见 [项目 README](../README.md#本地模型服务)。

0.2.5 使用固定的开发目录、桌面工作区和工具目录。运行环境页显示实际路径和端口，并区分缺少工具、启动中和启动失败。

0.2.4 修复任务刷新、失败恢复入口、打印资产选择与草稿。任务列表按页加载。长时间诊断和导出在后台执行，输出资产在下载时核对清单。帧预览提供加载提示，有原始材质的 GLB 可在模型视窗切换显示。

0.2.2 的混元 Turbo 与标准版提供「高精度」预设。预设会对齐参考图，串行比较三个候选，按轮廓、网格和保形检查决定是否采用细化结果。任务底部的流程图跟随任务配方。选择「3D 打印」可导出 STL、灰模预览和质量报告。选择「完整数字资产」可同时获得 GLB、Blender 母版与纹理。较早版本创建的任务会显示不兼容提示，原工作区仍可由原版本打开。

0.2.0 的生产流程会对照修复前的曲面和部件，复核实际导出的 GLB 与 STL 后再开放下载。诊断结果写入任务的实时日志和导出包里的 quality.json。尺寸件还会检查明确指定的中心通孔。模型卡片分别显示权重校验、环境检查和真实推理结果。

TripoSG 列在本地模型的实验区。开发验证使用独立 Python 环境、固定上游提交和固定权重。PartCrafter 的部件清单与装配验证作为开发试验运行。

## 本机开发

准备 Rust MSVC 工具链、Visual Studio C++ Build Tools、WebView2、Node.js 和具备 PyInstaller 的 Python。双击项目根目录的 `Start FableSpool.cmd` 启动桌面开发版。也可在 PowerShell 中运行以下命令。

```powershell
& ".\Start FableSpool.cmd" check
& ".\Start FableSpool.cmd" build
```

`check` 显示当前项目、工作区和工具路径。双击或运行 `npm.cmd run dev` 会启动已有的内部调试程序，首次缺少程序时会先构建。修改源码后，通过 `build` 更新内部调试程序 `desktop/src-tauri/target/debug/fablespool-desktop.exe`，然后重新启动。直接打开该程序也会使用当前开发根目录的 `data/desktop`。测试可为单次进程设置 `FABLE_DESKTOP_DATA_DIR` 指向隔离目录。

构建中的 `prepare.ps1` 拼装界面、准备 Python 引擎，并从 `data/tools/TripoSR/.venv` 和 ComfyUI 嵌入式 Python 准备几何运行时。环境需要 Python 3.13 x64 及兼容的 ONNX Runtime、scikit-image 和 Pillow。日常桌面任务、加密配置和界面偏好放在 `data/desktop`，Ollama、ComfyUI、Blender 和权重从 `data/tools` 读取。默认导出目录为 `data/desktop/exports`。

旧版构建和先前整理留下的备份放在根目录 `backups`。本机开发流程使用上述入口持续更新。

## 构建 Windows 安装包

在项目根目录执行以下命令。首次构建需要取得 Tauri 的 NSIS 打包工具。

```powershell
npm.cmd --prefix desktop run build:installer
```

安装包生成在 `desktop/src-tauri/target/release/bundle/nsis/`。版本号来自 `desktop/src-tauri/tauri.conf.json`。安装包包含客户端和生产引擎。Ollama、ComfyUI、Blender 和模型权重沿用本机工具目录。

### 首次安装

1. 关闭开发版。将安装包保存到工作区外的普通目录，例如「下载」，从日常 Windows 桌面会话运行安装向导。选择当前账户可写的安装目录，并创建桌面快捷方式。
2. 通过新快捷方式启动。安装版将任务和设置存放在 `%LOCALAPPDATA%\app.fablespool.desktop`，默认模型保存位置是该目录下的 `exports`。用测试模型确认可以打开保存位置并另存到下载目录。
3. 如需接续旧任务，先备份开发工作区的 `data/desktop`。在「设置 → 存储与迁移」中选择旧工作区的 `data/desktop/production`，按迁移预览导入任务和产物。同一 Windows 账户可以按需导入加密的云端配置。单独导出的 ZIP 可从原 `data/desktop/exports` 复制到所需目录。
4. 在「设置 → 存储与迁移」重新定位工具，选择原工作区的 `data/tools`。重启并检查 Ollama、ComfyUI 与 Blender 的状态。可在同一页面设置安装版的默认导出位置。

### 覆盖升级与回退

1. 保留上一个可用安装包。等任务和导出完成，关闭客户端及其引擎，备份安装版用户数据目录。
2. 更新项目版本号，构建并双击新版安装包。保持应用标识 `app.fablespool.desktop`、产品名、发布者和安装范围一致。检测到现有版本时，在安装向导选择「请勿卸载」，沿用原来的安装位置。
3. 从原快捷方式启动，核对任务、模型预览、工具目录、默认导出位置和另存功能。
4. 如果需要回退，先退出新版并保存升级后新增的数据，再用上一版安装包恢复程序。若数据结构已变更，同时恢复对应的升级前备份。

## 验收

1. 打开桌面版，检查「本机引擎已连接」。
2. 点「选择旧数据目录」，选择含 jobs.sqlite3 的工作台数据目录。
3. 选一条已完成记录并导入任务副本，拖动灰模检查旋转和缩放。
4. 点「另存模型 ZIP」，选取输出文件，解包核对文件与任务产物。
5. 关闭并重新打开应用，检查已导入任务仍可预览。

执行 `python -m unittest discover -s tests -q` 运行回归测试。使用
`python tests/blender_asset_acceptance.py <Blender 路径> <新建验收目录>`
验收 Blender 的保真、部件和最终文件回读。使用
`python tests/run_pipeline_acceptance.py <验收目录> <Blender 路径> --freecad <FreeCAD 路径>`
执行 80 × 60 × 100 mm、24 mm 通孔的真实尺寸件任务。该测试会保存任务详情、质量报告和 ZIP。
