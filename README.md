# FableSpool v0.3.1

FableSpool 是一款 Windows 桌面客户端，用于 AI 3D 模型生成和 3D 打印前的网格检测与修复。左上角可切换「生成」和「修复」。两个工作台可以独立使用，也可以把已完成的生成任务一键送修。

## 使用流程

1. **生成模型。** 选择本地或 API 模式，从参考图生成手办，也可按参数创建尺寸件。任务完成后可保存资产 ZIP，或点击「送去修复」。
2. **检测与修复。** 接收送修模型，或导入本机的 STL、OBJ、GLB、3MF。导入后可直接预览原件，再运行网格、尺寸、薄壁和悬垂检查。半自动模式由用户复核并采用候选。全自动模式在达到采用条件后保存结果。
3. **导出到切片软件。** 核对 Bambu Lab A1 的成型空间和摆放建议，再从已采用版导出 STL、多部件 3MF 或分件 ZIP。可另存包含原件、报告和文件校验值的项目备份。用户在 Bambu Studio 或其他切片软件中完成切片和打印。

修复工作台开始前显示「参数」，运行时自动切到「实时日志」，处理结束后在「资产」中显示候选复核或已采用结果。模型视窗下方按引擎实际阶段显示进度，执行失败时会标出阶段和原因。 [开发与验收文档](<docs/FableSpool 生成与 3D 打印修复工作台开发文档 2026-11-29.md>)

## Windows 安装与开发

