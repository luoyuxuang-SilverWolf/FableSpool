"""Local engine protocol for the Windows desktop asset pilot."""

import argparse
import json
import re
import shutil
import sqlite3
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic
from contextlib import ExitStack, closing
from functools import partial
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory

from .activity_log import request_label
from .api_errors import ApiError
from .artifacts import (EXPORT_ROLES, FINAL_STATES, GLB_NAME, MANIFEST, QUAD_FBX, available_artifacts, complete_glb, file_digest,
                        required_outputs)
from .jobs import SUPPORTED_JOB, SUPPORTED_MODES, JobStore, register_job_filter
from .exports import save_files
from .recipes import INCOMPATIBLE, compatible


PROTOCOL_VERSION = 1
PILOT_RECORD = 'desktop-job.json'
ARTIFACT_NAMES = {'task.json', 'plan.json', GLB_NAME, QUAD_FBX, MANIFEST, *EXPORT_ROLES}
IMPORT_MODELS = ('asset.glb', 'preview.glb', GLB_NAME)


def job_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value):
        raise ValueError('任务编号无效。')
    return value


def within(root, path):
    resolved = path.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError('文件路径超出选定的工作区。')
    return resolved


def describe(job):
    task = job['request']
    return {'id': job['id'], 'title': task['title'], 'mode': task['mode'], 'created_at': job['created_at'],
            'geometry': job['models'].get('geometry'), 'height_mm': task.get('height_mm') or
            task.get('height_mm_including_base'), 'workflow_version': task.get('workflow_version'),
            **({} if compatible(task) else {'compatibility_error': INCOMPATIBLE})}


