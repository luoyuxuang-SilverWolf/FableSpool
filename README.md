# FableSpool

FableSpool 的核心目标是由 Agent 自动生产高精度 3D 模型。用户提交参考图、尺寸和质量要求，Agent 负责规划、生成、检查、修正和导出，并保存每次运行的输入、状态、质量结果和模型文件。3D 打印知识是拓展功能，面向 Bambu Lab P2S 的模型适配属于第三阶段。

## 开发阶段

1. **框架搭建。** 建立任务编排、本地与云端适配、状态恢复、环境诊断和产物契约。当前已完成模拟验收。
2. **高精度模型生产与导出。** 已接通 Blender 资产处理和文件导出。接通实际规划和几何模型后，用多视图样件核对轮廓和关键结构，用标注尺寸的样件验证尺寸和公差。
3. **3D 打印拓展。** 提供按模型特征和打印条件给出的知识说明，并针对 P2S 的喷嘴、耗材、打印板和装配要求微调模型。通过切片、试片和整件试装验证适配效果。

## 打开工作台

Windows 上双击根目录的 `Start FableSpool.cmd` 启动 0.2.7 桌面开发版。修改源码后，先关闭应用，再运行同一脚本并传入 `build` 重建。任务和设置固定在 `data/desktop`，工具与权重位于 `data/tools`。构建说明见 [Windows 客户端](desktop/README.md)，旧版和各次整理资料见 [统一备份](backups/README.md)。

### 浏览器开发入口

在项目根目录运行以下命令。Web 端共用工具与权重，任务和日志写入独立的 `data/web-dev`。

```powershell
& ".\Start FableSpool.cmd" web
```

服务监听 `127.0.0.1:7410`，面板本身使用 Python 3.8+ 标准库。`--port` 可指定其他端口，`--data` 可指定单独的数据目录。本机模式准备好依赖和模型后可断网执行。

在主页填写质量要求、尺寸和公差，上传参考图后点击「开始任务」。角色需要正面参考图，可补充侧面和背面。长宽可选，留空的轴随模型比例缩放。尺寸件要求长宽高，参考图可选。Agent 依次执行规划、几何生成、自动组装、骨骼绑定、几何与 UV 修复、纹理生成、资产输出。

点击页头「拓展功能」进入当前标签页中的独立页面 `/extensions`。在这里可查阅 3D 打印知识、为已输出的资产保存 P2S 打印配置并登记切片、实物试装结果。

## 本地模型服务

本地模式使用 Ollama 的 `qwen2.5:3b` 规划。新建手办任务时选择几何模型。

| 模型 | 参考图 | 运行工具 |
| --- | --- | --- |
| Hunyuan3D-2mv Turbo（默认） | 正面必填，最多四个视角 | ComfyUI，20 步采样 |
| Hunyuan3D-2mv 标准版 | 正面必填，最多四个视角 | ComfyUI，50 步采样 |
| TripoSR | 一张正面图 | 独立 Python 和 PyTorch 环境 |

工作台保存任务选定的模型和 ComfyUI 工作流。使用「设置 → 模型 → 本地模型」下载或删除权重，再用「运行环境」核对当前选择。「设置 → 模型 → API 服务」管理云端凭据。

默认按 Hugging Face、魔搭 ModelScope、HF‑Mirror 的顺序尝试主权重，也可以手动选择来源。下载可暂停，关闭后可继续。完整文件通过 SHA‑256 校验后进入工具目录。TripoSR 的配置沿用实测版本，U²‑Net 从 GitHub 下载。权重下载后，按本节说明配置 TripoSR 的独立运行环境。

删除前会显示文件清单与预计释放的空间。有排队或正在运行的任务使用该模型时，请等任务结束。模型由文件链接共享时，其他链接仍占用这些磁盘数据。

