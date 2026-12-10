"""Run the production queue and deliver validated assets over desktop IPC."""

import json
import os
import sqlite3
import subprocess
import webbrowser
from contextlib import ExitStack, closing, contextmanager
from copy import copy
from http.client import HTTPException
from pathlib import Path
from threading import Event, Lock, Thread
from tempfile import TemporaryFile
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from .activity_log import ActivityLog
from .api_errors import ApiError
from .artifacts import MANIFEST, available_artifacts, delivery_checks, file_size, write_json
from .cloud_run import cloud_figurine, cloud_provider
from .cloud_models import CLOUD_MODELS
from .cloud_settings import CloudSettings
from .diagnostics import TOOL_GUIDES, cloud_checks, comfy_checks, diagnose, ollama_checks, service_probe, tool_candidates, tool_check
from .exports import ExportLocation, save_files
from .jobs import FILE_CLOUD_MODELS, FILE_MODEL_FIELDS, JobStore
from .model_catalog import LOCAL_CAPABILITIES, needs_comfy
from .local_task import cancel_comfy, run_local_process
from .local_services import DESKTOP_COMFY_PORT, OLLAMA_ADDRESS, local_services, managed_service_files, unreadable_model_directory
from .migration import Migration
from .model_files import MODEL_FILES
from .planning_model import PULL_PHASES, PlanningModel
from .startup_check import StartupCheck
from .progress import event
from .repair import REPAIR_FILES, REPAIR_PROJECT, RepairWorkspace
from .support_diagnostics import active_diagnostics, diagnostic, environment_fields, error_fields, file_evidence
from .queue_runner import process_jobs, worker_lock
from .recipes import INCOMPATIBLE, compatible
from .tool_install import (COMFY_PACKAGES, ToolInstallError, identify_archive, install_tool, release as tool_release,
                           supported as can_install_tools)
from .workbench import CLOUD_SETTINGS_PATH, JOB_PATH, LOCAL_MODEL_ACTION, Workbench, can_bundle, job_asset
from .workflow import Settings, WorkflowError


PROVIDER_CONSOLES = {
    'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
    'https://console.cloud.tencent.com/tokenhub/apikey?regionId=1',
    'https://developers.tripo3d.com/en/keys',
    'https://www.meshy.ai/developers/keys',
    'https://fal.ai/dashboard/keys',
    'https://console.cloud.tencent.com/cam/capi',
    'https://github.com/luoyuxuang-SilverWolf/FableSpool/releases',
    *TOOL_GUIDES.values(),
}
KNOWN_TOOLS = ('ollama/ollama.exe', 'ComfyUI_windows_portable/ComfyUI/main.py',
               'blender-4.5.16-windows-x64/blender.exe', 'TripoSR/run.py')
MEDIA_FILES = {'front.png', 'left.png', 'back.png', 'right.png', 'texture.png',
               'raw.glb', 'asset.glb', 'preview.glb', 'part.stl', 'model.stl', 'bust.stl'}


def open_provider(url):
    if url not in PROVIDER_CONSOLES or not webbrowser.open(url):
        raise ValueError('无法在默认浏览器打开配置页面。')


