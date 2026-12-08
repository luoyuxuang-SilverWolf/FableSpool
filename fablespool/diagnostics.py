import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from .jobs import CLOUD_MODELS, FILE_CLOUD_MODELS, LOCAL_CUSTOM, LOCAL_TRIPOSR
from .model_catalog import HUNYUAN_SURFACE_NODE, LOCAL_TRIPOSG
from .support_diagnostics import error_fields
from .tool_install import RUNTIME_DIR
from .workflow import HUNYUAN_MODELS, WorkflowError, json_api, ollama_has_model, tool_environment


TOOL_GUIDES = {
    'blender': 'https://www.blender.org/download/',
    'freecad': 'https://www.freecad.org/downloads.php',
    'ollama': 'https://ollama.com/download/windows',
    'comfy': 'https://docs.comfy.org/installation/comfyui_portable_windows',
}


def tool_candidates(name, tools, *, installed=True):
    executable = {'blender': 'blender', 'freecad': 'FreeCAD'}[name]
    locations = [Path(path) for var in ('ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)', 'LOCALAPPDATA')
                 if installed and (path := os.environ.get(var))]
    patterns = (('blender*/blender.exe', 'Blender Foundation/Blender */blender.exe',
                 'Programs/Blender*/blender.exe', 'Programs/Blender Foundation/Blender */blender.exe',
                 'Steam/steamapps/common/Blender/blender.exe', 'WindowsApps/BlenderFoundation.Blender*/blender.exe') if name == 'blender'
                else ('FreeCAD*/bin/FreeCAD.exe', 'FreeCAD*/FreeCAD.exe', 'Programs/FreeCAD*/bin/FreeCAD.exe'))
    found = {p.resolve() for root in (tools, *locations) for pattern in patterns
             for p in root.glob(pattern) if p.is_file()}
    registry_paths = windows_app_paths(executable + '.exe') if installed else ()
    steam_paths = steam_blender_paths() if installed and name == 'blender' else ()
    for candidate in (*registry_paths, *steam_paths, shutil.which(executable) if installed else None,
                      tools / (executable + '.exe'), tools / RUNTIME_DIR / name / (executable + '.exe')):
        if candidate and Path(candidate).is_file():
            found.add(Path(candidate).resolve())
    return sorted(found)