- 将 Ollama Windows 便携版解压到 `data/tools/ollama/`，确保该目录里有 `ollama.exe`。工作台自动启动它，模型目录为 `data/tools/ollama/models/`。初始化可在服务运行时执行 `& .\data\tools\ollama\ollama.exe pull qwen2.5:3b`。
- 将 ComfyUI Windows NVIDIA 便携版解压到 `data/tools/`，保留发行包的 `ComfyUI_windows_portable/` 目录。把 Turbo 或标准版权重放入其中的 `ComfyUI/models/checkpoints/`。文件名分别为 `hunyuan3d-dit-v2-mv-turbo_fp16.safetensors` 和 `hunyuan3d-dit-v2-mv_fp16.safetensors`。工作台启用低显存模式，服务仅监听本机。 [ComfyUI 便携安装](https://docs.comfy.org/installation/comfyui_portable_windows) · [混元检查点文件](https://huggingface.co/Comfy-Org/Hunyuan-3D-2.0/tree/main/split_files)
- Blender 使用 4.3 或更新版本。本机安装在 `data/tools/blender-4.5.16-windows-x64/` 的便携版可自动识别。尺寸件还需要 FreeCAD，当前宏支持矩形件和可选的中心通孔。

已有本机服务时，工作台沿用它们。默认端口为 Ollama `11434`、ComfyUI `8188`。可用 `FABLE_OLLAMA_URL`、`FABLE_COMFY_URL` 改用其他回环地址。若要使用自己的 ComfyUI 图，在同一个 PowerShell 会话中配置 API JSON 路径。参考图入口用 `FABLE_FRONT`、`FABLE_LEFT`、`FABLE_BACK`、`FABLE_RIGHT` 作为 `inputs.image` 的占位符，按该模板需要提交参考图，导出节点保存 GLB。

```powershell
$env:FABLE_COMFY_WORKFLOW = 'C:\path\to\comfy-api.json'
$env:FABLE_BLENDER = 'C:\path\to\blender.exe'
$env:FABLE_FREECAD = 'C:\path\to\FreeCAD.exe'
python -m fablespool.server --open
```

`FABLE_OLLAMA_MODEL` 可指定规划模型。`FABLE_COMFY_MODEL` 用于标记自定义工作流采用的几何模型。`nvidia-smi` 可用时，记录本地几何阶段的采样峰值显存和耗时。

工作台右侧的「检查环境」按草稿的模式和任务类型检查依赖。它可区分本机服务不可达、模型或 SDK 缺失、工作流配置错误，以及 Blender 或 FreeCAD 无法启动。云端连接测试位于右上角「设置」。 [Ollama 模型清单接口](https://docs.ollama.com/api/tags) · [ComfyUI 状态接口](https://docs.comfy.org/development/comfyui-server/comms_routes)

### TripoSR 本地运行环境

将 [TripoSR 源码](https://github.com/VAST-AI-Research/TripoSR/tree/107cefdc244c39106fa830359024f6a2f1c78871) 放到所选工具目录下的 `TripoSR`，或在启动前将 `FABLE_TRIPOSR_HOME` 指向独立安装。本轮使用 Python 3.13 和 CUDA 版 PyTorch 验证。网格提取可使用已安装的 `torchmcubes` 或 `scikit-image`。

    tools/TripoSR/
      run.py
      tsr/
      .venv/Scripts/python.exe
      weights/config.yaml
      weights/model.ckpt
      weights/dino-config.json
      weights/u2net.onnx

在 TripoSR 目录中，用同一个 Python 环境安装运行依赖。如使用 `scikit-image`，保留下面命令中的依赖即可。

    .\.venv\Scripts\python.exe -m pip install omegaconf==2.3.0 Pillow einops transformers==4.49.0 "trimesh>=4.7,<5" "rembg[cpu]" "imageio[ffmpeg]" xatlas moderngl scikit-image

`config.yaml` 和 `model.ckpt` 来自 [TripoSR 模型仓库](https://huggingface.co/stabilityai/TripoSR/tree/main)，`dino-config.json` 是重命名后的 [DINO ViT-B/16 配置](https://huggingface.co/facebook/dino-vitb16/blob/main/config.json)，`u2net.onnx` 来自 [rembg 权重发布页](https://github.com/danielgatis/rembg/releases/tag/v0.0.0)。客户端从本地读取权重，生成的 GLB 继续进入定尺、修复和导出。推理失败时可在该任务目录的 `.pipeline/triposr.log` 查看运行详情。

## 配置云端 API

云端手办使用百炼规划和腾讯混元几何生成，云端尺寸件使用百炼规划和本机 FreeCAD。点击右上角「设置」，填写百炼 API Key、同地域的 Base URL 和规划模型。新开通混元生 3D 的用户可在 TokenHub 广州地域创建按量付费 API Key，授权 HY‑3D，在工作台的「腾讯 TokenHub」卡片中填写它并保存。Windows 使用当前系统账户加密保存，其他系统保留到服务退出。 [百炼接入地址](https://www.alibabacloud.com/help/en/model-studio/base-url) · [TokenHub HY‑3D 调用指南](https://cloud.tencent.com/document/product/1823/137181)

每次保存生成一条配置记录。在设置里点击「保存记录」，再展开对应条目，可以查看保存时的全部字段和凭据明文。升级前的配置会显示为「已有配置」。记录与当前配置一同加密保存。

连接测试查询模型列表或已有任务接口。TokenHub 使用 `hy-3d-3.1` 和目标面数 `150000` 作为默认值。新建云端手办时可按设置选择，也可指定 HY‑3D 3.0 单图、HY‑3D 3.1 单图或 HY‑3D 3.1 原生多视角。原生多视角需要一张正面文件和至少一个腾讯服务可读取的侧背图 HTTPS 地址。侧背图也可以补交对应本地文件供纹理阶段使用。带签名的链接随任务保存在本机工作目录，不进入资产 ZIP。已暂停的原接口单图手办可通过「用 TokenHub 重新生成」创建一条新任务。

### Tripo H3.1 多视角

在「设置 → 模型服务 → Tripo 中国站」保存开发者 API Key，连接测试查询积分余额。新建云端手办时选择「Tripo H3.1 高精度白模」，正面图必填，可补充左侧、背面和右侧本地图片。工作台自动上传参考图，下载 GLB 后由 Blender 处理尺寸、修复和导出。生成前会提示预计 40 积分（约 ¥2.80）。保存过本地参考图的手办可从运行记录发起 Tripo 对照生成。 [中国站 API Key](https://developers.tripo3d.com/en/keys) · [官方定价](https://developers.tripo3d.com/en/pricing)

### Meshy 多视角

在「设置 → Meshy」填入 Meshy API Key 并保存。连接测试读取 API 积分余额。新建云端手办时选择「Meshy 7.1 Ultra 2K」，直接选取正面和可选的左、右、背面本地文件。工作台用本机规划，向 Meshy 提交参考图生成白模，再用 Blender 处理尺寸、网格和导出。对保存完整参考图的手办，可从运行记录选择「用 Meshy 生成对照」，复用原图与尺寸要求。Meshy 生成按 API 积分计费，下载中断可继续查询原任务。 [Meshy API Key](https://www.meshy.ai/developers/keys) · [Meshy 多图转 3D](https://docs.meshy.ai/en/api/multi-image-to-3d)

腾讯云原接口设置可展开配置，已有腾讯云任务号仍走原接口。若使用原接口且未部署腾讯官方 SDK，可在工作台使用的 Python 环境中安装。

```powershell
python -m pip install tencentcloud-sdk-python-ai3d
```

也可在启动前通过 `DASHSCOPE_API_KEY`、`TOKENHUB_API_KEY` 或原接口的 `TENCENTCLOUD_SECRET_ID`、`TENCENTCLOUD_SECRET_KEY`、`FABLE_TENCENT_REGION` 提供默认值。设置页保存的字段优先生效。

开始前，面板列出上传范围并要求确认。已取得腾讯 JobId 的任务继续查询和下载原任务。提交结果未知、任务过期或失败时，重新付费生成需要再次确认。运行记录包含请求模型、JobId、RequestId 和接口返回的积分信息。

## 产物和验收

桌面任务库为 `data/desktop/production/jobs.sqlite3`，每次运行的工作流、输入和模型保存在该工作区的 `production/runs/<任务 ID>/`。独立 Web 开发入口将同类数据写入 `data/web-dev`。换模式会新建独立运行；同组运行生成预览后可看同尺度的正面灰模。

### 任务与产物格式

- `task.json` v1 是创建时的快照。它包含 `schema_version`、`job_id`、`created_at`、`request`、`models` 和 `input_files`。参考图保存于 `refs/`，并在 `input_files` 记录相对路径、字节数和 SHA-256。生成、重试或切换模式前会核对快照。换模式的副本会另外记录 `source_job`。
- `plan.json` 保存规划建议和原始任务参数。`workflow-api.json` 保存本地运行实际使用的 API 工作流。手办的原始几何保存在 `raw.glb`，通过文件头和长度检查后才可下载。
- 导出工具在独立临时目录写入本次产物。整套输出齐全后，工作台发布 `artifacts.json` v1，逐项记录文件名、用途、字节数和 SHA-256。旧任务仍使用原来的下载文件名。普通轮询按文件大小核对清单，SHA-256 用于独立复核文件内容。
- 状态存入 SQLite。`queued` 和 `running` 分别表示排队和执行，`blocked` 和 `failed` 保留失败阶段，可在界面恢复。恢复时沿用已保存的 ComfyUI 编号或腾讯 JobId，以及 Blender 已完成阶段的工作文件。产物齐全后状态为 `completed`。切片和试装状态保存在拓展页面的打印记录里。

模型生产流程显示实际运行用时和按七个阶段计的完成度，右栏顶部滚动显示所选任务的实时日志。模型视窗跟随已生成的阶段预览，可按需查看早先的几何、组装、绑定、修复和纹理状态。生成器返回首个网格后才会出现几何预览。

模型视窗中可拖动 3D 模型旋转并用滚轮缩放。浏览器组件随项目本地提供，原始预览图可在 3D 渲染不可用时显示。 [Google model-viewer 4.4.0](https://github.com/google/model-viewer/releases/tag/v4.4.0)

点击顶部「查看运行记录」可选择历史任务。点击「清空案例」可清空任务表单和当前查看的案例。资产完整输出后，点击「保存模型（ZIP）」下载该任务的全部已发布文件。

Agent 针对可恢复错误选择修复动作，复用已完成的阶段，最多自动尝试三次。角色资产的闭合修复可重建曲面、重新绑定并复测尺寸。需重新付费的云端任务由用户确认后提交。

### 当前资产输出

- `asset.glb` 包含几何、骨骼、蒙皮和贴图。`model.blend` 保留可编辑场景，`model.stl` 以毫米输出网格，`texture.png` 为独立贴图。尺寸件同时交付 FreeCAD 工程 `part.FCStd` 和 `part.step`。
- `quality.json` 记录组件、骨架、实测尺寸、公差、面数、非流形边和贴图来源。当前自动处理使用刚体、胸像或人形骨架模板，贴图由已有参考视图投影生成，缺图方向使用中性色。参考图轮廓和关键结构的还原度需用实际生成样件验证。
- 拓展窗口可下载 STL，在 Bambu Studio 使用实际 P2S、打印板、喷嘴和材料预设逐层检查，并分别记录切片和实物试装结果。

使用 `python -m unittest discover -s tests -v` 运行回归测试。测试包含工作流状态恢复和付费提交保护。实际模型、云端凭据和打印硬件用于对应阶段的联调。

可用 [四视角测试样件](tests/fixtures/reference-views/) 核对选图和发送提示。四张 PNG 来自同一个为项目制作的几何体，按 `front`、`left`、`back`、`right` 分别填入正面、左侧、背面和右侧。核对提示时保留确认项未勾选即可查看。
