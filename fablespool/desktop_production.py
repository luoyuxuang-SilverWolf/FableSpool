"""Run the production queue and deliver validated assets over desktop IPC."""

import json
import socket
import webbrowser
from contextlib import ExitStack
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from .api_errors import ApiError
from .artifacts import MANIFEST, available_artifacts, delivery_checks, write_json
from .cloud_settings import CloudSettings
from .exports import ExportLocation, save_files
from .jobs import FILE_CLOUD_MODELS, FILE_MODEL_FIELDS, JobStore
from .model_catalog import LOCAL_CAPABILITIES, needs_comfy
from .local_services import DESKTOP_COMFY_PORT, local_services, managed_service_files
from .migration import Migration
from .repair import REPAIR_FILES, REPAIR_PROJECT, RepairWorkspace
from .server import worker_lock
from .recipes import INCOMPATIBLE, compatible
from .workbench import CLOUD_SETTINGS_PATH, JOB_PATH, LOCAL_MODEL_ACTION, Workbench, can_bundle, job_asset
from .workflow import Settings, run_job


PROVIDER_CONSOLES = {
    'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
    'https://console.cloud.tencent.com/tokenhub/apikey?regionId=1',
    'https://developers.tripo3d.com/en/keys',
    'https://www.meshy.ai/developers/keys',
    'https://console.cloud.tencent.com/cam/capi',
}
MEDIA_FILES = {'front.png', 'left.png', 'back.png', 'raw.glb', 'asset.glb', 'preview.glb'}


def open_provider(url):
    if url not in PROVIDER_CONSOLES or not webbrowser.open(url):
        raise ValueError('无法在默认浏览器打开配置页面。')