def windows_app_paths(executable):
    return windows_registry_paths(r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths' + '\\' + executable, '')


def steam_blender_paths():
    installs = windows_registry_paths(
        r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 365670', 'InstallLocation')
    clients = windows_registry_paths(r'SOFTWARE\Valve\Steam', 'SteamPath', 'InstallPath')
    roots = [Path(path) for path in installs]
    roots.extend(Path(path) / 'steamapps/common/Blender' for path in clients)
    return [root / 'blender.exe' for root in roots if root.is_absolute()]


def windows_registry_paths(key_path, *value_names):
    if os.name != 'nt':
        return []
    import winreg
    paths = set()
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, key_path, access=winreg.KEY_READ | view) as key:
                    for name in value_names:
                        try:
                            value, _ = winreg.QueryValueEx(key, name)
                        except OSError:
                            continue
                        if isinstance(value, str) and value.strip():
                            paths.add(os.path.expandvars(value.strip().strip('"')))
            except OSError:
                continue
    return sorted(paths)


def check(identifier, label, status, message, **evidence):
    return {'id': identifier, 'label': label, 'status': status, 'message': message, **evidence}


def service_check(identifier, label, endpoint, expected_field, expected_type, timeout=2):
    try:
        payload = json_api(endpoint, local=True, timeout=timeout)
    except WorkflowError as error:
        if error.code == 'endpoint_unreachable':
            return check(identifier, label, 'unreachable', '启动本机服务并核对端口后重试。',
                         error_code=error.code), None
        return check(identifier, label, 'invalid_response', str(error), **error_fields(error)), None
    if not isinstance(payload.get(expected_field), expected_type):
        return check(identifier, label, 'invalid_response', '请确认该端口由预期的模型服务提供。',
                     error_code='service_invalid_response'), None
    return check(identifier, label, 'ready', '本机服务已响应。'), payload[expected_field]


def service_probe(settings, name, timeout=2):
    if name == 'ollama':
        return service_check(name, 'Ollama', settings.ollama + '/api/tags', 'models', list, timeout)
    return service_check(name, 'ComfyUI', settings.comfy + '/system_stats', 'system', dict, timeout)


def ollama_checks(settings, model=None):
    service, models = service_probe(settings, 'ollama')
    if models is None:
        return [service]
    model = model or settings.ollama_model
    tag = model if ':' in model.rsplit('/', 1)[-1] else model + ':latest'
    installed = ollama_has_model(models, tag)
    message = '{} 已就绪。'.format(tag) if installed else '请下载 {} 后重新检查。'.format(tag)
    return [service, check('ollama_model', '本地规划模型', 'ready' if installed else 'missing_dependency', message)]


def comfy_checks(settings, model, service=None):
    if service is None:
        service, _ = service_probe(settings, 'comfy')
    try:
        graph = settings.workflow(local_model=model)
        if not any(node['inputs'].get('image') == 'FABLE_FRONT' for node in graph.values()):
            raise ValueError
        message = ('自定义 API 文件和正面参考图入口有效。' if model == LOCAL_CUSTOM
                   else '{} 工作流将使用选中的参考图。'.format(HUNYUAN_MODELS[model][0]))
        workflow = check('workflow', 'ComfyUI 工作流', 'ready', message)
    except OSError:
        workflow = check('workflow', 'ComfyUI 工作流', 'invalid_config', '无法读取已配置的工作流文件。')
    except ValueError:
        workflow = check('workflow', 'ComfyUI 工作流', 'invalid_config', '检查 API 格式和 FABLE_FRONT 正面参考图入口。')
    checks = [service, workflow]
    if model in HUNYUAN_MODELS and service['status'] == 'ready':
        label, checkpoint, _ = HUNYUAN_MODELS[model]
        try:
            nodes = json_api(settings.comfy + '/object_info/' + HUNYUAN_SURFACE_NODE, local=True, timeout=3)
        except WorkflowError:
            nodes = {}
        if HUNYUAN_SURFACE_NODE not in nodes:
            workflow.update(status='invalid_config', error_code='geometry_runtime_missing',
                            message='ComfyUI 缺少混元曲面节点。请使用「内置工具」启动应用管理的 ComfyUI 后复检。')
        try:
            endpoint = settings.comfy + '/object_info/ImageOnlyCheckpointLoader'
            node = json_api(endpoint, local=True, timeout=3)['ImageOnlyCheckpointLoader']
            choices = node['input']['required']['ckpt_name'][0]
            known = checkpoint in choices
        except (KeyError, TypeError, IndexError, WorkflowError):
            checks.append(check('comfy_model', '本地几何模型', 'invalid_response', '无法读取 ComfyUI 检查点清单。'))
        else:
            message = ('{} 已出现在 ComfyUI 模型列表。'.format(label) if known else
                       '在 ComfyUI 的 models/checkpoints 中安装 {}。'.format(checkpoint))
            checks.append(check('comfy_model', '本地几何模型', 'ready' if known else 'missing_dependency', message))
    return checks


def tool_check(name, configured, variable):
    identifier = name.lower()
    if not configured:
        return check(identifier, name, 'missing_config', '请设置 {} 或将程序加入 PATH。'.format(variable),
                     error_code='tool_missing')
    path = shutil.which(configured)
    if not path and Path(configured).is_file():
        path = str(Path(configured).absolute())
    if not path:
        return check(identifier, name, 'not_executable', '可执行文件不存在，请检查 {}。'.format(variable),
                     error_code='tool_missing')
    try:
        result = subprocess.run([path, '--version'], check=True, timeout=6, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=tool_environment(),
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError) as error:
        evidence = error_fields(error)
        evidence['error_code'] = 'tool_timeout' if isinstance(error, subprocess.TimeoutExpired) else 'tool_not_executable'
        return check(identifier, name, 'not_executable', '程序无法启动或版本命令未正常退出。', **evidence)
    if identifier == 'blender':
        version = re.search(rb'^Blender (\d+)\.(\d+)(?:\.(\d+))?', result.stdout, re.MULTILINE)
        if not version or (int(version[1]), int(version[2])) < (4, 3):
            return check(identifier, name, 'invalid_config', '请使用 Blender 4.3 或更高版本。',
                         error_code='tool_version_unsupported', version=version[0].decode()[8:] if version else None)
        confirmed = version[0].decode()[8:]
        return check(identifier, name, 'ready', 'Blender {} 已验证。'.format(confirmed), version=confirmed)
    return check(identifier, name, 'ready', '可执行文件能正常启动。')


def cloud_checks(settings, kind, cloud_model=None):
    if cloud_model in FILE_CLOUD_MODELS:
        provider = FILE_CLOUD_MODELS[cloud_model]
        name = 'fal' if provider == 'fal' else provider.title()
        if getattr(settings, provider + '_key'):
            return [check(provider, name, 'configured', '凭据已配置，可在设置中测试连接。')]
        return [check(provider, name, 'missing_config', '请在设置中填写 {} API Key。'.format(name))]
    if not settings.ali_key:
        ali = check('dashscope', '百炼', 'missing_config', '请在右上角设置中填写百炼 API Key。')
    elif urlsplit(settings.ali_url).scheme != 'https' or not urlsplit(settings.ali_url).hostname:
        ali = check('dashscope', '百炼', 'invalid_config', '请设置有效的 HTTPS 接口地址。')
    else:
        ali = check('dashscope', '百炼', 'configured', '凭据已配置，可在设置中测试连接。')
    if kind == 'dimension':
        return [ali]
    if settings.tokenhub_key:
        return [ali, check('tokenhub', '腾讯 TokenHub', 'configured', '凭据已配置，可在设置中测试连接。')]
    if cloud_model:
        return [ali, check('tokenhub', '腾讯 TokenHub', 'missing_config', '所选模型需要 TokenHub API Key。')]
    if not (settings.tencent_id and settings.tencent_key and settings.tencent_region):
        tencent = check('tokenhub', '腾讯 TokenHub', 'missing_config', '请在设置中填写 TokenHub API Key。')
    else:
        try:
            sdk = importlib.util.find_spec('tencentcloud.ai3d.v20250513.ai3d_client')
        except (ImportError, ValueError):
            sdk = None
        tencent = (check('tencent', '腾讯混元', 'configured', '凭据和 SDK 已配置，可在设置中测试连接。') if sdk else
                   check('tencent', '腾讯混元', 'missing_dependency', '请在工作台使用的 Python 环境安装腾讯 ai3d SDK。'))
    return [ali, tencent]


def diagnose(settings, mode, kind, cloud_model=None, local_model=None):
    if mode not in ('local', 'cloud_api') or kind not in ('figurine', 'dimension'):
        raise ValueError('请选择有效的模式和任务类型。')
    if cloud_model and (mode != 'cloud_api' or kind != 'figurine' or cloud_model not in CLOUD_MODELS):
        raise ValueError('请选择有效的云端手办模型。')
    selected = None
    if mode == 'local' or local_model is not None:
        selected = (LOCAL_TRIPOSG if mode == 'local' and kind == 'figurine' and local_model == LOCAL_TRIPOSG else
                    settings.models(mode, kind, cloud_model, local_model=local_model).get('local_model'))
    if mode == 'local':
        checks = ollama_checks(settings)
        if selected == LOCAL_TRIPOSR:
            missing = settings.triposr_missing()
            checks.append(check('triposr', 'TripoSR', 'missing_dependency' if missing else 'configured',
                                '缺少 {}。'.format('、'.join(missing)) if missing
                                else '已找到本地运行环境与权重，生成时检查 CUDA 和推理依赖。'))
        elif selected == LOCAL_TRIPOSG:
            missing = settings.triposg_missing()
            checks.append(check('triposg', 'TripoSG', 'missing_dependency' if missing else 'configured',
                                '实验配方或权重尚未准备。' if missing else '实验配方已找到，可在本地模型中试跑。'))
        elif selected:
            checks.extend(comfy_checks(settings, selected))
    else:
        checks = cloud_checks(settings, kind, cloud_model)
        if cloud_model in FILE_CLOUD_MODELS:
            checks.extend(ollama_checks(settings))
    if kind == 'dimension':
        checks.append(tool_check('FreeCAD', settings.freecad, 'FABLE_FREECAD'))
    checks.append(tool_check('Blender', settings.blender, 'FABLE_BLENDER'))
    return {'mode': mode, 'kind': kind, 'checks': checks}