class DesktopProduction:
    def __init__(self, workspace):
        self.workspace = workspace.resolve()
        self.store = JobStore(self.workspace / 'production')
        self.activity = ActivityLog(self.store.root / 'activity-logs')
        self.exports = ExportLocation(self.workspace)
        self.repair = RepairWorkspace(self.workspace, self.store, self.exports)
        self.tools_file = self.store.root / 'local-tools.json'
        self.tool_paths_file = self.store.root / 'tool-paths.json'
        self.tools_warning = ''
        self.cloud = CloudSettings(self.store.root, self.tool_settings(self.load_tools()))
        self.workbench = Workbench(self.store, self.cloud.base, self.cloud)
        self.workbench.local_models.activity = self.activity
        self.services = ExitStack()
        self.launches = {}
        self.service_lock = Lock()
        self.lock = Lock()
        self.repair_environment_lock = Lock()
        self.install_tools_lock = Lock()
        self.tool_install_progress = None
        self.tool_downloads_file = self.store.root / 'tool-downloads.json'
        self.migration = Migration(self.store, self.cloud, self.lock)
        self.stop = Event()
        self.planner = PlanningModel(self.activity, self.open_diagnosis, self.ensure_planner_service, self.stop)
        self.startup = StartupCheck(self)
        self.startup_gate = os.environ.get('FABLESPOOL_STARTUP_GATE') == '1'
        self.runtime_file = self.store.root / 'runtime-preferences.json'
        self.keep_awake = True
        if self.runtime_file.is_file():
            try:
                self.keep_awake = json.loads(self.runtime_file.read_text(encoding='utf-8')).get('keep_awake') is not False
            except (OSError, ValueError, AttributeError):
                pass
        self.power_worker = Thread(target=self.manage_wake_state, name='fablespool-power', daemon=True) if os.name == 'nt' else None
        self.worker = self.make_worker('local')
        self.cloud_worker = self.make_worker('cloud')

    def load_tools(self):
        if self.tools_file.is_file():
            try:
                path = Path(json.loads(self.tools_file.read_text(encoding='utf-8'))['tools'])
                configured = (self.workspace / path).resolve()
                if configured.is_dir():
                    return configured
                self.tools_warning = '原工具路径已失效，正在使用工作区旁的工具目录。'
            except (OSError, KeyError, TypeError, ValueError):
                self.tools_warning = '工具路径配置无法读取，正在使用工作区旁的工具目录。'
        beside = self.workspace.parent / 'tools'
        return beside if beside.is_dir() else self.workspace / 'tools'

    def tool_paths(self):
        try:
            data = json.loads(self.tool_paths_file.read_text(encoding='utf-8'))
            return {name: path for name, path in data.items()
                    if name in ('blender', 'freecad', 'ollama_models') and isinstance(path, str) and Path(path).is_absolute()}
        except (OSError, ValueError, AttributeError):
            return {}

    def tool_settings(self, tools):
        settings = Settings(tools=tools, default_comfy_port=DESKTOP_COMFY_PORT)
        for name, path in self.tool_paths().items():
            setattr(settings, name, path)
        return settings

    def __enter__(self):
        self.activity.record('desktop_started')
        self.store.recover()
        self.worker.start()
        self.cloud_worker.start()
        if self.power_worker:
            self.power_worker.start()
        pending = self.pending_tool_downloads()
        if self.startup_gate:
            # Startup decides whether a pending Blender download is still needed.
            pending.pop('blender', None)
        if pending and can_install_tools():
            self.tool_install_progress = {'tool': next(iter(pending)), 'phase': 'checking', 'downloaded': 0, 'total': 0}
            self.repair_environment_lock.acquire()
            Thread(target=self.resume_tool_downloads, args=(pending,), name='tool-download-resume', daemon=True).start()
        return self

    def __exit__(self, *_):
        self.activity.record('desktop_stopping')
        self.workbench.local_models.close()
        self.stop.set()
        if self.power_worker:
            self.power_worker.join(timeout=1)
        self.worker.join(timeout=1)
        self.cloud_worker.join(timeout=1)
        with self.service_lock:
            self.services.close()

    def manage_wake_state(self):
        import ctypes

        set_state = ctypes.windll.kernel32.SetThreadExecutionState
        set_state.argtypes = [ctypes.c_uint32]
        set_state.restype = ctypes.c_uint32
        continuous = 0x80000000
        system_required = 0x00000001
        held = False
        try:
            while not self.stop.is_set():
                try:
                    active = self.keep_awake and (self.repair.lock.locked() or self.store.has_active())
                except sqlite3.Error:
                    active = held and self.keep_awake
                if active != held and set_state(continuous | (system_required if active else 0)):
                    held = active
                self.stop.wait(1)
        finally:
            if held:
                set_state(continuous)

    def select_tools(self, directory):
        tools = Path(directory).resolve(strict=True)
        if not any((tools / path).is_file() for path in KNOWN_TOOLS) and not any(
                tool_candidates(name, tools, installed=False) for name in ('blender', 'freecad')):
            raise ValueError('请选择包含 Blender、Ollama、ComfyUI 或 TripoSR 的 tools 文件夹。')
        with self.lock, self.workbench.local_models.lock:
            if self.install_tools_lock.locked():
                raise ValueError('请等待工具安装结束，再更换工具目录。')
            if self.workbench.local_models.busy() or self.planner.busy():
                raise ValueError('请暂停本地模型下载，再更换工具目录。')
            if self.jobs_using_tools():
                raise ValueError('请等待当前生产队列结束，再更换工具目录。')
            try:
                location = tools.relative_to(self.workspace)
            except ValueError:
                location = Path('..') / tools.relative_to(self.workspace.parent) if self.workspace.parent in tools.parents else tools
            settings = self.tool_settings(tools)
            write_json(self.tools_file, {'tools': str(location)})
            self.tools_warning = ''
            if tools != self.cloud.base.tools:
                with self.service_lock, self.cloud.lock:
                    self.services.close()
                    self.launches.clear()
                    self.tool_install_progress = None
                    self.cloud.base = settings
            return {'path': str(tools)}

    def start_services(self, mode, kind, cloud_model=None, *, local_model=None, only=None, wait=False,
                       wait_limit=90, should_stop=None):
        needed = []
        if mode == 'local' or cloud_model in FILE_CLOUD_MODELS:
            needed.append('ollama')
        if mode == 'local' and kind == 'figurine' and needs_comfy(local_model):
            needed.append('comfy')
        if only:
            needed = [name for name in needed if name == only]
        with self.service_lock:
            if self.stop.is_set():
                return {}
            settings = self.cloud.base
            for name in needed:
                previous = self.launches.get(name)
                if previous and previous[0].poll() is None:
                    continue
                self.launches.pop(name, None)
                log_path = self.service_log(name)
                offset = file_size(log_path)
                processes = self.services.enter_context(local_services(
                    settings, self.store.root, planning=name == 'ollama', geometry=name == 'comfy'))
                if processes:
                    self.launches[name] = (processes[0], monotonic(), offset)
            launches = {name: self.launches.get(name) for name in needed}
        outcomes = {}
        if wait:
            for name, launch in launches.items():
                began = monotonic()
                process, started, offset = launch if launch else (None, began, 0)
                port = urlsplit(getattr(settings, name)).port
                reached_api = False
                while not self.stop.is_set():
                    if should_stop and should_stop():
                        return outcomes
                    check, _ = service_probe(settings, name, timeout=1)
                    reached_api = check['status'] == 'ready'
                    if (reached_api or process is None or process.poll() is not None or
                            monotonic() - began >= wait_limit):
                        break
                    self.stop.wait(.4)
                if not self.stop.is_set():
                    exit_code = process.poll() if process else None
                    warming = process is not None and exit_code is None and monotonic() - started < 90
                    outcomes[name] = 'ready' if reached_api else 'starting' if warming else 'failed'
                    diagnostic('tool_service', tool=name, phase='startup', port=port,
                               elapsed_ms=round((monotonic() - began) * 1000), timeout_ms=wait_limit * 1000,
                               status=outcomes[name], exit_code=exit_code,
                               error_code=None if reached_api or warming else (
                                   'service_exit' if exit_code is not None else 'service_start_timeout' if process else
                                   check.get('error_code', 'service_invalid_response')),
                               evidence=file_evidence(self.service_log(name), offset) if launch and not reached_api else ())
        return outcomes

    def service_log(self, name):
        return self.store.root / ('comfyui.log' if name == 'comfy' else 'ollama.log')

    def install_status(self):
        progress = self.tool_install_progress
        if not progress or progress['phase'] != 'starting':
            return progress
        name = progress['tool']
        check, _ = service_probe(self.cloud.base, name, timeout=.6)
        launch = self.launches.get(name)
        if check['status'] == 'ready':
            state, error_code, message = 'completed', None, None
        elif launch and launch[0].poll() is None and monotonic() - launch[1] < 90:
            return progress
        else:
            state, error_code, message = 'failed', 'service_start_failed', '工具已安装，服务尚未就绪。请查看诊断并重新检测。'
        case = progress['diagnostic_id']
        with self.lock:
            if self.tool_install_progress is progress:
                self.activity.record_diagnostic('tool_setup', case_id=case, component=name, tool=name,
                                                phase=state, previous_phase='starting', error_code=error_code,
                                                evidence=file_evidence(self.service_log(name), launch[2]) if launch and message else ())
                if state == 'completed':
                    self.activity.resolve_case(name, case)
                self.tool_install_progress = {**progress, 'phase': state, 'error': message}
            return self.tool_install_progress

    def ensure_planner_service(self):
        return self.start_services('local', 'figurine', only='ollama', wait=True)

    def start_planner_download(self):
        with self.lock:
            if self.stop.is_set():
                raise ApiError('工作台正在关闭，请重新打开后重试。', 'queue_unavailable', 503)
            self.planner.start(self.cloud.base)

    def check_job_dependencies(self, settings, request, models, *, saved_plan=False):
        mode, kind = request['mode'], request['kind']
        if not saved_plan and mode == 'local':
            checks = ollama_checks(settings, models['planning'])
            files = managed_service_files(settings, 'ollama')
            if checks[0]['status'] == 'unreachable' and files and all(path.is_file() for path in files):
                self.start_services('local', kind, only='ollama', wait=True, wait_limit=8)
                checks = ollama_checks(settings, models['planning'])
            if checks[0]['status'] != 'ready':
                self.dependency_error('启动 Ollama 并检查本地规划模型后，再开始生成。', 'planner_service_unavailable', 'local')
            if checks[1]['status'] != 'ready':
                self.dependency_error('请先在「本地模型」下载 {}。'.format(models['planning']), 'planner_model_missing', 'local')
        if mode != 'local':
            return
        if kind == 'figurine' and needs_comfy(models.get('local_model')):
            identifier = models['local_model']
            service, _ = service_probe(settings, 'comfy')
            if service['status'] != 'ready':
                files = managed_service_files(settings, 'comfy')
                if not files or any(not path.is_file() for path in files):
                    self.dependency_error('请先在「内置工具」配置 ComfyUI。', 'generation_tool_missing', 'tools')
                self.start_services('local', kind, local_model=identifier, only='comfy', wait=True, wait_limit=20)
                service, _ = service_probe(settings, 'comfy')
            if service['status'] != 'ready':
                self.dependency_error('ComfyUI 尚未就绪。请在「内置工具」确认启动状态。', 'generation_tool_starting', 'tools')
            for check in comfy_checks(settings, identifier, service=service)[1:]:
                if check['status'] != 'ready':
                    reason, destination = ('generation_weights_missing', 'local') if check['status'] == 'missing_dependency' else (
                        'generation_workflow_invalid', 'tools')
                    self.dependency_error(check['message'], reason, destination)
        tool = 'freecad' if kind == 'dimension' else 'blender'
        if tool_check(tool, getattr(settings, tool), 'FABLE_' + tool.upper())['status'] != 'ready':
            self.dependency_error('请先在「内置工具」配置 {}。'.format('FreeCAD' if kind == 'dimension' else 'Blender'),
                                  'generation_tool_missing', 'tools')

    def dependency_error(self, message, code, destination):
        component = 'planner' if code.startswith('planner_') else 'environment'
        case_id = self.open_diagnosis(component)
        self.activity.record_diagnostic('generation_preflight', case_id=case_id, component=component,
                                        status='blocked', error_code=code)
        raise ApiError(message, code, 409, details={'diagnostic_id': case_id, 'settings_section': destination})

    def describe_diagnostics(self, result, local_model=None):
        settings = self.cloud.base
        result['environment'] = {
            'workspace': str(self.workspace), 'tools': str(settings.tools),
            'ollama': settings.ollama, 'comfy': settings.comfy, 'blender': settings.blender, 'warning': self.tools_warning,
        }
        if self.tools_warning:
            ready = any((settings.tools / path).is_file() for path in KNOWN_TOOLS)
            result['checks'].insert(0, {'id': 'tools', 'label': '工具目录', 'status': 'invalid_config',
                                        'message': self.tools_warning, 'repair_action': 'tools' if ready else None})
        for check in result['checks']:
            name = check['id']
            state = check['status']
            if state in ('ready', 'configured'):
                continue
            if name in TOOL_GUIDES:
                check['guide'] = TOOL_GUIDES[name]
            elif name in ('workflow', 'comfy_model'):
                check['guide'] = TOOL_GUIDES['comfy']
            if name in ('blender', 'freecad'):
                candidates = [str(path) for path in tool_candidates(name, settings.tools)
                              if str(path) != getattr(settings, name)]
                if name == 'blender':
                    candidates = [path for path in candidates if tool_check(name, path, '')['status'] == 'ready']
                if candidates:
                    check.update(repair_action=name, candidates=candidates)
                    if name == 'blender':
                        check['repair_label'] = '自动配置' if len(candidates) == 1 else '配置选中版本'
                elif name == 'blender' and can_install_tools():
                    check.update(repair_action='install_blender', repair_label='下载 Blender')
            if name == 'ollama_model' and settings.ollama == OLLAMA_ADDRESS:
                progress = self.planner.progress(settings)
                if progress.get('phase') in PULL_PHASES:
                    check.update(status='starting', message='正在下载或校验规划模型。', model_download=name,
                                 downloaded=progress.get('downloaded'), total=progress.get('total'), step=progress['phase'])
                elif (launch := self.launches.get('ollama')) and launch[0].poll() is None and (
                        'planner_manifest_permission' in file_evidence(self.service_log('ollama'), launch[2])):
                    check.update(error_code='planner_manifest_permission',
                                 message='Ollama 无法读取模型清单。请选择当前账户可访问的模型文件夹，然后重新检查。')
                else:
                    check['repair_action'] = name
                    if progress.get('phase') == 'failed':
                        check.update(message=progress['error'], error_code=progress['error_code'])
            if name in ('ollama', 'comfy') and state == 'unreachable':
                files = managed_service_files(settings, name)
                missing = next((file for file in files if not file.is_file()), None)
                if missing:
                    missing_files = [
                        'python_embeded/python.exe' if file.name.lower() == 'python.exe'
                        else 'ComfyUI/main.py' if file.name.lower() == 'main.py' else file.name
                        for file in files if not file.is_file()
                    ]
                    check.update(status='missing_config', error_code='tool_missing', missing_files=missing_files,
                                 message='工具目录中缺少 {}。请选择正确目录或查看安装说明。'.format(missing_files[0]))
                    if can_install_tools():
                        check.update(repair_action='install_' + name, repair_label='下载并配置')
                elif files:
                    previous = self.launches.get(name)
                    if previous and previous[0].poll() is None and monotonic() - previous[1] < 90:
                        check.update(status='starting', message='服务正在启动。请稍后重新检测，启动失败时可查看 production 中的服务日志。')
                    else:
                        check['repair_action'] = name
            if name in ('ollama', 'comfy') and state == 'invalid_response':
                check['error_code'] = 'service_invalid_response'
        if result['mode'] == 'local' and result['kind'] == 'figurine':
            identifier = local_model or settings.default_local_model
            self.describe_weights(result['checks'], settings, identifier)
        self.record_checks(result)
        return result

    def record_checks(self, result):
        settings = self.cloud.base
        for item in result['checks']:
            name, state = item['id'], item['status']
            component = name if name in ('blender', 'freecad', 'ollama', 'comfy') else 'environment'
            if name in ('ollama_model', 'comfy_model'):
                component = 'planner' if name == 'ollama_model' else 'weights'
            active = self.activity.active_case(component)
            failed = state not in ('ready', 'configured', 'starting')
            if not failed and not active:
                continue
            case_id = active or self.open_diagnosis(component)
            details = {key: item.get(key) for key in ('error_code', 'error_type', 'missing_files', 'http_status',
                                                      'winerror', 'errno', 'exit_code', 'version', 'total')}
            if failed:
                details['downloaded'] = item.get('downloaded')
            if failed:
                item['diagnostic_id'] = case_id
                details['error_code'] = details['error_code'] or (
                    'weights_missing' if component in ('planner', 'weights') else 'environment_invalid')
            resolved = getattr(settings, component, None)
            if component in ('blender', 'freecad') and resolved:
                path = Path(resolved)
                parts = tuple(part.lower() for part in path.parts)
                details['source'] = 'steam' if 'steamapps' in parts else (
                    'managed' if '.fablespool-runtime' in parts else 'portable' if path.is_relative_to(settings.tools) else 'configured')
            if component in ('ollama', 'comfy'):
                details.update(port=urlsplit(getattr(settings, component)).port or 80,
                               port_open=state in ('ready', 'invalid_response'))
            self.activity.observe_check(name, {**details, 'component': component, 'case_id': case_id,
                                               'status': 'failed' if failed else state, 'phase': state,
                                               'check': name, 'mode': result['mode'], 'kind': result['kind']})

    def open_diagnosis(self, component):
        case_id = self.activity.active_case(component)
        if case_id:
            return case_id
        case_id = self.activity.case_for(component)
        self.activity.record_diagnostic('environment_snapshot', component=component, case_id=case_id,
                                        **environment_fields(self.cloud.base.tools, include_hardware=True))
        return case_id

    def describe_weights(self, checks, settings, identifier):
        if identifier not in MODEL_FILES or not managed_service_files(settings, 'comfy'):
            return
        model = next(row for row in self.workbench.local_models.status(settings)['models'] if row['id'] == identifier)
        item = next((check for check in checks if check['id'] == 'comfy_model'), None)
        state = model['state']
        if not item:
            item = {'id': 'comfy_model', 'label': '本地几何模型'}
            checks.append(item)
        if state in ('downloading', 'verifying', 'pausing'):
            item.update(status='starting', message='正在下载或校验模型权重。', model_download=identifier,
                        downloaded=model['current_bytes'], total=model['total_bytes'], step=state)
        elif state == 'ready' and not model.get('error'):
            if 'status' not in item:
                item.update(status='ready', message='已找到 {} 权重文件。'.format(model['label']))
            if not model.get('used'):
                item.update(repair_action='comfy_model', repair_label='校验并修复')
        elif state == 'unavailable':
            item.update(status='invalid_config', message='模型目录路径无效，请重新选择工具目录。')
        else:
            item.update(status='missing_dependency',
                        message=model.get('error') or '权重缺失、不完整或与预期大小不符。')
            if not model.get('used'):
                item['repair_action'] = 'comfy_model'

    def environment(self, mode, kind, cloud_model=None, local_model=None):
        return self.describe_diagnostics(diagnose(self.cloud.effective(), mode, kind, cloud_model, local_model), local_model)

    def startup_environment(self, target, progress):
        mode, kind, cloud_model, local_model = target
        settings = self.cloud.effective()
        runtime = settings.geometry_python.is_file()
        runtime_check = {'id': 'geometry_runtime', 'label': '本地几何运行环境',
                         'status': 'ready' if runtime else 'missing_dependency',
                         'error_code': None if runtime else 'geometry_runtime_missing',
                         'message': '已找到几何处理组件。' if runtime else
                         '缺少本地几何处理组件。请重新构建预览或重新安装完整客户端。'}

        def modeling_tools():
            blender = tool_check('Blender', settings.blender, 'FABLE_BLENDER')
            if blender['status'] == 'ready':
                return [blender]
            freecad = tool_check('FreeCAD', settings.freecad, 'FABLE_FREECAD')
            return [freecad] if freecad['status'] == 'ready' else [blender, freecad]

        groups = [
            ('Ollama 和本地规划模型', lambda: ollama_checks(settings)),
            ('ComfyUI 和本地几何模型', lambda: comfy_checks(settings, local_model or settings.default_local_model)),
            ('Blender 或 FreeCAD', modeling_tools),
            ('本地几何运行环境', lambda: [runtime_check]),
        ]
        if mode == 'cloud_api':
            groups.append(('默认云服务配置', lambda: cloud_checks(settings, kind, cloud_model)))
        result = {'mode': 'local', 'kind': 'figurine', 'checks': []}
        for index, (label, inspect) in enumerate(groups):
            progress('正在检查 ' + label, index, len(groups))
            result['checks'].extend(inspect())
        return self.describe_diagnostics(result, local_model)

    def repair_tool(self, name, requested=None):
        with self.lock:
            settings = self.cloud.base
            matches = [str(path) for path in tool_candidates(name, settings.tools) if str(path) != getattr(settings, name)]
            if name == 'blender':
                matches = [path for path in matches if tool_check(name, path, '')['status'] == 'ready']
            if requested is not None:
                if requested not in matches:
                    raise ValueError('工具候选路径已变化，请重新检测。')
                matches = [requested]
            if len(matches) > 1:
                raise ValueError('找到多个候选工具，请选择要使用的路径。')
            if matches:
                self.save_tool_path(name, Path(matches[0]))
                return
        raise ValueError('未找到可以启动的工具。请选择正确的 tools 目录或查看安装说明。')

    def save_tool_path(self, name, path):
        if name != 'ollama_models':
            status = tool_check(name, str(path), '')
            if status['status'] != 'ready':
                raise ValueError(status['message'])
        write_json(self.tool_paths_file, {**self.tool_paths(), name: str(path)})
        with self.cloud.lock:
            updated = copy(self.cloud.base)
            setattr(updated, name, str(path))
            self.cloud.base = updated

    def select_blender(self, source):
        if active_diagnostics():
            return self.configure_blender_path(source)
        case_id = self.open_diagnosis('blender')
        with self.activity.scoped(case_id, 'blender', tool='blender'):
            try:
                result = self.configure_blender_path(source)
            except ValueError as error:
                diagnostic('diagnostic_check', phase='checking', status='failed',
                           **{**error_fields(error), 'error_code': 'tool_not_executable'})
                raise ApiError(str(error), 'blender_path_invalid', details={'diagnostic_id': case_id}) from None
            diagnostic('tool_setup', phase='completed', status='completed', source='manual')
            self.activity.resolve_case('blender', case_id)
            return result

    def configure_blender_path(self, source):
        try:
            path = Path(source).resolve(strict=True)
        except OSError:
            raise ValueError('所选 Blender 路径不存在或无法访问。') from None
        if path.is_dir():
            path = path / 'blender.exe'
            if not path.is_file():
                raise ValueError('所选文件夹中没有 blender.exe。请选择 Blender 的安装文件夹。')
        if path.name.lower() != 'blender.exe' or not path.is_file():
            raise ValueError('请选择安装目录内的 blender.exe。')
        with self.lock:
            self.save_tool_path('blender', path)
        return {'path': str(path)}

    def select_freecad(self, source):
        folder = Path(source)
        path = next((file for file in (folder / 'bin/FreeCAD.exe', folder / 'FreeCAD.exe') if file.is_file()), None)
        if path is None:
            raise ApiError('所选文件夹中找不到 FreeCAD.exe。请选择 FreeCAD 安装文件夹。', 'tool_missing')
        with self.lock:
            self.save_tool_path('freecad', path.resolve(strict=True))
        return {'path': str(path)}

    def jobs_using_tools(self):
        return (not self.startup_gate or self.startup.ready.is_set()) and self.store.has_active()

    def select_ollama_models(self, source):
        try:
            folder = Path(source).resolve(strict=True)
            with TemporaryFile(dir=folder):
                pass
        except OSError:
            raise ApiError('所选目录不可写。请选择当前账户可以读写的模型文件夹。', 'tool_permission_denied') from None
        if inaccessible := unreadable_model_directory(folder):
            raise ApiError('Ollama 无法读取目录 {}。请选择各级上级目录均可读取的模型路径。'.format(inaccessible),
                           'planner_manifest_permission')
        with self.lock, self.service_lock:
            if self.planner.busy() or self.install_tools_lock.locked() or self.jobs_using_tools():
                raise ApiError('请等待下载或生成任务结束，再更换模型文件夹。', 'tool_busy')
            launch = self.launches.get('ollama')
            if not launch or launch[0].poll() is not None:
                service, _ = service_probe(self.cloud.base, 'ollama', timeout=1)
                if service['status'] != 'unreachable':
                    raise ApiError('Ollama 由系统或其他程序启动。请先退出该 Ollama 服务，再选择模型文件夹。', 'tool_busy')
            self.save_tool_path('ollama_models', folder)
            if launch and launch[0].poll() is None:
                launch[0].terminate()
                try:
                    launch[0].wait(timeout=5)
                except subprocess.TimeoutExpired:
                    raise ApiError('模型目录已保存，正在等待 Ollama 退出。请稍后重新检查。', 'tool_busy') from None
            self.launches.pop('ollama', None)
            self.activity.record_diagnostic('tool_setup', tool='ollama', component='ollama', phase='configuring',
                                            status='completed', source='manual')
        return {'path': str(folder)}

    def pending_tool_downloads(self):
        try:
            state = json.loads(self.tool_downloads_file.read_text(encoding='utf-8'))
            if state.get('tools') == str(self.cloud.base.tools):
                return {name: variant for name, variant in state['packages'].items()
                        if name in ('ollama', 'comfy', 'blender') and isinstance(variant, str) and variant in COMFY_PACKAGES}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return {}

    def save_tool_downloads(self, pending):
        write_json(self.tool_downloads_file, {'tools': str(self.cloud.base.tools), 'packages': pending})

    def resume_tool_downloads(self, pending):
        try:
            for name, variant in pending.items():
                if self.stop.is_set():
                    break
                try:
                    self.download_tool(name, ('local', 'figurine', None, None), variant)
                except (OSError, ValueError, HTTPException, WorkflowError):
                    break
        finally:
            self.repair_environment_lock.release()

    def install_tool_archive(self, source):
        if not self.repair_environment_lock.acquire(blocking=False):
            raise ValueError('工具配置正在运行，请等待完成后再导入。')
        try:
            source = Path(source).resolve(strict=True)
            if not source.is_file():
                raise ValueError('请选择官方工具包文件。')
            try:
                name, variant = identify_archive(source)
            except (OSError, ValueError) as error:
                component = 'comfy' if source.suffix.lower() == '.7z' else 'ollama'
                case_id = self.open_diagnosis(component)
                self.activity.record_diagnostic('tool_setup', case_id=case_id, component=component,
                                                source='import', phase='checking', status='failed', **error_fields(error))
                raise ApiError(str(error) if isinstance(error, ValueError) else '无法读取所选工具包。',
                               'tool_archive_unsupported', details={'diagnostic_id': case_id}) from None
            self.download_tool(name, ('local', 'figurine', None, None), variant, local_archive=source)
            return {'tool': name}
        finally:
            self.repair_environment_lock.release()

    def download_tool(self, name, target, comfy_package, *, local_archive=None):
        with self.lock:
            if not self.install_tools_lock.acquire(blocking=False):
                raise ValueError('已有工具正在安装，请等待安装完成。')
            tools = self.cloud.base.tools
        try:
            case_id = self.open_diagnosis(name)
            source = 'import' if local_archive is not None else 'download'

            def progress(phase, downloaded, total):
                previous = self.tool_install_progress or {}
                if previous.get('phase') != phase or previous.get('diagnostic_id') != case_id:
                    diagnostic('tool_setup', tool=name, phase=phase, downloaded=downloaded, total=total, source=source)
                self.tool_install_progress = {'tool': name, 'phase': phase, 'downloaded': downloaded, 'total': total,
                                              'diagnostic_id': case_id, 'source': source}

            with self.activity.scoped(case_id, name, tool=name, source=source):
                try:
                    progress('checking', 0, 0)
                    path = install_tool(tools, name, comfy_package, progress=progress, local_archive=local_archive)
                    progress('configuring', 0, 0)
                    ready_service = {}
                    if name == 'blender':
                        self.select_blender(path / 'blender.exe')
                    elif managed_service_files(self.cloud.base, name):
                        ready_service = self.start_services(*target[:3], local_model=target[3], only=name, wait=True, wait_limit=25)
                    pending = self.pending_tool_downloads()
                    if name in pending:
                        pending.pop(name)
                        self.save_tool_downloads(pending)
                    if ready_service.get(name) == 'failed':
                        raise ToolInstallError('工具已安装，服务启动失败。请查看本次诊断再重新检测。', 'service_start_failed')
                    if ready_service.get(name) == 'starting':
                        progress('starting', 0, 0)
                    else:
                        progress('completed', 0, 0)
                        self.activity.resolve_case(name, case_id)
                except (OSError, ValueError, HTTPException, WorkflowError) as error:
                    message = str(error) if isinstance(error, ValueError) else '工具配置未完成。重新配置可继续已下载的部分，或导入官方包。'
                    last = self.tool_install_progress
                    evidence = error_fields(error)
                    evidence['error_code'] = evidence['error_code'] or (
                        'transfer_interrupted' if last['phase'] == 'downloading' else 'tool_config_failed')
                    diagnostic('tool_setup', phase='failed', status='failed', previous_phase=last['phase'],
                               downloaded=last['downloaded'], total=last['total'], **evidence)
                    self.tool_install_progress = {**last, 'phase': 'failed', 'error': message,
                                                  'error_code': evidence['error_code']}
                    raise ApiError(message, evidence['error_code'], details={'diagnostic_id': case_id}) from None
        finally:
            self.install_tools_lock.release()

    def repair_environment(self, target, actions, candidates, comfy_package='nvidia_cu126'):
        if not isinstance(comfy_package, str) or comfy_package not in COMFY_PACKAGES:
            raise ValueError('请选择支持的 ComfyUI 工具包。')
        if not isinstance(actions, list) or not actions or len(actions) > 8 or any(not isinstance(item, str) for item in actions):
            raise ValueError('请选择检查结果中的修复项。')
        if not isinstance(candidates, dict) or any(key not in ('blender', 'freecad') or not isinstance(value, str)
                                                  for key, value in candidates.items()):
            raise ValueError('请选择检测到的工具路径。')
        if not self.repair_environment_lock.acquire(blocking=False):
            raise ValueError('环境修复正在运行，请等待复检完成。')
        try:
            result = self.environment(*target)
            downloads = {item['repair_action'][8:]: comfy_package for item in result['checks']
                         if item.get('repair_action') in ('install_blender', 'install_ollama', 'install_comfy')
                         and item['repair_action'] in actions}
            if downloads:
                self.save_tool_downloads({**self.pending_tool_downloads(), **downloads})
            failures = {}
            for action in dict.fromkeys(actions):
                if not any(item.get('repair_action') == action for item in result['checks']):
                    continue
                try:
                    if action == 'tools':
                        self.select_tools(self.cloud.base.tools)
                    elif action in ('install_blender', 'install_ollama', 'install_comfy'):
                        self.download_tool(action[8:], target, comfy_package)
                    elif action in ('freecad', 'blender'):
                        self.repair_tool(action, candidates.get(action))
                    elif action in ('ollama', 'comfy'):
                        case_id = self.open_diagnosis(action)
                        with self.activity.scoped(case_id, action):
                            self.start_services(*target[:3], local_model=target[3], only=action, wait=True, wait_limit=25)
                    elif action == 'ollama_model':
                        self.start_planner_download()
                    elif action == 'comfy_model':
                        settings = self.cloud.base
                        identifier = target[3] or settings.default_local_model
                        self.workbench.local_models.request(settings, identifier, 'repair', {})
                except (OSError, ValueError, HTTPException, WorkflowError) as error:
                    check_id = action.removeprefix('install_')
                    failures[check_id] = str(error) if isinstance(error, ValueError) else '修复未完成。请检查网络、磁盘空间或服务状态。'
                result = self.environment(*target)
            result['repair_errors'] = failures
            return result
        finally:
            self.repair_environment_lock.release()

    def make_worker(self, lane):
        local_controls = {'execute_local': run_local_process, 'finish_pause': self.finish_pause} if lane == 'local' else {}

        def run():
            if self.startup_gate:
                while not self.stop.is_set() and not self.startup.ready.wait(.25):
                    pass
            process_jobs(self.store, self.cloud.base, self.stop, self.cloud, lane=lane, prepare=self.prepare_job,
                         lock=self.lock, trace=self.trace_job, **local_controls)

        return Thread(target=run, daemon=True)

    @contextmanager
    def trace_job(self, job, lane):
        request = job['request']
        provider = cloud_provider(request, job['models'])
        component = 'cloud' if request['mode'] == 'cloud_api' else 'generation'
        model = job['models'].get(provider + '_model') if provider else job['models'].get('local_model')
        model = model if (model in CLOUD_MODELS if provider else model in LOCAL_CAPABILITIES) else None
        with self.activity.scoped(job['id'], component, job_id=job['id'], mode=request['mode'], kind=request['kind'],
                                  provider=provider, model=model, workflow=str(request.get('workflow_version') or '')):
            phase = job.get('details', {}).get('cloud_run', {}).get('phase')
            if lane == 'local' or phase not in ('remote_queue', 'remote_generate'):
                diagnostic('job_attempt', stage=job.get('stage'), status='started', continued=bool(job.get('stage')),
                           completed_count=len(job.get('details', {}).get('stage_results', {})))
                diagnostic('environment_snapshot', **environment_fields(self.cloud.base.tools, include_hardware=True))
            yield

    def prepare_job(self, job, lane):
        request = job['request']
        if cloud_figurine(request) and (lane == 'local' or file_size(self.store.directory(job['id']) / 'plan.json')):
            return
        cloud_model = next((model for model, provider in FILE_CLOUD_MODELS.items()
                            if provider + '_model' in job['models']), None) if job['models'].keys() & FILE_MODEL_FIELDS else None
        self.start_services(request['mode'], request['kind'], cloud_model,
                            local_model=job['models'].get('local_model'), wait=True,
                            should_stop=lambda: self.store.get(job['id'])['status'] == 'pausing')

    def stop_owned_comfy(self):
        with self.service_lock:
            previous = self.launches.get('comfy')
            if not previous:
                return False
            process = previous[0]
            if process.poll() is not None:
                return False
            if os.name == 'nt':
                taskkill = Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'
                subprocess.run([str(taskkill), '/PID', str(process.pid), '/T', '/F'],
                               check=False, timeout=4, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                process.kill()
            process.wait(timeout=3)
            self.launches.pop('comfy', None)
            return True

    def finish_pause(self, job):
        try:
            cancel_comfy(self.cloud.base, job, self.stop_owned_comfy)
        except (OSError, subprocess.SubprocessError, ValueError, WorkflowError, KeyError):
            self.store.finish_pause(job, '正在等待本地生成器停止；确认后可恢复任务。')
            self.stop.wait(2)
            return
        self.store.finish_pause(job)
        self.activity.record_diagnostic('job_result', case_id=job['id'], job_id=job['id'], component='generation',
                                        stage=job['stage'], status='paused')
        event(self.store.directory(job['id']), job['stage'], '已暂停任务。恢复时将继续未完成的阶段。')

    def workers_online(self):
        return self.worker.is_alive() and self.cloud_worker.is_alive()

    def prepare_update(self):
        with self.lock, self.workbench.local_models.lock, self.store.connection() as db:
            running = db.execute("SELECT 1 FROM jobs WHERE status IN ('running', 'pausing') AND can_execute(request) LIMIT 1").fetchone()
            if running or self.startup.busy() or self.repair_environment_lock.locked() or self.repair.lock.locked() or self.workbench.local_models.busy() or self.planner.busy() or (
                    self.migration.thread and self.migration.thread.is_alive()):
                raise ApiError('生成、修复、迁移、工具配置或模型下载正在运行。请等操作结束再开始更新。', 'update_workspace_busy', 409)
            backup_dir = self.store.root / '.update-backups'
            backup_dir.mkdir(exist_ok=True)
            temporary = backup_dir / 'jobs.sqlite3.tmp'
            try:
                with closing(sqlite3.connect(temporary)) as backup:
                    db.backup(backup)
                temporary.replace(backup_dir / 'jobs.sqlite3')
            finally:
                temporary.unlink(missing_ok=True)
            self.stop.set()
        return {'ready': True}

    def request(self, path, body=None):
        target = urlsplit(path)
        if not path.startswith('/api/') or target.scheme or target.netloc or len(path) > 1024:
            raise ValueError('工作台请求路径无效。')
        match = JOB_PATH.fullmatch(target.path)
        if body is not None and target.path == '/api/queue/restart':
            with self.lock:
                if not self.worker.is_alive():
                    self.store.recover('local')
                    self.worker = self.make_worker('local')
                    self.worker.start()
                if not self.cloud_worker.is_alive():
                    self.store.recover('cloud')
                    self.cloud_worker = self.make_worker('cloud')
                    self.cloud_worker.start()
            return {'value': {'worker_online': self.workers_online()}, 'assets': {}}
        if body is not None and (target.path == '/api/jobs' or match and match[2] in ('retry', 'clone')) \
                and not self.workers_online():
            raise ApiError('生产队列已停止。请重新打开 FableSpool 后再提交任务。', 'queue_unavailable', 503)
        if body is not None:
            limit = 8192 if target.path.startswith(CLOUD_SETTINGS_PATH) else 29 * 1024 * 1024
            if len(json.dumps(body, ensure_ascii=False).encode('utf-8')) > limit:
                raise ValueError('请求数据超过容量上限。')
        if match and match[2] == 'pause' and isinstance(body, dict):
            job = self.store.request_pause(match[1])
            value = self.workbench.view(job, related=True)
            assets = {}
            self.add_published_media(assets, value)
            return {'value': value, 'assets': assets}
        if target.path == '/api/runtime/preferences' and body is not None:
            if not isinstance(body, dict) or type(body.get('keep_awake')) is not bool:
                raise ValueError('无效的系统休眠设置。')
            enabled = body['keep_awake']
            if enabled != self.keep_awake:
                write_json(self.runtime_file, {'keep_awake': enabled})
                self.keep_awake = enabled
            return {'value': {'keep_awake': self.keep_awake}, 'assets': {}}
        if target.path == '/api/repair' and body is None:
            return {'value': self.repair.projects(), 'assets': {}}
        if target.path == '/api/repair/from-job' and body is not None:
            return {'value': self.repair.from_job(body['id']), 'assets': {}}
        repair_project = REPAIR_PROJECT.fullmatch(target.path)
        if repair_project:
            identifier, action = repair_project.groups()
            if not action and body is None:
                return self.repair.view(identifier)
            if action == 'progress' and body is None:
                return {'value': self.repair.progress(identifier), 'assets': {}}
            if action and action != 'progress' and body is not None:
                if action in ('analyze', 'apply'):
                    with self.activity.scoped(identifier, 'repair'):
                        diagnostic('repair_run', stage=action, status='started')
                        diagnostic('environment_snapshot', **environment_fields(self.cloud.base.tools, include_hardware=True))
                        try:
                            value = self.repair.run(identifier, body, action == 'apply', self.cloud.base.blender)
                        except (OSError, ValueError, WorkflowError) as error:
                            evidence = error_fields(error)
                            evidence['error_code'] = evidence['error_code'] or (
                                'tool_missing' if not self.cloud.base.blender else 'repair_failed')
                            diagnostic('repair_run', stage=action, status='failed', **evidence)
                            raise ApiError(str(error) if isinstance(error, ValueError) else '打印修复未完成。',
                                           evidence['error_code'], details={'diagnostic_id': identifier}) from None
                        diagnostic('repair_run', stage=action, status='completed')
                else:
                    value = self.repair.change(identifier, action, body)
                return {'value': value, 'assets': {}}
        if target.path == '/api/startup':
            value = self.startup.status() if body is None else self.startup.begin(body)
            return {'value': value, 'assets': {}}
        if target.path == '/api/diagnostics/tool-install' and body is None:
            return {'value': self.install_status(), 'assets': {}}
        if target.path == '/api/local-models/planning':
            if isinstance(body, dict) and body == {'action': 'download'}:
                self.start_planner_download()
            elif body is not None:
                raise ValueError('请选择下载本地规划模型。')
            return {'value': self.planner.status(self.cloud.base), 'assets': {}}
        if target.path == '/api/diagnostics/tool-archive' and isinstance(body, dict):
            name, variant = body.get('tool'), body.get('comfy_package', 'nvidia_cu126')
            if name not in ('ollama', 'comfy') or not isinstance(variant, str) or variant not in COMFY_PACKAGES:
                raise ValueError('请选择受支持的工具和显卡版本。')
            url, _, _ = tool_release(name, variant)
            if not webbrowser.open(url):
                raise ValueError('无法打开官方下载页。')
            return {'value': None, 'assets': {}}
        if target.path in ('/api/diagnostics', '/api/diagnostics/repair'):
            query = parse_qs(target.query, max_num_fields=8)
            scenario = tuple(query.get(key, [default])[0] for key, default in (
                ('mode', 'local'), ('kind', 'figurine'), ('cloud_model', None), ('local_model', None)))
            if target.path == '/api/diagnostics' and body is None:
                return {'value': self.environment(*scenario), 'assets': {}}
            if target.path == '/api/diagnostics/repair' and isinstance(body, dict):
                value = self.repair_environment(scenario, body.get('actions'), body.get('candidates', {}),
                                                body.get('comfy_package', 'nvidia_cu126'))
                return {'value': value, 'assets': {}}
            raise ValueError('无效的环境检查请求。')
        model_action = LOCAL_MODEL_ACTION.fullmatch(target.path)
        if body is not None and model_action and model_action[2] in ('probe', 'smoke') and model_action[1] in LOCAL_CAPABILITIES:
            if needs_comfy(model_action[1]):
                self.start_services('local', 'figurine', local_model=model_action[1])
        legacy_jobs = target.path == '/api/jobs' and body is None and not target.query
        if legacy_jobs:
            value = [self.workbench.view(job) for job in self.store.list(limit=None)]
        else:
            if match and match[2] == 'retry' and body is not None:
                self.activity.record_diagnostic('job_attempt', case_id=match[1], job_id=match[1], component='generation',
                                                phase='retry', status='requested')
            value, _ = self.workbench.request(path, body, preflight=self.check_job_dependencies)
        if isinstance(value, dict) and target.path == '/api/jobs' and body is None and 'items' in value:
            value['worker_online'] = self.workers_online()
        assets = {}
        if legacy_jobs:
            for job in value:
                self.add_published_media(assets, job)
        elif match and (match[2] is None or match[2] in ('retry', 'clone', 'print', 'mark')):
            self.add_published_media(assets, value)
            if value.get('paired'):
                self.add_published_media(assets, value['paired'])
        elif target.path.endswith('/live'):
            if match:
                actions = []
                for frame in value['previews']:
                    if frame['revision']:
                        actions.append('preview/' + frame['stage'])
                    if frame['model_revision']:
                        actions.append('preview-model/' + frame['stage'])
                self.add_media(assets, self.store.get(match[1]), actions)
        return {'value': value, 'assets': assets}

    def add_published_media(self, assets, job):
        self.add_media(assets, job, ['artifacts/' + name for name in job['artifacts']
                                    if name in MEDIA_FILES or Path(name).suffix.lower() in {'.glb', '.stl', '.obj', '.3mf'}])

    def add_media(self, assets, job, actions):
        directory = self.store.directory(job['id'])
        root = self.store.runs.resolve()
        for action in actions:
            if action.startswith('artifacts/'):
                file = directory / action[10:]
            else:
                file = job_asset(directory, job, action)
            if file and file.is_file():
                resolved = file.resolve()
                if root in resolved.parents and directory.resolve() in resolved.parents:
                    assets['/api/jobs/{}/{}'.format(job['id'], action)] = str(resolved)

    def save_asset(self, path, destination):
        repair_file = REPAIR_FILES.fullmatch(path)
        if repair_file:
            return self.repair.save(*repair_file.groups(), destination)
        match = JOB_PATH.fullmatch(path)
        if not match or not match[2]:
            raise ValueError('请选择任务中的资产。')
        identifier, action = match.groups()
        job = self.store.get(identifier)
        if not compatible(job['request']):
            raise ValueError(INCOMPATIBLE)
        directory = self.store.directory(identifier)
        files = available_artifacts(directory, job)
        bundle = action == 'bundle'
        if bundle and not can_bundle(job, files):
            raise ValueError('资产完整输出后可打包下载。')
        if not bundle:
            if not action.startswith('artifacts/') or action[10:] not in files:
                raise ValueError('文件尚未生成。')
            files = [action[10:]]
        sources = [(name, (directory / name).resolve(strict=True)) for name in files]
        if any(self.store.runs.resolve() not in source.parents or directory.resolve() not in source.parents
               for _, source in sources):
            raise ValueError('无法读取此任务的资产。')
        checks = delivery_checks(directory, job) if (directory / MANIFEST).is_file() else {}
        return save_files(destination, sources, bundle=bundle, protected=self.exports.protected, checks=checks)