class DesktopProduction:
    def __init__(self, workspace):
        self.workspace = workspace.resolve()
        self.store = JobStore(self.workspace / 'production')
        self.exports = ExportLocation(self.workspace)
        self.repair = RepairWorkspace(self.workspace, self.store, self.exports)
        self.tools_file = self.store.root / 'local-tools.json'
        self.tools_warning = ''
        self.cloud = CloudSettings(self.store.root, Settings(tools=self.load_tools(), default_comfy_port=DESKTOP_COMFY_PORT))
        self.workbench = Workbench(self.store, self.cloud.base, self.cloud)
        self.services = ExitStack()
        self.launches = {}
        self.lock = Lock()
        self.migration = Migration(self.store, self.cloud, self.lock)
        self.stop = Event()
        self.worker = Thread(target=self.process, daemon=True)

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

    def __enter__(self):
        self.store.recover()
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.workbench.local_models.close()
        self.stop.set()
        self.worker.join(timeout=1)
        with self.lock:
            self.services.close()

    def select_tools(self, directory):
        tools = Path(directory).resolve(strict=True)
        known = ('ollama/ollama.exe', 'ComfyUI_windows_portable/ComfyUI/main.py',
                 'blender-4.5.16-windows-x64/blender.exe', 'TripoSR/run.py')
        if not any((tools / path).is_file() for path in known):
            raise ValueError('请选择包含 Blender、Ollama、ComfyUI 或 TripoSR 的 tools 文件夹。')
        with self.lock, self.workbench.local_models.lock:
            if self.workbench.local_models.busy():
                raise ValueError('请暂停本地模型下载，再更换工具目录。')
            with self.store.connection() as db:
                if db.execute("""SELECT 1 FROM jobs WHERE status IN ('queued', 'running')
                    AND id NOT IN (SELECT job_id FROM migrated_jobs WHERE held=1)
                    AND current_workflow(request) LIMIT 1""").fetchone():
                    raise ValueError('请等待当前生产队列结束，再更换工具目录。')
            try:
                location = tools.relative_to(self.workspace)
            except ValueError:
                location = Path('..') / tools.relative_to(self.workspace.parent) if self.workspace.parent in tools.parents else tools
            settings = Settings(tools=tools, default_comfy_port=DESKTOP_COMFY_PORT)
            write_json(self.tools_file, {'tools': str(location)})
            self.tools_warning = ''
            if tools != self.cloud.base.tools:
                self.services.close()
                self.launches.clear()
                with self.cloud.lock:
                    self.cloud.base = settings
            return {'path': str(tools)}

    def start_services(self, mode, kind, cloud_model=None, *, local_model=None, wait=False, wait_limit=90):
        needed = []
        if mode == 'local' or cloud_model in FILE_CLOUD_MODELS:
            needed.append('ollama')
        if mode == 'local' and kind == 'figurine' and needs_comfy(local_model):
            needed.append('comfy')
        with self.lock:
            for name in needed:
                previous = self.launches.get(name)
                if previous and previous[0].poll() is None:
                    continue
                processes = self.services.enter_context(local_services(
                    self.cloud.base, self.store.root, planning=name == 'ollama', geometry=name == 'comfy'))
                if processes:
                    self.launches[name] = (processes[0], monotonic())
            launches = [(urlsplit(getattr(self.cloud.base, name)).port, *self.launches[name])
                        for name in needed if name in self.launches]
        if wait:
            for port, process, started in launches:
                while not self.stop.is_set() and process.poll() is None and monotonic() - started < wait_limit:
                    try:
                        with socket.create_connection(('127.0.0.1', port), timeout=.35):
                            break
                    except OSError:
                        self.stop.wait(.4)

    def describe_diagnostics(self, result):
        settings = self.cloud.base
        result['environment'] = {
            'workspace': str(self.workspace), 'tools': str(settings.tools),
            'ollama': settings.ollama, 'comfy': settings.comfy, 'warning': self.tools_warning,
        }
        for check in result['checks']:
            name = check['id']
            if name not in ('ollama', 'comfy') or check['status'] != 'unreachable':
                continue
            required = managed_service_files(settings, name)
            missing = next((path for path in required if not path.is_file()), None)
            if missing:
                check.update(status='missing_config', message='工具目录中缺少 {}。请核对工具目录。'.format(
                    missing.relative_to(settings.tools)))
            elif name in self.launches:
                process, started = self.launches[name]
                if process.poll() is None and monotonic() - started < 90:
                    check.update(status='starting', message='服务仍在启动，等端口就绪后重新检查。')
                else:
                    log = 'ollama.log' if name == 'ollama' else 'comfyui.log'
                    check.update(status='start_failed', message='服务未能及时就绪，请查看工作区 production/{}。'.format(log))
        return result

    def process(self):
        while not self.stop.is_set():
            with self.lock:
                job = self.store.claim()
            if job is None:
                self.stop.wait(.35)
                continue
            request = job['request']
            cloud_model = next((model for model, provider in FILE_CLOUD_MODELS.items()
                                if provider + '_model' in job['models']), None) if job['models'].keys() & FILE_MODEL_FIELDS else None
            self.start_services(request['mode'], request['kind'], cloud_model,
                                local_model=job['models'].get('local_model'), wait=True)
            if not self.stop.is_set():
                run_job(self.cloud.effective(), self.store, job)

    def request(self, path, body=None):
        target = urlsplit(path)
        if not path.startswith('/api/') or target.scheme or target.netloc or len(path) > 1024:
            raise ValueError('工作台请求路径无效。')
        match = JOB_PATH.fullmatch(target.path)
        if body is not None and target.path == '/api/queue/restart':
            with self.lock:
                if not self.worker.is_alive():
                    self.store.recover()
                    self.worker = Thread(target=self.process, daemon=True)
                    self.worker.start()
            return {'value': {'worker_online': self.worker.is_alive()}, 'assets': {}}
        if body is not None and (target.path == '/api/jobs' or match and match[2] in ('retry', 'clone')) \
                and not self.worker.is_alive():
            raise ApiError('生产队列已停止。请重新打开 FableSpool 后再提交任务。', 'queue_unavailable', 503)
        if body is not None:
            limit = 8192 if target.path.startswith(CLOUD_SETTINGS_PATH) else 29 * 1024 * 1024
            if len(json.dumps(body, ensure_ascii=False).encode('utf-8')) > limit:
                raise ValueError('请求数据超过容量上限。')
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
                    value = self.repair.run(identifier, body, action == 'apply', self.cloud.base.blender)
                else:
                    value = self.repair.change(identifier, action, body)
                return {'value': value, 'assets': {}}
        diagnostics = target.path == '/api/diagnostics' and body is None
        if diagnostics:
            query = parse_qs(target.query, max_num_fields=8)
            self.start_services(query.get('mode', ['local'])[0], query.get('kind', ['figurine'])[0],
                                query.get('cloud_model', [None])[0], local_model=query.get('local_model', [None])[0],
                                wait=True, wait_limit=25)
        model_action = LOCAL_MODEL_ACTION.fullmatch(target.path)
        if body is not None and model_action and model_action[2] in ('probe', 'smoke') and model_action[1] in LOCAL_CAPABILITIES:
            if needs_comfy(model_action[1]):
                self.start_services('local', 'figurine', local_model=model_action[1])
        legacy_jobs = target.path == '/api/jobs' and body is None and not target.query
        if legacy_jobs:
            value = [self.workbench.view(job) for job in self.store.list(limit=None)]
        else:
            value, _ = self.workbench.request(path, body)
        if diagnostics:
            value = self.describe_diagnostics(value)
        if isinstance(value, dict) and target.path == '/api/jobs' and body is None and 'items' in value:
            value['worker_online'] = self.worker.is_alive()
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
        self.add_media(assets, job, ['artifacts/' + name for name in job['artifacts'] if name in MEDIA_FILES])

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