class DesktopWorkspace:
    def __init__(self, root):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root.resolve()
        self.selection = (None, [])

    def status(self):
        imports = []
        for path in self.root.iterdir():
            if not re.fullmatch(r'[a-f0-9]{32}', path.name):
                continue
            try:
                imports.append(self.imported(path.name))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        imports.sort(key=lambda job: job['created_at'], reverse=True)
        source, jobs = self.selection
        return {'protocol': PROTOCOL_VERSION, 'imports': imports,
                'source': str(source) if source else None, 'source_jobs': jobs}

    def select_source(self, directory):
        root = Path(directory).resolve()
        with self.connect(root) as db:
            records = db.execute('SELECT * FROM jobs WHERE status IN (?, ?, ?, ?) AND ' + SUPPORTED_JOB + ' '
                                 'ORDER BY created_at DESC, rowid DESC LIMIT 100', FINAL_STATES).fetchall()
        jobs = []
        for row in records:
            job = JobStore.record(row)
            try:
                source, files = self.artifacts(root, job)
            except (ValueError, OSError):
                continue
            if any(name in files and complete_glb(source / name) for name in IMPORT_MODELS):
                jobs.append(describe(job))
        self.selection = (root, jobs)
        return {'source': str(root), 'jobs': jobs}

    @staticmethod
    def connect(root):
        database = within(root, root / 'jobs.sqlite3')
        if not database.is_file():
            raise ValueError('请选择包含 jobs.sqlite3 的旧 data 目录。')
        db = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        register_job_filter(db)
        return closing(db)

    @staticmethod
    def artifacts(root, job):
        source = within(root, root / 'runs' / job_id(job['id']))
        for name in ARTIFACT_NAMES:
            within(source, source / name)
        files = available_artifacts(source, job)
        if job['status'] not in FINAL_STATES or not set(required_outputs(job['request'])).issubset(files):
            raise ValueError('此任务的发布资产不完整。')
        return source, files

    def import_job(self, identifier):
        identifier = job_id(identifier)
        source_root, _ = self.selection
        if source_root is None:
            raise ValueError('请先选择旧工作台的数据目录。')
        destination = within(self.root, self.root / identifier)
        if destination.exists():
            return self.imported(identifier)
        with self.connect(source_root) as db:
            job = JobStore.record(db.execute('SELECT * FROM jobs WHERE id=? AND ' + SUPPORTED_JOB, (identifier,)).fetchone())
        if not compatible(job['request']):
            raise ValueError(INCOMPATIBLE)
        source, names = self.artifacts(source_root, job)
        if shutil.disk_usage(self.root).free < sum((source / name).stat().st_size for name in names):
            raise ValueError('工作区剩余空间不足，无法复制此任务。')
        with TemporaryDirectory(prefix='.import-', dir=str(self.root)) as scratch:
            staged = Path(scratch)
            for name in names:
                shutil.copyfile(source / name, staged / name)
            staged_names = available_artifacts(staged, job)
            if set(staged_names) != set(names):
                raise ValueError('复制期间资产发生变化，请稍后重试。')
            if MANIFEST in names:
                manifest = json.loads((staged / MANIFEST).read_text(encoding='utf-8'))
                for entry in manifest['outputs']:
                    name = entry['name']
                    if name in staged_names and file_digest(staged / name) != entry['sha256']:
                        raise ValueError('发布资产校验失败：{}。'.format(name))
            model = next((name for name in IMPORT_MODELS if name in names and complete_glb(staged / name)), None)
            if model is None:
                raise ValueError('此任务没有完整的 GLB 模型。')
            record = {**describe(job), 'files': names, 'model': model}
            (staged / PILOT_RECORD).write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
            staged.rename(destination)
        return self.imported(identifier)

    def imported(self, identifier):
        folder = within(self.root, self.root / job_id(identifier))
        record = json.loads(within(folder, folder / PILOT_RECORD).read_text(encoding='utf-8'))
        if record.get('mode') not in SUPPORTED_MODES:
            raise KeyError('任务不存在。')
        if not compatible(record):
            return {**record, 'compatibility_error': INCOMPATIBLE}
        names = record['files']
        if record['id'] != identifier or any(name not in ARTIFACT_NAMES for name in names):
            raise ValueError('工作区中的导入记录无效。')
        if record['model'] not in IMPORT_MODELS or record['model'] not in names:
            raise ValueError('工作区中的模型引用无效。')
        preview = within(folder, folder / record['model'])
        if not complete_glb(preview):
            raise ValueError('工作区中的预览模型不完整。')
        poster = within(folder, folder / 'front.png') if 'front.png' in names else None
        return {**record, 'model_path': str(preview), 'poster_path': str(poster) if poster else None}

    def save_bundle(self, identifier, destination):
        record = self.imported(identifier)
        if record.get('compatibility_error'):
            raise ValueError(INCOMPATIBLE)
        folder = within(self.root, self.root / identifier)
        files = [(name, within(folder, folder / name)) for name in record['files']]
        return save_files(destination, files, bundle=True, protected=(self.root, self.root.parent / 'production'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--production-workspace', type=Path)
    parser.add_argument('--local-job', help=argparse.SUPPRESS)
    parser.add_argument('--job-tools', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--job-blender', help=argparse.SUPPRESS)
    parser.add_argument('--job-freecad', help=argparse.SUPPRESS)
    parser.add_argument('--job-diagnostics', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.local_job:
        from .local_task import run_local_child
        run_local_child(args)
        return
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    workspace = DesktopWorkspace(args.workspace)
    handlers = {'status': workspace.status, 'select_source': workspace.select_source,
                'import_job': workspace.import_job, 'save_bundle': workspace.save_bundle}
    activity = None
    with ExitStack() as session:
        if args.production_workspace:
            from .desktop_production import DesktopProduction, open_provider, worker_lock
            production = DesktopProduction(args.production_workspace)
            try:
                session.enter_context(worker_lock(production.store.root))
            except SystemExit as error:
                def unavailable(message=str(error), **_):
                    raise ValueError(message)

                handlers.update(dict.fromkeys(
                    ('workbench', 'select_tools', 'select_blender', 'select_freecad', 'select_ollama_models',
                     'install_tool_archive', 'save_asset', 'export_location', 'configure_export_location',
                     'repair_import', 'prepare_update'), unavailable))
            else:
                session.enter_context(production)
                handlers.update(workbench=production.request, select_tools=production.select_tools,
                                select_blender=production.select_blender,
                                select_freecad=production.select_freecad,
                                select_ollama_models=production.select_ollama_models,
                                install_tool_archive=production.install_tool_archive,
                                save_asset=production.save_asset, open_provider=open_provider,
                                repair_import=production.repair.add,
                                export_location=production.exports.current,
                                configure_export_location=production.exports.configure,
                                prepare_update=production.prepare_update)
                activity = production.activity
                handlers.update(activity_events=activity.ui, activity_preview=activity.preview, export_activity=activity.export)
                migration = production.migration
                handlers.update(migration_status=migration.status,
                                migration_scan=partial(migration.perform, migration.inspect),
                                migration_start=partial(migration.perform, migration.begin),
                                migration_resume=partial(migration.perform, migration.resume),
                                migration_rollback=partial(migration.perform, migration.rollback),
                                migration_discard=partial(migration.perform, migration.discard))
        serve(handlers, activity)


class BackgroundOperations:
    def __init__(self, handlers, executor, activity=None):
        self.handlers = handlers
        self.executor = executor
        self.activity = activity
        self.lock = Lock()
        self.pending = {}

    def start(self, operation, arguments):
        path = arguments.get('path', '')
        route = path.partition('?')[0]
        if operation not in ('save_asset', 'save_bundle', 'repair_import', 'install_tool_archive', 'export_activity', 'migration_scan', 'migration_start',
                             'migration_resume', 'migration_rollback', 'migration_discard', 'select_source') and not (
                operation == 'workbench' and (route in ('/api/diagnostics', '/api/diagnostics/repair', '/api/cloud-settings/test')
                    or route == '/api/repair/from-job'
                    or arguments.get('body') is not None and (route == '/api/jobs' or
                        route.startswith('/api/jobs/') and route.endswith(('/retry', '/clone')))
                    or route.startswith('/api/repair/') and route.endswith(('/analyze', '/apply', '/adopt', '/rollback'))
                    or route.startswith('/api/local-models/') and route.endswith(('/probe', '/smoke')))):
            raise ValueError('此指令不支持后台执行。')
        with self.lock:
            if sum(not future.done() for future in self.pending.values()) >= 6:
                raise ApiError('后台操作繁忙，请稍后重试。', 'operations_busy', 503, retriable=True)
            if len(self.pending) >= 64:
                oldest = next(key for key, future in self.pending.items() if future.done())
                del self.pending[oldest]
            identifier = uuid.uuid4().hex
            self.pending[identifier] = self.executor.submit(self.run, identifier, operation, arguments)
        return {'operation_id': identifier}

    def run(self, identifier, operation, arguments):
        if self.activity is None:
            return self.handlers[operation](**arguments)
        action = request_label(operation, arguments)
        started = monotonic()
        self.activity.record('operation_started', operation=action, id=identifier)
        status = 'ok'
        error_code = None
        try:
            result = self.handlers[operation](**arguments)
            if isinstance(result, dict) and isinstance(result.get('value'), dict) and result['value'].get('repair_errors'):
                status = 'partial'
            return result
        except Exception as error:
            status = 'error'
            error_code = error.code if isinstance(error, ApiError) else type(error).__name__
            raise
        finally:
            self.activity.record('operation_finished', operation=action, id=identifier, status=status,
                                 error_code=error_code, elapsed_ms=round((monotonic() - started) * 1000))

    def status(self, identifier):
        with self.lock:
            future = self.pending.get(identifier)
        if future is None:
            raise ApiError('无法确认后台操作的结果。请检查任务记录或目标文件。', 'operation_unknown', 404)
        return {'state': 'completed', 'value': future.result()} if future.done() else {'state': 'running'}

    def prepare_update(self):
        with self.lock:
            if any(not future.done() for future in self.pending.values()):
                raise ApiError('有后台操作正在运行，请等操作结束后重试更新。', 'update_workspace_busy', 409)
            return self.handlers['prepare_update']()


def serve(handlers, activity=None):
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='desktop-operation') as executor:
        operations = BackgroundOperations(handlers, executor, activity)
        handlers.update(operation_start=operations.start, operation_status=operations.status)
        for line in sys.stdin:
            started = monotonic()
            request_id = None
            operation = ''
            arguments = {}
            try:
                message = json.loads(line)
                operation = message['op']
                request_id = message.get('request_id')
                arguments = message.get('args', {})
                if not isinstance(operation, str) or not isinstance(arguments, dict):
                    raise ValueError('读取任务或处理指令失败。')
                result = operations.prepare_update() if operation == 'prepare_update' else handlers[operation](**arguments)
                reply = {'result': result}
            except ApiError as error:
                reply = {'error': str(error), 'error_info': error.public()}
            except KeyError:
                error = ApiError('任务或请求不存在。', 'not_found', 404)
                reply = {'error': str(error), 'error_info': error.public()}
            except (TypeError, AttributeError, ValueError) as error:
                message = str(error) if isinstance(error, ValueError) else '读取任务或处理指令失败。'
                reply = {'error': message, 'error_info': ApiError(message).public()}
            except (OSError, sqlite3.Error, HTTPException):
                error = ApiError('无法读取或保存文件。请检查数据目录、输出路径和可用空间。', 'engine_io')
                reply = {'error': str(error), 'error_info': error.public()}
            if request_id is not None:
                reply['request_id'] = request_id
            payload = json.dumps(reply, ensure_ascii=False)
            print(payload, flush=True)
            elapsed = monotonic() - started
            if activity and isinstance(operation, str) and operation in handlers and operation not in (
                    'status', 'operation_status', 'operation_start', 'activity_events', 'activity_preview'):
                action = request_label(operation, arguments) if isinstance(arguments, dict) else operation
                workbench_read = operation == 'workbench' and isinstance(arguments, dict) and arguments.get('body') is None
                polling = workbench_read and (action in (
                    '/api/config', '/api/diagnostics/tool-install', '/api/jobs', '/api/jobs/:parameter',
                    '/api/local-models', '/api/local-models/planning', '/api/repair', '/api/startup') or action.endswith(('/live', '/progress')))
                if 'error' in reply or not polling:
                    activity.record('operation_finished', operation=action, status='error' if 'error' in reply else 'ok',
                                    error_code=reply.get('error_info', {}).get('code'), elapsed_ms=round(elapsed * 1000))
            if elapsed >= .25:
                name = operation if isinstance(operation, str) and operation in handlers else 'unknown'
                print('ipc {} {} {:.0f}ms {} bytes {}'.format(request_id, name, elapsed * 1000,
                      len(payload.encode('utf-8')), 'error' if 'error' in reply else 'ok'), file=sys.stderr)


if __name__ == '__main__':
    main()