从 GitHub Releases 下载 Windows x64 安装包。v0.3.0 及更早的用户需进行一次手动覆盖安装。之后可在「设置 → 关于与更新」查看 GitHub 最新稳定版，点击「开始更新」下载并原位安装。 [下载 Windows 安装包](https://github.com/luoyuxuang-SilverWolf/FableSpool/releases) · [Windows 安装与构建说明](desktop/README.md)

在项目根目录双击 `Start FableSpool.cmd` 启动开发版，也可在 PowerShell 中运行以下命令。

```powershell
& ".\Start FableSpool.cmd"
& ".\Start FableSpool.cmd" build
& ".\Start FableSpool.cmd" check
```

`build` 重建调试版，`check` 显示项目、桌面工作区和工具路径。开发版数据保存在 `data/desktop`，工具与权重放在 `data/tools`。安装版数据保存在 `%LOCALAPPDATA%\app.fablespool.desktop`。本机模式准备好依赖和模型后可断网执行。 [Windows 开发说明](desktop/README.md#本机开发)

在「生成」中填写质量要求、尺寸和公差，选好参考图后点击「开始任务」。手办需要正面参考图，可按模型支持的视角补充侧面和背面。长宽可选，留空的轴随模型比例缩放。尺寸件要求长宽高，参考图可选。

首次运行时，在「设置 → 内置工具」选择 `tools` 目录并检测环境。检测结果会提供路径修复、服务启动、权重下载和官方安装指引。 [各设置页的用途](desktop/README.md#设置)

## 验收状态

Bambu Lab A1 是目前的打印验收机型。导出的 STL 和双部件 3MF 已在 Bambu Studio 以 A1 配置完成切片验证。回读样件确认功能通孔和独立部件得到保留。A1 实机试印和安装包覆盖升级仍待验收。 [样件与验收记录](<docs/FableSpool 生成与 3D 打印修复工作台开发文档 2026-11-29.md#开发版实测记录>)

## 本地模型服务

本地模式使用 Ollama 的 `qwen2.5:3b` 规划。所有新建本地手办都走高精度流程，可选以下两种几何模型。

| 模型 | 参考图 | 运行工具 |
| --- | --- | --- |
| Hunyuan3D-2mv Turbo（默认） | 正面必填，最多四个视角 | ComfyUI，20 步采样 |
| Hunyuan3D-2mv 标准版 | 正面必填，最多四个视角 | ComfyUI，50 步采样 |

工作台保存任务选定的模型和 ComfyUI 工作流。使用「设置 → 本地模型」下载或删除权重，再用「设置 → 内置工具」检查环境。

默认按 Hugging Face、魔搭 ModelScope、HF‑Mirror 的顺序尝试主权重，也可以手动选择来源。下载可暂停，关闭后可继续。完整文件通过 SHA‑256 校验后进入工具目录。旧标准精度任务的记录、日志和产物可继续查看，未完成的任务可以按高精度重新创建。

删除前会显示文件清单与预计释放的空间。有排队或正在运行的任务使用该模型时，请等任务结束。模型由文件链接共享时，其他链接仍占用这些磁盘数据。

- 将 Ollama Windows 便携版解压到 `data/tools/ollama/`，确保该目录里有 `ollama.exe`。工作台自动启动它，模型目录为 `data/tools/ollama/models/`。初始化可在服务运行时执行 `& .\data\tools\ollama\ollama.exe pull qwen2.5:3b`。
- 将 ComfyUI Windows NVIDIA 便携版解压到 `data/tools/`，保留发行包的 `ComfyUI_windows_portable/` 目录。把 Turbo 或标准版权重放入其中的 `ComfyUI/models/checkpoints/`。文件名分别为 `hunyuan3d-dit-v2-mv-turbo_fp16.safetensors` 和 `hunyuan3d-dit-v2-mv_fp16.safetensors`。工作台启用低显存模式，服务仅监听本机。 [ComfyUI 便携安装](https://docs.comfy.org/installation/comfyui_portable_windows) · [混元检查点文件](https://huggingface.co/Comfy-Org/Hunyuan-3D-2.0/tree/main/split_files)
- Blender 使用 4.3 或更新版本。本机安装在 `data/tools/blender-4.5.16-windows-x64/` 的便携版可自动识别。尺寸件还需要 FreeCAD，当前宏支持矩形件和可选的中心通孔。

已有本机服务时，工作台沿用配置的回环地址。桌面版默认端口为 Ollama `11434` 和 ComfyUI `18188`。可用 `FABLE_OLLAMA_URL`、`FABLE_COMFY_URL` 改用其他回环地址。

```powershell
$env:FABLE_BLENDER = 'C:\path\to\blender.exe'
$env:FABLE_FREECAD = 'C:\path\to\FreeCAD.exe'
& ".\Start FableSpool.cmd"
```

`FABLE_OLLAMA_MODEL` 可指定规划模型。`nvidia-smi` 可用时，记录本地几何阶段的采样峰值显存和耗时。

「设置 → 内置工具」的「检测环境」按选定的模式和任务类型检查依赖。它可区分本机服务不可达、模型或 SDK 缺失、工作流配置错误，以及 Blender 或 FreeCAD 无法启动。云端连接测试在「设置 → 模型服务」。 [Ollama 模型清单接口](https://docs.ollama.com/api/tags) · [ComfyUI 状态接口](https://docs.comfy.org/development/comfyui-server/comms_routes)

## 配置云端 API

TokenHub 和腾讯混元原接口的手办使用百炼规划，Tripo、Meshy 和 fal 的手办使用本机规划。云端尺寸件使用百炼规划和本机 FreeCAD。在「设置 → 模型服务」填写百炼 API Key、同地域的 Base URL 和规划模型。新开通混元生 3D 的用户可在 TokenHub 广州地域创建按量付费 API Key，授权 HY‑3D，再在「腾讯 TokenHub」中保存凭据。客户端使用当前 Windows 账户加密保存凭据。 [百炼接入地址](https://www.alibabacloud.com/help/en/model-studio/base-url) · [TokenHub HY‑3D 调用指南](https://cloud.tencent.com/document/product/1823/137181)

每次保存生成一条配置记录。在「设置 → 归档」打开对应记录的「查看明文」，可查看保存时的配置值。记录与当前配置一同加密保存。

连接测试按服务商查询模型列表、任务接口或积分余额。TokenHub 使用 `hy-3d-3.1` 和目标面数 `150000` 作为默认值。新建云端手办时可选择具体模型，也可在「设置 → 默认模型」保存常用选项。

| API 服务 | 可选模型 | 参考图与产物 |
| --- | --- | --- |
| 腾讯 TokenHub | 混元 3.0、3.1、3.6、Express | 3.6 和 Express 使用本地正面图生成白模 GLB。3.1 原生多视角可填写侧背图地址。 |
| 腾讯 TokenHub | Rodin Gen-2.5、Hi3D 3.0 | Rodin 使用 1–5 张 HTTPS 参考图。Hi3D 可用本地单图，多视角使用 2–4 个 HTTPS 地址。两者都保存白模 GLB。 |
| Tripo | H3.1、P2 | 支持本地单图或多图。P2 保留四边面 FBX 原件，并通过 Blender 生成工作台预览。 |
| Meshy | 7.1 Ultra 2K、7.1 标准、6 Lite、T2.5 | T2.5 仅用正面图生成轻量网格，其他档位可再加左、右和背面本地图。 |
| fal | TRELLIS.2 | 使用正面图生成带贴图 GLB，云端原件可在资产页单独保存。 |

需要填写云端图片地址时，仍须选择对应的本地正面图供工作台使用。地址须为腾讯服务可读取的 HTTPS 图片链接，可同时补充对应本地侧背图。带签名的链接随任务保存在本机工作目录，不进入资产 ZIP。已暂停的原接口单图手办可通过「用 TokenHub 重新生成」创建一条新任务。

API 手办提交前检查图片、凭据、Blender 和工作区写入。云端等待期间，本地任务可以继续。重开工作台会续查已保存的云端编号，下载和本地加工可分段恢复。云端提交结果无法确认时，工作台会提示用户核对，再决定是否重新付费生成。 [TokenHub 计费](https://cloud.tencent.com/document/product/1823/130055)

新建 API 手办时可按用途交付。**打印模型**默认定尺、检查闭合与曲面、输出 STL 和灰模。完成后可一键将 STL 送到修复工作台。若保形修复或回读失败，可以将原始几何送修。

**数字资产**输出 GLB 和可编辑的 Blender 文件。可选择仅几何、使用参考图贴图，或在 TRELLIS.2 上保留云端原贴图，也可以按需添加骨骼绑定。Tripo P2 的 Blender 文件从原始 FBX 加工以保留四边面，原始 FBX 和 GLB 均可单独保存。数字资产也可将 GLB 送到修复工作台。

### Tripo H3.1 多视角

在「设置 → 模型服务 → Tripo 中国站」保存开发者 API Key，连接测试查询积分余额。新建云端手办时选择「Tripo H3.1 高精度白模」，正面图必填，可补充左侧、背面和右侧本地图片。工作台自动上传参考图，下载 GLB 后由 Blender 处理尺寸、修复和导出。生成前会提示预计 40 积分（约 ¥2.80）。保存过本地参考图的手办可从运行记录发起 Tripo 对照生成。 [中国站 API Key](https://developers.tripo3d.com/en/keys) · [官方定价](https://developers.tripo3d.com/en/pricing)

### Meshy 多视角

在「设置 → 模型服务 → Meshy」填入 Meshy API Key 并保存。连接测试读取 API 积分余额。工作台用本机规划，向 Meshy 提交参考图生成白模，再用 Blender 处理尺寸、网格和导出。对保存完整参考图的手办，可从运行记录选择模型生成对照，复用原图与尺寸要求。Meshy 生成按 API 积分计费，下载中断可继续查询原任务。 [Meshy API Key](https://www.meshy.ai/developers/keys) · [Meshy 多图转 3D](https://docs.meshy.ai/en/api/multi-image-to-3d)

在「设置 → 模型服务 → fal」保存 API Key 后即可使用 TRELLIS.2。连接测试只读取队列，实际生成权限由 fal 在提交时确认。 [fal API Key](https://fal.ai/dashboard/keys) · [TRELLIS.2 API](https://fal.ai/models/fal-ai/trellis-2/api)

腾讯云原接口设置可展开配置，已有腾讯云任务号仍走原接口。若使用原接口且未部署腾讯官方 SDK，可在工作台使用的 Python 环境中安装。

```powershell
python -m pip install tencentcloud-sdk-python-ai3d
```

也可在启动前通过 `DASHSCOPE_API_KEY`、`TOKENHUB_API_KEY` 或原接口的 `TENCENTCLOUD_SECRET_ID`、`TENCENTCLOUD_SECRET_KEY`、`FABLE_TENCENT_REGION` 提供默认值。设置页保存的字段优先生效。

开始前，面板列出上传范围并要求确认。已取得腾讯 JobId 的任务继续查询和下载原任务。提交结果未知、任务过期或失败时，重新付费生成需要再次确认。运行记录包含请求模型、JobId、RequestId 和接口返回的积分信息。

## 产物和验收

桌面开发版的生成任务库为 `data/desktop/production/jobs.sqlite3`。每次运行的工作流、输入和模型写在工作区的 `production/runs/<任务 ID>/`，修复项目写在 `repair/<项目 ID>/`。切换工作台可以继续查看已有任务和项目。

### 任务与产物格式

- `task.json` v1 是创建时的快照。它包含 `schema_version`、`job_id`、`created_at`、`request`、`models` 和 `input_files`。参考图保存于 `refs/`，并在 `input_files` 记录相对路径、字节数和 SHA-256。生成、重试或切换模式前会核对快照。换模式的副本会另外记录 `source_job`。
- `plan.json` 保存规划建议和原始任务参数。`workflow-api.json` 保存本地运行实际使用的 API 工作流。手办的原始几何保存在 `raw.glb`，通过文件头和长度检查后才可下载。
- 导出工具在独立临时目录写入本次产物。整套输出齐全后，工作台发布 `artifacts.json` v1，逐项记录文件名、用途、字节数和 SHA-256。旧任务仍使用原来的下载文件名。普通轮询按文件大小核对清单，SHA-256 用于独立复核文件内容。
- 状态存入 SQLite。`queued` 和 `running` 分别表示排队和执行，`blocked` 和 `failed` 保留失败阶段，可在界面恢复。恢复时沿用已保存的 ComfyUI 编号或腾讯 JobId，以及 Blender 已完成阶段的工作文件。产物齐全后状态为 `completed`。修复项目可为已采用版本登记切片复核和 A1 试印结果。

模型生产流程按当前任务配方显示阶段与实际用时，右栏「实时日志」显示所选任务的运行记录。模型视窗可跟随进度或切换到指定阶段，首个网格生成后即可查看几何预览。

Three.js 模型视窗支持拖动旋转和滚轮缩放。生成工作台也可另存已发布的各视角渲染图与贴图。

在左侧任务栏可重新打开历史任务。点击「清空案例」可清空任务表单和当前查看的案例。资产完整输出后，点击「保存模型（ZIP）」下载该任务的全部已发布文件。

Agent 针对可恢复错误选择修复动作，复用已完成的阶段，最多自动尝试三次。角色资产的闭合修复可重建曲面、重新绑定并复测尺寸。需重新付费的云端任务由用户确认后提交。

### 当前资产输出

- `asset.glb` 包含几何、骨骼、蒙皮和贴图。`model.blend` 保留可编辑场景，`model.stl` 以毫米输出网格，`texture.png` 为独立贴图。尺寸件同时交付 FreeCAD 工程 `part.FCStd` 和 `part.step`。
- `quality.json` 记录组件、骨架、实测尺寸、公差、面数、非流形边和贴图来源。当前自动处理使用刚体、胸像或人形骨架模板，贴图由已有参考视图投影生成，缺图方向使用中性色。参考图轮廓和关键结构的还原度需用实际生成样件验证。
- 修复工作台从已采用版本导出打印用 STL 或多部件 3MF。切片复核和试印记录与对应版本关联，便于比较后续调整。

使用 `python -B -m unittest discover -s tests -v` 运行回归测试。测试包含工作流状态恢复和付费提交保护。实际模型、云端凭据和打印硬件用于对应阶段的联调。

可用 [四视角测试样件](tests/fixtures/reference-views/) 核对选图和发送提示。四张 PNG 来自同一个为项目制作的几何体，按 `front`、`left`、`back`、`right` 分别填入正面、左侧、背面和右侧。核对提示时保留确认项未勾选即可查看。
