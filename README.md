<div align="center">

<img src="desktop/frontend/public/app-mark.png" alt="FableSpool Logo" width="72" height="72" />

# FableSpool

**面向 Windows x64 的开源桌面应用，用于从参考图生成 3D 模型、创建参数化零件，并在切片前检查和修复网格。**

[![Latest Release](https://img.shields.io/github/v/release/luoyuxuang-SilverWolf/FableSpool?style=flat-square&label=Release&color=0969da)](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/latest)
[![Windows Build](https://img.shields.io/github/actions/workflow/status/luoyuxuang-SilverWolf/FableSpool/windows.yml?branch=main&style=flat-square&label=Windows%20Build)](https://github.com/luoyuxuang-SilverWolf/FableSpool/actions/workflows/windows.yml)
![Platform Windows x64](https://img.shields.io/badge/Platform-Windows%20x64-0078D4?style=flat-square)
[![MIT License](https://img.shields.io/badge/License-MIT-2ea043?style=flat-square)](LICENSE)

[**下载 Windows x64 安装包 (v0.3.7)**](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/download/v0.3.7/FableSpool_0.3.7_x64-setup.exe) · [**GitHub Release**](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/latest) · [**SHA-256 校验清单**](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/download/v0.3.7/SHA256SUMS.txt) · [**MIT 许可证**](LICENSE) · [**第三方许可说明**](THIRD_PARTY_NOTICES.md)

<br />

<img src="docs/assets/generate-local-complete.jpg" alt="FableSpool 模型生成工作台实机截图（本地高精度流程）" width="100%" />

<sub>实机界面截图：「模型生成」工作台本地高精度完成态（Hunyuan3D-2mv Turbo 三维灰模预览、多候选轮廓 IoU 优选、8 阶段管线与一键送修入口）</sub>

</div>

FableSpool 在同一客户端顶部集成 **「模型生成」** 与 **「3D 打印修复」** 两个独立工作台：你可以直接从参考图生成手办、按尺寸参数生成 CAD 零件，也可以单独导入已有网格做拓扑检查与保形修复；完成生成的模型（含已产出原始几何 `raw.glb` 的部分中断任务）还可一键 **「送去修复」**。打印准备流程以导出经回读校验的模型并交由 Bambu Studio 等切片软件完成切片与打印收尾。

---

## 从哪里开始

根据手头的素材与目标用途选择工作路径，并只安装对应路径所需的外部工具：

| 你的起点 | 典型操作 | 需准备的外部依赖 | 主要交付结果 |
| --- | --- | --- | --- |
| **从参考图生成手办** | 在「模型生成」选择本地或云端 API 模式，填写描述、尺寸与公差，上传正面图（必填）及可选侧背参考图后提交 | **本地**：Blender 4.3+、Ollama（`qwen2.5:3b`）、ComfyUI Windows 便携版与所选混元权重<br>**云端 API**：服务商凭据、Blender 4.3+，以及对应路线的规划服务（本地 Ollama 或云端百炼） | **打印交付**：毫米单位 `model.stl`、灰模预览 `preview.glb`、`quality.json` 与预览图<br>**云端数字资产**：`asset.glb`、可编辑 `model.blend`、报告与预览图 |
| **已有模型送修** | 在「3D 打印修复」导入本机 `STL`、`OBJ`、`GLB` 或 `3MF`（≤ 256 MiB），或从生成任务点击「送去修复」，运行诊断、对比候选并采用合适版本 | **仅需 Blender 4.3+**（无需 GPU 推理环境、Ollama 或 ComfyUI） | 已采用版本的打印用 `STL`、多部件 `3MF`、分件 `ZIP`，或含原件与校验值的项目备份 `ZIP` |
| **创建参数化尺寸件** | 在「模型生成」切换尺寸件，输入长、宽、高与公差（当前内置宏支持矩形件与可选中心通孔），由 FreeCAD 建模并经 Blender 检查 | **FreeCAD**、**Blender 4.3+**，以及所选模式使用的规划服务（本地 Ollama 或云端百炼） | FreeCAD 工程 `part.FCStd`、CAD 交换格式 `part.step`，以及对应网格与质量产物 |

### 交付物与文件用途说明

不同工作路径的资产清单由后端任务配方决定（详见 [`fablespool/artifacts.py`](fablespool/artifacts.py)），请按实际用途选用对应文件：

- **3D 打印交付（本地手办默认 / 云端打印模型）**：`model.stl` 为毫米单位的最终切片打印网格；`preview.glb` 仅供工作台与三维查看器做灰模预览，不作为切片输入；附带几何报告 `quality.json` 与多向预览渲染图。
- **数字资产交付（云端手办可选）**：输出 `asset.glb` 与可编辑场景 `model.blend`；贴图（`texture.png` 或保留云端原贴图）及骨骼绑定按模型能力与用户选项生成。Tripo P2 路线额外保留四边面 `raw.fbx` 原件。
- **CAD 参数化零件**：交付可继续参数化修改的 `part.FCStd` 与通用 CAD 交换文件 `part.step`，同时生成网格与检测报告。
- **修复工作台导出**：从已采用版本导出单件 `STL`、保留部件相对坐标的 `3MF`、带组装顺序清单的分件 `ZIP`，或完整项目备份 `ZIP`。生成任务也可点击「保存模型（ZIP）」打包该任务已发布的全部文件。

---

## 安装与首次运行

1. **下载并运行安装包**
   前往 [v0.3.7 Release](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/tag/v0.3.7) 下载 [`FableSpool_0.3.7_x64-setup.exe`](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/download/v0.3.7/FableSpool_0.3.7_x64-setup.exe)（Windows x64 NSIS 安装包，约 67.9 MiB，内置桌面界面、Python 生产引擎与 CPU 几何运行时）。可对照 [`SHA256SUMS.txt`](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/download/v0.3.7/SHA256SUMS.txt) 核验安装包 SHA-256。
2. **在启动浮窗完成环境检查**
   客户端每次启动时会检查本地服务、模型和工具，并尝试配置可以自动处理的依赖。Blender 和 FreeCAD 任一就绪即可通过建模工具检查，两者都缺失时优先尝试配置 Blender。检查遇到问题时，可在浮窗中选择工具目录、导入 Ollama 或 ComfyUI 的官方安装包、导出诊断日志并重新检查。进入工作台后，也可在 **「设置 → 内置工具」** 和 **「设置 → 本地模型」** 管理工具和权重。
3. **离线运行与本地数据存储**
   本地模型权重与外部工具就绪后，本地生成和网格修复流程可**完全断网执行**（仅首次下载权重、主动调用云端 API 及检查更新时需联网）。正式安装版数据目录为 `%LOCALAPPDATA%\app.fablespool.desktop`（默认导出至其下 `exports/`），保存的云端 API 凭据通过当前 Windows 账户 DPAPI 加密。

### 应用内版本更新与旧版升级

> [!IMPORTANT]
> **v0.3.0 及更早版本升级提示：** 请在生成、修复与导出任务全部结束后退出旧版，手动下载最新稳定版安装包执行**一次覆盖安装**（安装向导检测到旧版时选择保留现有目录、请勿卸载）。`v0.3.1` 及以后版本可使用内置更新入口。完整迁移与回退步骤见 [Windows 客户端文档](desktop/README.md#覆盖升级与回退)。

- **应用内检查与安全覆盖安装**：正式安装版启动后自动检查 GitHub 稳定版，也可在 **「设置 → 关于与更新」** 手动检查。点击 **「开始更新」** 后，客户端会下载安装包、校验版本与签名，并在确认无运行中任务或后台操作后暂停调度、备份 SQLite 任务库、关闭引擎并执行覆盖安装。
- **签名机制说明**：从 `v0.3.1` 起强制校验 **Tauri 应用内更新签名**（`.sig` 与 [`latest.json`](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/latest/download/latest.json) 绑定）；**Windows Authenticode 发布者代码签名证书**当前暂缓配置，Windows 首次运行安装程序时可能显示 [SmartScreen 提示](https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation)，受管企业设备可能受执行策略限制。

---

## 核心功能

| 新建生成任务与四视角输入 | 云端 API 高细节白模完成态 |
| :---: | :---: |
| ![新建生成任务实机截图](docs/assets/generate-new-task.png)<br><sub>实机界面截图：四视角参考图槽位、本地 / API 切换与目标尺寸公差配置</sub> | ![云端 API 模型生成完成态实机截图](docs/assets/generate-cloud-complete.jpg)<br><sub>实机界面截图：混元 Hy3D 3.6 五阶段打印管线、三维灰模预览与资产清单</sub> |
| **3D 打印修复实时诊断日志** | **已采用打印版与 A1 工艺报告** |
| ![3D 打印修复运行日志实机截图](docs/assets/repair-live-log.jpg)<br><sub>实机界面截图：修复候选版空间问题标注与 Blender 引擎实时阶段日志</sub> | ![3D 打印修复报告与导出实机截图](docs/assets/repair-adopted-report.jpg)<br><sub>实机界面截图：拓扑闭合检查、薄壁采样标注、A1 摆放评估与 STL / 3MF 导出</sub> |

| 模块 | 能力摘要 |
| --- | --- |
| **本地高精度手办流程** | 对齐多视角参考图，生成并评估 3 个候选网格，按条件执行几何细化、保形修复、细节复核与导出回读，依据参考图轮廓与网格指标优选结果（[`fablespool/precision.py`](fablespool/precision.py)）。 |
| **可选云端生成与计费保护** | 集成腾讯 TokenHub、Tripo、Meshy、fal 及腾讯混元原接口；提交前展示发送范围并要求确认，支持远程任务号续查与分段恢复，提交结果不明时阻止盲目重复扣费（[`fablespool/cloud_run.py`](fablespool/cloud_run.py)）。 |
| **三维视窗与双屏对比** | 基于 Three.js 实时预览各阶段几何与尺寸框；修复工作台支持原件、修复候选与已采用版同视角切换及分屏同步旋转缩放对比。 |
| **打印前网格诊断** | 检查闭合拓扑、非流形边、法线一致性、退化面、自相交（≤ 12 万三角面）和连通部件，结合尺寸、公差、薄壁、悬垂与 **Bambu Lab A1**（`256 × 256 × 256 mm`）成型空间给出工艺风险与摆放建议（[`fablespool/workers/quality.py`](fablespool/workers/quality.py)）。 |
| **保形修复与版本回退** | 支持清理、法线修正、填洞、交叠处理、碎片移除与可选体素重网格；提供**半自动**（人工对比确认采用）与**全自动**（满足尺寸、拓扑、曲面保形偏差及回读条件后采用）两种模式，保留版本历史、支持回退并可按版本登记外部切片与试印记录（[`fablespool/repair.py`](fablespool/repair.py)）。 |
| **可复核任务快照与自愈环境** | 任务输入与输出分别写入 `task.json` 与 `artifacts.json` 并附 SHA-256 校验；本地任务排队与云端等待通道分离，云端轮询期间不阻塞本机队列（[`fablespool/queue_runner.py`](fablespool/queue_runner.py)）。 |

---

## 本地模型服务

本地手办默认使用 Ollama 的 `qwen2.5:3b` 生成规划，通过 ComfyUI 运行混元多视角几何模型，再由 Blender 完成定尺、拓扑与曲面检查、预览渲染和导出。正面参考图必填，最多可提供正、左、背、右四个视角。

| 新建本地手办可选模型 | 采样配置 | 参考图要求 |
| --- | --- | --- |
| **Hunyuan3D-2mv Turbo**（默认） | ComfyUI · 20 步采样 | 正面必填，可补充左、右、背面 |
| **Hunyuan3D-2mv 标准版** | ComfyUI · 50 步采样，同样走高精度流程 | 正面必填，可补充左、右、背面 |

> [!NOTE]
> **区分「混元标准版模型」与已移除的旧「标准精度」预设：**
> `v0.3.1` 移除的是早期版本的旧「标准精度」执行分支；**`Hunyuan3D-2mv 标准版` 是 50 步采样的混元模型名称，当前仍可在新建本地手办任务中选择，且统一运行高精度流程。** TripoSR、TripoSG 与自定义 ComfyUI 工作流暂未向新建本地手办任务开放。旧标准精度任务的记录、日志和已有产物仍可查看，未完成任务可点击「按高精度重新创建」（[`fablespool/model_catalog.py`](fablespool/model_catalog.py)）。

仓库内置一套公开的**四视角测试输入样件**（[`tests/fixtures/reference-views/`](tests/fixtures/reference-views/)），可用于验证多视角选图与云端上传确认提示（以下为输入参考图样件，非生成结果预览）：

| 正面输入样件 (`front.png`) | 左侧输入样件 (`left.png`) | 背面输入样件 (`back.png`) | 右侧输入样件 (`right.png`) |
| :---: | :---: | :---: | :---: |
| ![正面输入样件](tests/fixtures/reference-views/front.png) | ![左侧输入样件](tests/fixtures/reference-views/left.png) | ![背面输入样件](tests/fixtures/reference-views/back.png) | ![右侧输入样件](tests/fixtures/reference-views/right.png) |

<details>
<summary><strong>展开查看：本地工具目录布局、权重下载源、默认端口与环境变量</strong></summary>

- **权重管理与断点续传**：在「设置 → 本地模型」下载或删除权重，默认按 Hugging Face、魔搭 ModelScope、HF-Mirror 顺序尝试主权重（也可手动指定来源）。下载支持暂停与重启续传，完整文件通过 SHA-256 校验后才进入工具目录；删除前会展示文件清单与预计释放空间。
- **Ollama 便携版**：解压至 `tools/ollama/`（开发版默认 `data/tools/ollama/`），确保包含 `ollama.exe`，模型存放于 `ollama/models/`。服务运行时也可手动初始化：`& .\data\tools\ollama\ollama.exe pull qwen2.5:3b`。
- **ComfyUI Windows NVIDIA 便携版**：解压至 `tools/` 并保留 `ComfyUI_windows_portable/` 目录。Turbo 与混元标准版权重位于 `ComfyUI/models/checkpoints/`，文件名分别为 `hunyuan3d-dit-v2-mv-turbo_fp16.safetensors` 与 `hunyuan3d-dit-v2-mv_fp16.safetensors`。工作台默认启用低显存模式且仅监听本机回环地址。参阅 [ComfyUI 便携安装说明](https://docs.comfy.org/installation/comfyui_portable_windows) 与 [混元检查点仓库](https://huggingface.co/Comfy-Org/Hunyuan-3D-2.0/tree/main/split_files)。
- **Blender 与 FreeCAD**：Blender 需 4.3 或更新版本（开发环境下 `data/tools/blender-4.5.16-windows-x64/` 可自动识别）；尺寸件另需安装 FreeCAD。
- **回环端口与环境变量覆盖**：桌面版默认使用 Ollama `11434` 与 ComfyUI `18188`。可通过 `FABLE_OLLAMA_URL`、`FABLE_COMFY_URL` 指向已有本机服务，`FABLE_OLLAMA_MODEL` 指定规划模型，或通过环境变量显式指定外部工具路径：

```powershell
$env:FABLE_BLENDER = 'C:\path\to\blender.exe'
$env:FABLE_FREECAD = 'C:\path\to\FreeCAD.exe'
& ".\Start FableSpool.cmd"
```

</details>

<a id="配置云端-api"></a>

### 可选云端模型与工作区数据契约

云端模式在「设置 → 模型服务」配置凭据并测试连接。各服务的定价、权限与可用地区以供应商官方说明为准（模型定义见 [`fablespool/cloud_models.py`](fablespool/cloud_models.py)）：

| 服务 | `v0.3.1` 代码集成的代表性选项与特性 |
| --- | --- |
| **腾讯 TokenHub** | 混元 `Hy3D 3.0`、`3.1`（单图 / 原生多视角）、`3.6`、`Express`，以及 `Rodin Gen-2.5`、`Hi3D 3.0`。多视角模型的 HTTPS 参考图地址要求随具体模型变化。 |
| **Tripo** | `Tripo H3.1` 与 `Tripo P2`（最多 4 张本地参考图）。`P2` 保留四边面 `raw.fbx` 原件并通过 Blender 生成工作台预览。 |
| **Meshy** | `Meshy 7.1 Ultra 2K`、`7.1 标准档`、`6 Lite`（最多 4 图）与 `Meshy T2.5`（单图轻量网格）。 |
| **fal** | `TRELLIS.2`（正面单图），可获取带原始贴图的 `GLB` 原件。 |
| **百炼与腾讯混元原接口** | 阿里云百炼承担 TokenHub 路线及云端尺寸件的规划；腾讯混元原接口保留用于对应配置及历史任务续查。 |

<details>
<summary><strong>展开查看：云端规划分工、参考图地址规则与环境变量</strong></summary>

- **规划服务分工**：`Tripo`、`Meshy` 和 `fal` 的手办任务使用本机 **Ollama** 规划；`腾讯 TokenHub`、腾讯混元原接口手办及云端尺寸件使用 **百炼** 规划（在「设置 → 模型服务」填写百炼 API Key、同地域 Base URL 与规划模型）。
- **参考图与隐私边界**：部分多视角云模型要求填写供应商可读取的 HTTPS 图片链接（同时仍需选择本地正面图供工作台对齐与预览）；带签名的远程图片链接仅保存在本机任务私有目录，**不会**打包进导出的资产 ZIP。每次提交付费任务前，界面均列出实际外发范围并要求确认。
- **原接口 SDK 与环境变量**：若使用腾讯云原接口且环境未包含官方 SDK，可执行 `python -m pip install tencentcloud-sdk-python-ai3d`。支持通过 `DASHSCOPE_API_KEY`、`TOKENHUB_API_KEY`、`TENCENTCLOUD_SECRET_ID`、`TENCENTCLOUD_SECRET_KEY`、`FABLE_TENCENT_REGION` 提供初始默认值（界面加密保存的字段优先生效）。
- **官方入口参考**：[百炼接入地址](https://www.alibabacloud.com/help/en/model-studio/base-url) · [TokenHub HY-3D 指南](https://cloud.tencent.com/document/product/1823/137181) · [Tripo API Keys](https://developers.tripo3d.com/en/keys) · [Meshy API Keys](https://www.meshy.ai/developers/keys) · [fal Dashboard](https://fal.ai/dashboard/keys)

</details>

<details>
<summary><strong>展开查看：工作区数据目录、task.json 与 artifacts.json 校验契约</strong></summary>

- **目录位置**：正式安装版使用 `%LOCALAPPDATA%\app.fablespool.desktop`，源码开发版使用仓库下的 `data/desktop`。
- **生成任务存储**：状态保存在 `production/jobs.sqlite3`，单次运行目录为 `production/runs/<任务 ID>/`。创建任务时写入 `task.json`（v1），记录请求参数、所选模型及 `refs/` 输入参考图的字节数与 SHA-256；重试或换模式重跑前会核验快照完整性。
- **原子发布与清单校验**：阶段产物在独立临时目录生成并通过文件头（如 `GLB` 长度与魔数）及回读验证后发布，最终写入 `artifacts.json`（v1）记录可交付文件名、用途、字节数与 SHA-256。
- **修复项目存储**：独立保存在 `repair/<项目 ID>/`，按版本保留原件副本、候选与已采用结果、诊断报告及外部切片/试印记录；默认导出目录为工作区下的 `exports/`。

</details>

#### 设置与模型管理界面

| 本地权重与环境试跑 | 云端凭据 DPAPI 加密保存 | 主题、布局与视窗着色 |
| :---: | :---: | :---: |
| ![设置-本地模型实机截图](docs/assets/settings-local-models.png)<br><sub>实机界面截图：`Hunyuan3D-2mv Turbo` 与 `标准版` 权重管理及试跑</sub> | ![设置-模型服务实机截图](docs/assets/settings-cloud-providers.png)<br><sub>实机界面截图：多平台模型管理与 Windows DPAPI 密钥加密存储</sub> | ![设置-外观定制实机截图](docs/assets/settings-appearance.png)<br><sub>实机界面截图：深浅色主题、左右侧栏布局与默认灰模 / 线框着色</sub> |

---

## 验证状态

- [`v0.3.7` 发布说明](docs/release-v0.3.7.md)记录独立启动浮窗、建模工具二选一和同窗故障恢复。通过 149 项后端测试及 6 项前端测试，并验证了 Windows 原生窗口切换和发布包的应用更新签名。
- [`v0.3.6` 发布说明](docs/release-v0.3.6.md)提供本地规划模型下载与生成前检查，并改进工具启动检测。
- [`v0.3.5` 发布说明](docs/release-v0.3.5.md)包含重装残留目录修复、Steam Blender 自动识别、操作日志实时预览和按诊断编号导出。
- [`v0.3.3` 发布说明](docs/release-v0.3.3.md)：新增官方工具原包导入、并行分段下载与重启续传、本机脱敏操作日志导出。通过 123 项后端测试和 4 项前端测试，已在隔离目录实测 Ollama 官方源断点续传、ComfyUI 原包导入、日志导出及最终签名安装包验签。
- [`v0.3.2` 发布说明](docs/release-v0.3.2.md)：记录本地环境一键按需配置、Blender 多路径识别与本地任务暂停/恢复，通过 117 项后端测试和 3 项前端测试。

以下为 `v0.3.1`（标签 [`v0.3.1`](https://github.com/luoyuxuang-SilverWolf/FableSpool/tree/v0.3.1)）已完成的软件验收证据与当前待验证边界：

| 验证维度 | 当前状态 | `v0.3.1` 验收记录与边界说明 |
| --- | --- | --- |
| **前后端回归测试** | 已通过 | 111 项 Python 后端回归测试与 3 项前端契约测试通过，生产版前端编译通过。 |
| **本地双模型真实生成** | 已验证 | `Hunyuan3D-2mv Turbo` 与 `Hunyuan3D-2mv 标准版` 均已完成真实候选生成，并使用最终安装包内置引擎完成 `GLB`、`STL` 导出与回读。 |
| **Blender 几何与回读** | 已验证 | 8 个样件验收场景中 7 个通过、1 个按预期在修复阶段拦截；已定位并修复高密度网格中 Blender 单精度面积计算误判微小三角面退化的问题（见 [`tests/blender_asset_acceptance.py`](tests/blender_asset_acceptance.py)）。 |
| **外部切片软件验证** | 已验证（软件切片） | 自制样件导出的 `STL` 与双部件 `3MF` 已在 **Bambu Studio**（Bambu Lab A1 配置）完成切片与回读，确认功能通孔与独立部件保留。 |
| **实体 3D 打印试印** | **待验证** | Bambu Lab A1 实体机试印、材料收缩补偿与实际装配配合尺寸待硬件验证。 |
| **分发校验与应用内更新** | 部分已验证 | 已在干净短路径环境构建安装包，核验 GitHub 免登录下载及 SHA-256 一致性；已验证 Tauri 清单/签名/版本绑定、篡改拒绝、运行中任务拦截与空闲时任务库备份。**跨版本在线覆盖安装**待后续新稳定版发布时完成端到端验收；**Windows Authenticode 发布者签名**暂缓配置。 |
| **CAD 与云端接口范围** | 代码已实现 | FreeCAD 尺寸件与各云端服务路线已实现并具备状态机与付费确认保护测试；本次发布验收未覆盖完整 FreeCAD 实机全链路及全部云端服务逐一付费联调。 |

更多开发期实测背景可参阅 [生成与 3D 打印修复工作台开发文档](<docs/FableSpool 生成与 3D 打印修复工作台开发文档 2026-11-29.md>) 与 [v0.3.1 Release 说明](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases/tag/v0.3.1)。

---

## 技术架构与开发

```text
React + TypeScript 桌面界面 (Vite / Three.js / Zustand / TanStack Query)
         ↓ Tauri 2 IPC
Rust Windows 桌面壳 (WebView2 / 原生文件对话框 / 本地资产协议 / Tauri 签名更新)
         ↓ 本机子进程 stdio
Python 工作台与任务调度引擎
         ├─ SQLite 任务库、task.json 快照、修复项目版本库、artifacts.json 校验清单
         ├─ 本地规划与推理：Ollama + ComfyUI
         ├─ 可选云端规划与几何 API（DPAPI 加密凭据）
         └─ 几何与 CAD 工具：Blender + FreeCAD
```

| 层级 | 核心职责与源码入口 |
| --- | --- |
| **桌面前端** | 构建「模型生成」「3D 打印修复」与「设置」界面，Three.js 渲染三维视窗。位于 [`desktop/frontend/src/`](desktop/frontend/src/)。 |
| **Windows 桌面壳** | Tauri 2 与 Rust 承载窗口、文件对话框、受控资产访问、Python 引擎生命周期及应用内更新校验。位于 [`desktop/src-tauri/src/main.rs`](desktop/src-tauri/src/main.rs) 与 [`updates.rs`](desktop/src-tauri/src/updates.rs)。 |
| **工作区与调度引擎** | 管理本地与云端双通道队列、环境诊断与修复项目状态。位于 [`fablespool/desktop.py`](fablespool/desktop.py)、[`desktop_production.py`](fablespool/desktop_production.py)、[`jobs.py`](fablespool/jobs.py) 与 [`queue_runner.py`](fablespool/queue_runner.py)。 |
| **几何与 CAD 工作者** | 高精度多候选管线（[`fablespool/precision.py`](fablespool/precision.py)）、Blender 保形修复与质量回读（[`fablespool/workers/`](fablespool/workers/)）及 FreeCAD 尺寸件宏（[`dimension.FCMacro`](fablespool/workers/dimension.FCMacro)）。 |
| **构建与分发流水线** | 锁定前后端构建依赖，PyInstaller 打包生产引擎，Tauri + NSIS 生成安装包。CI 工作流见 [`.github/workflows/windows.yml`](.github/workflows/windows.yml)。 |

### 从源码启动

准备 **Windows x64**、Rust MSVC 工具链、Visual Studio C++ Build Tools、WebView2、Node.js 22 与 Python 3.13 x64。建议将仓库克隆在较短路径下以避免 Windows 路径长度限制，在仓库根目录执行：

```powershell
npm.cmd ci --prefix desktop
npm.cmd ci --prefix desktop/frontend
powershell -NoProfile -ExecutionPolicy Bypass -File desktop/bootstrap-build.ps1
& ".\Start FableSpool.cmd"
```

首次运行 `bootstrap-build.ps1` 会准备锁定的构建依赖与经校验的嵌入式 Python。运行回归测试可执行 `python -B -m unittest discover -s tests -v`。完整的调试构建、NSIS 安装包打包、Tauri 签名发布、旧工作区数据迁移、覆盖升级与回退流程请查阅 **[Windows 开发与构建指南 (`desktop/README.md`)](desktop/README.md)**。

---

## 许可证

- 本仓库的 FableSpool 自有源代码采用 **[MIT License](LICENSE)** 开源。
- 随附字体（IBM Plex）、前后端开源依赖、嵌入式 Python 与几何处理库，以及用户按需自行安装的外部工具（Blender、FreeCAD、Ollama、ComfyUI）与模型权重，均适用其各自原始许可证，详见 **[第三方组件与许可说明 (`THIRD_PARTY_NOTICES.md`)](THIRD_PARTY_NOTICES.md)**。
