"""Check and prepare the desktop's default workflow once per launch."""

from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from .api_errors import ApiError
from .cloud_models import CLOUD_MODELS
from .jobs import PRECISION_MODELS
from .support_diagnostics import environment_fields, error_fields, hardware
from .tool_install import COMFY_PACKAGES
from .workflow import WorkflowError


PASSED = {'ready', 'configured'}
TERMINAL = {'ready', 'failed'}
CLOUD_SETTINGS = {'dashscope', 'tokenhub', 'tencent', 'tripo', 'meshy', 'fal'}
MODELS = {'ollama_model', 'comfy_model'}
MODELING_TOOLS = {'blender', 'freecad'}
TOOL_PHASES = {
    'checking': '正在核对安装包', 'downloading': '正在下载', 'verifying': '正在校验文件',
    'unpacking': '正在解压', 'recovering': '正在恢复工具目录', 'configuring': '正在配置',
    'starting': '正在启动服务', 'completed': '正在复检', 'pausing': '正在暂停下载',
}


class StartupCheck:
    def __init__(self, desktop):
        self.desktop = desktop
        self.lock = Lock()
        self.ready = Event()
        self.state = None

    def begin(self, body):
        if not isinstance(body, dict) or set(body) - {'mode', 'kind', 'local_model', 'cloud_model', 'retry', 'comfy_package'}:
            raise ValueError('启动检测参数无效。')
        mode, kind = body.get('mode', 'local'), body.get('kind', 'figurine')
        local, cloud = body.get('local_model'), body.get('cloud_model')
        if (mode not in ('local', 'cloud_api') or kind not in ('figurine', 'dimension') or
                any(value is not None and not isinstance(value, str) for value in (local, cloud))):
            raise ValueError('请选择有效的启动检测工作流。')
        package = body.get('comfy_package')
        if package is not None and (not isinstance(package, str) or package not in COMFY_PACKAGES):
            raise ValueError('请选择支持的 ComfyUI 工具包。')
        target = (mode, kind, cloud if mode == 'cloud_api' and kind == 'figurine' and cloud in CLOUD_MODELS else None,
                  local if local in PRECISION_MODELS else None)
        with self.lock:
            if self.state is None or self.state['phase'] == 'failed' and body.get('retry') is True:
                self.state = {'phase': 'checking', 'title': '正在检查运行环境'}
                Thread(target=self.run, args=(target, package), name='startup-environment', daemon=True).start()
            return dict(self.state)

    def status(self):
        with self.lock:
            state = dict(self.state) if self.state else {'phase': 'checking', 'title': '正在检查运行环境'}
        check_id = state.get('check_id')
        if state['phase'] != 'configuring' or check_id not in ('ollama', 'comfy', 'blender', 'ollama_model'):
            return state
        if check_id == 'ollama_model':
            progress = self.desktop.planner.progress(self.desktop.cloud.base)
        else:
            progress = self.desktop.tool_install_progress or {}
            if progress.get('tool') != check_id:
                return state
        if progress.get('phase') in TOOL_PHASES:
            state.update(title=TOOL_PHASES[progress['phase']] + ' ' + state['label'],
                         downloaded=progress.get('downloaded'), total=progress.get('total'),
                         step=progress['phase'])
        return state

    def busy(self):
        with self.lock:
            return self.state is not None and self.state['phase'] not in TERMINAL

    def update(self, phase, title, **fields):
        with self.lock:
            self.state = {**self.state, 'phase': phase, 'title': title, **fields}

    def run(self, target, comfy_package):
        app = self.desktop
        case = uuid4().hex
        check = None
        modeling_tools = []
        attempted = set()
        self.update('checking', '正在检查运行环境', case_id=case)

        def checking(title, completed, total):
            if self.state['phase'] == 'checking':
                self.update('checking', title, inspected_groups=completed, total_groups=total, check_id=None, step=None)

        def can_repair(item):
            action = item.get('repair_action')
            return action and action not in attempted and len(item.get('candidates') or ()) <= 1

        try:
            app.activity.record_diagnostic('environment_snapshot', component='startup', case_id=case,
                                           **environment_fields(app.cloud.base.tools))
            wait_started = None
            while not app.stop.is_set():
                if app.repair_environment_lock.locked():
                    install = app.tool_install_progress or {}
                    if install.get('tool'):
                        labels = {'ollama': 'Ollama', 'comfy': 'ComfyUI', 'blender': 'Blender'}
                        tool = install['tool']
                        self.update('configuring', '正在恢复上次配置', check_id=tool, label=labels.get(tool, tool))
                    app.stop.wait(.5)
                    continue
                result = app.startup_environment(target, checking)
                checks = result['checks']
                modeling_tools = [item for item in checks if item['id'] in MODELING_TOOLS]
                if len(modeling_tools) == 2:
                    preferred = next((item for item in modeling_tools if can_repair(item)), modeling_tools[0])
                    checks = [item for item in checks if item['id'] not in MODELING_TOOLS or item is preferred]
                pending = [item for item in checks if item['status'] not in PASSED]
                counts = {'completed_checks': len(checks) - len(pending), 'total_checks': len(checks), 'total_groups': None}
                if not pending:
                    for check in (item for item in checks if item['id'] in CLOUD_SETTINGS):
                        self.update('checking', '正在验证 ' + check['label'], step='connecting', **counts)
                        probe = app.cloud.probe(check['id'], {})
                        if probe['status'] == 'error':
                            raise ApiError(probe['message'], 'startup_cloud_connection_failed')
                    app.activity.record_diagnostic('startup_check', case_id=case, component='startup', phase='checking',
                                                   status='ready', completed_count=len(checks))
                    self.update('ready', '运行环境已就绪', downloaded=None, total=None, step=None, **counts)
                    self.ready.set()
                    return
                active = next((item for item in pending if item['status'] == 'starting'), None)
                if active:
                    check = active
                    downloading = bool(active.get('model_download'))
                    step = active.get('step') or ('downloading' if downloading else 'starting')
                    self.update('configuring', active['message'], check_id=active['id'], label=active['label'],
                                downloaded=active.get('downloaded'), total=active.get('total'),
                                step=step, **counts)
                    if downloading:
                        wait_started = None
                    elif not wait_started or wait_started[0] != active['id']:
                        wait_started = active['id'], monotonic()
                    elif monotonic() - wait_started[1] > 100:
                        raise ApiError('本地服务等待超时。请在内置工具中查看启动状态。', 'service_start_timeout')
                    app.stop.wait(1)
                    continue
                wait_started = None
                self.update('checking', '正在检查运行环境', downloaded=None, total=None, step=None, **counts)
                # Check executable paths and services before requesting any model weights.
                check = next((item for item in pending if item['id'] not in MODELS), pending[0])
                action = check.get('repair_action')
                if not can_repair(check):
                    raise ApiError(check['message'], check.get('error_code') or 'startup_manual_required')
                package = comfy_package or 'nvidia_cu126'
                if action == 'install_comfy' and comfy_package is None and not hardware().get('gpu', '').startswith('NVIDIA'):
                    raise ApiError('请选择与显卡匹配的 ComfyUI 安装包。', 'startup_gpu_selection')
                attempted.add(action)
                self.update('configuring', '正在配置 ' + check['label'], check_id=check['id'], label=check['label'])
                app.activity.record_diagnostic('startup_check', case_id=case, component='startup', phase='configuring',
                                               check=check['id'], status='started', related_case_id=check.get('diagnostic_id'))
                repair_target = ('local', 'dimension', None, None) if action == 'freecad' else ('local', 'figurine', None, target[3])
                result = app.repair_environment(repair_target, [action], {}, package)
                if app.stop.is_set():
                    return
                if message := result.get('repair_errors', {}).get(check['id']):
                    if check['id'] == 'blender' and any(item['id'] == 'freecad' and can_repair(item) for item in modeling_tools):
                        continue
                    raise ApiError(message, 'startup_repair_failed')
        except Exception as error:  # Always return an actionable state when the background check fails.
            if app.stop.is_set():
                return
            check_id = check['id'] if check else None
            details = error_fields(error)
            code = details['error_code'] or 'startup_check_failed'
            message = str(error) if isinstance(error, (ApiError, WorkflowError)) else '无法完成环境检查。请检查设置后重试。'
            if check_id in ('ollama', 'comfy', 'blender'):
                progress = app.tool_install_progress or {}
                if progress.get('tool') == check_id and progress['phase'] == 'failed':
                    code = progress.get('error_code') or code
                    message = progress.get('error') or message
            if check_id in MODELING_TOOLS:
                message += ' 配置 Blender 或 FreeCAD 中的任一个即可进入工作台。'
            details['error_code'] = code
            app.activity.record_diagnostic('startup_check', case_id=case, component='startup', phase='checking',
                                           check=check_id, status='failed', related_case_id=check.get('diagnostic_id') if check else None,
                                           **details)
            destination = 'local' if check_id in MODELS else 'providers' if check_id in CLOUD_SETTINGS else 'tools'
            self.update('failed', '运行环境需要处理', check_id=check_id, settings_section=destination,
                        guide=check.get('guide') if check else None,
                        modeling_guides={item['id']: item['guide'] for item in modeling_tools if item.get('guide')},
                        label=check['label'] if check else None, message=message, error_code=code)
