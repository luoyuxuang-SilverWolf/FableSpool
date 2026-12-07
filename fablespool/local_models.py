"""Manage the local weight files downloaded by the Windows workbench."""

import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from contextlib import ExitStack, contextmanager
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .artifacts import file_digest, file_size, write_json
from .jobs import LOCAL_TRIPOSR, LOCAL_TURBO
from .model_catalog import LOCAL_CAPABILITIES, LOCAL_TRIPOSG, needs_comfy
from .model_files import MAIN_SOURCES, MODEL_FILES, SOURCES
from .model_readiness import environment_check, gpu_info, smoke_geometry
from .support_diagnostics import environment_fields, error_fields
from .workflow import TRIPOSG_FILES, TRIPOSR_FILES, GpuSample, WorkflowError


BLOCK_SIZE = 16 * 1024 * 1024
BUFFER_SIZE = 256 * 1024
DOWNLOAD_HOSTS = ('huggingface.co', 'hf.co', 'xethub.hf.co', 'hf-mirror.com', 'modelscope.cn',
                  'aliyuncs.com', 'alicdn.com', 'github.com', 'githubusercontent.com')


class DownloadPaused(Exception):
    pass


class DownloadFailed(OSError):
    pass


class PublicDownloadRedirect(HTTPRedirectHandler):
    http_error_308 = HTTPRedirectHandler.http_error_301

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        host = url.hostname or ''
        if (url.scheme != 'https' or url.username or url.password or url.port not in (None, 443)
                or not any(host == domain or host.endswith('.' + domain) for domain in DOWNLOAD_HOSTS)):
            raise DownloadFailed('下载源返回了无法识别的下载地址。')
        return super().redirect_request(req, fp, 307 if code == 308 else code, msg, headers, newurl)


@contextmanager
def weight_lock(path):
    lock_path = path.with_name('.' + path.name + '.fablespool.lock')
    if lock_path.is_symlink():
        raise ValueError('权重目录包含符号链接，请检查工具目录。')
    with lock_path.open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise DownloadFailed('其他客户端正在处理该文件。') from None
        yield


def model_directory(settings, identifier):
    if identifier == LOCAL_TRIPOSR:
        return settings.triposr.resolve() / 'weights'
    if identifier == LOCAL_TRIPOSG:
        return settings.triposg.resolve() / 'weights'
    return settings.tools.resolve() / 'ComfyUI_windows_portable' / 'ComfyUI' / 'models' / 'checkpoints'


def partial_path(path, asset):
    return path.with_name('.{}.{}.part'.format(path.name, asset.sha256[:12]))


def checked_path(path, parent):
    if path.is_symlink() or parent not in path.resolve().parents:
        raise ValueError('权重文件指向工具目录之外，请在确认路径后重试。')
    if path.exists() and not path.is_file():
        raise ValueError('权重目标位置已有其他文件类型。')


class Transfer:
    def __init__(self):
        self.stop = Event()
        self.state = 'downloading'
        self.source = None
        self.error = ''
        self.started = monotonic()
        self.received = 0
        self.resumed = 0
        self.retries = 0
        self.error_code = None
        self.diagnostic_id = None

    def check_pause(self):
        if self.stop.is_set():
            raise DownloadPaused


class LocalModels:
    def __init__(self, store):
        self.store = store
        self.activity = None
        self.lock = RLock()
        self.transfers = {}
        self.validation_path = store.root / 'local-model-validation.json'
        self.validation_active = {}
        self.gpu = []
        self.gpu_checked = -60
        try:
            records = json.loads(self.validation_path.read_text(encoding='utf-8'))
            self.validation = records if isinstance(records, dict) else {}
        except (OSError, ValueError):
            self.validation = {}

    def busy(self):
        return bool(self.validation_active) or any(transfer.state in ('downloading', 'verifying', 'pausing')
                   for transfer in self.transfers.values())

    def check_queue(self, settings, identifier):
        if 'smoke' in self.validation_active.values():
            raise ValueError('本机模型正在试跑，请等待结束后提交本地任务。')
        if identifier not in MODEL_FILES:
            return
        directory, assets = self.targets(settings, identifier)
        transfer = self.transfers.get((identifier, directory))
        if (transfer and transfer.state in ('downloading', 'verifying', 'pausing')) or any(
                not (directory / asset.name).is_file() and partial_path(directory / asset.name, asset).is_file()
                for asset in assets):
            raise ValueError('这个本地模型尚未完成下载，请在设置中完成下载和校验。')

    def close(self):
        with self.lock:
            for transfer in self.transfers.values():
                transfer.stop.set()

    def targets(self, settings, identifier):
        if identifier not in MODEL_FILES:
            raise ValueError('请选择可管理的本地模型。')
        return model_directory(settings, identifier), MODEL_FILES[identifier]

    def in_use(self):
        with self.store.connection() as db:
            rows = db.execute("SELECT request, models FROM jobs WHERE status IN ('queued', 'running') AND "
                              "can_execute(request) AND id NOT IN (SELECT job_id FROM migrated_jobs WHERE held=1)")
            selected = set()
            for row in rows:
                task, models = json.loads(row['request']), json.loads(row['models'])
                if task['mode'] == 'local' and task['kind'] == 'figurine':
                    identifier = models.get('local_model') or task.get('local_model')
                    selected.add(identifier or LOCAL_TURBO)
        return selected

    def removal(self, directory, assets):
        records = []
        for asset in assets:
            path = directory / asset.name
            for target in (path, partial_path(path, asset)):
                checked_path(target, directory)
                if target.is_file():
                    info = target.stat()
                    records.append((target, info.st_size, info.st_mtime_ns, info.st_ino, info.st_nlink))
        return records

    @staticmethod
    def delete_token(records):
        identity = [(str(path), *signature) for path, *signature in records]
        return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode('utf-8')).hexdigest()

    def status(self, settings):
        with self.lock:
            in_use = self.in_use()
            rows = []
            for model in settings.local_catalog():
                identifier = model['id']
                model = {**model, 'readiness': self.readiness(settings, identifier)}
                if identifier not in MODEL_FILES:
                    rows.append(model)
                    continue
                directory, assets = self.targets(settings, identifier)
                try:
                    records = self.removal(directory, assets)
                    invalid_path = False
                except (OSError, ValueError):
                    records, invalid_path = [], True
                installed = {path.relative_to(directory).as_posix(): size for path, size, *_ in records}
                complete = all(installed.get(asset.name) == asset.size for asset in assets)
                conflicts = any(asset.name in installed and installed[asset.name] != asset.size for asset in assets)
                total = sum(asset.size for asset in assets)
                current = sum(min(asset.size, installed.get(asset.name, 0) or
                                  installed.get(partial_path(directory / asset.name, asset).relative_to(directory).as_posix(), 0))
                              for asset in assets)
                transfer = self.transfers.get((identifier, directory))
                if transfer and transfer.state in ('downloading', 'verifying', 'pausing'):
                    state = transfer.state
                elif invalid_path:
                    state = 'unavailable'
                elif conflicts:
                    state = 'conflict'
                elif complete:
                    state = 'ready'
                elif transfer and transfer.state == 'failed':
                    state = 'failed'
                else:
                    state = 'paused' if current and any(p.name.endswith('.part') for p, *_ in records) else 'missing'
                rows.append({**model, 'managed': True, 'state': state, 'used': identifier in in_use,
                             'total_bytes': total, 'current_bytes': current,
                             'download_source': transfer.source if transfer else None,
                             'speed_bytes': int(transfer.received / max(1, monotonic() - transfer.started))
                             if transfer and state == 'downloading' else 0,
                             'error': transfer.error if transfer else '',
                             'diagnostic_id': transfer.diagnostic_id if transfer else None,
                             'release_bytes': sum(size for _, size, _, _, nlink in records if nlink == 1),
                             'remove_files': [p.relative_to(directory).as_posix() for p, *_ in records],
                             'available_sources': [key for key in MAIN_SOURCES if any(key in asset.sources for asset in assets)],
                             'remove_token': self.delete_token(records) if records else None})
        return {'models': rows, 'sources': {key: SOURCES[key] for key in ('auto', *MAIN_SOURCES)}}

    def request(self, settings, identifier, action, body):
        with self.lock:
            if action in ('probe', 'smoke'):
                self.start_validation(settings, identifier, action)
                return self.status(settings)
            directory, assets = self.targets(settings, identifier)
            key = (identifier, directory)
            transfer = self.transfers.get(key)
            active = transfer and transfer.state in ('downloading', 'verifying', 'pausing')
            if identifier in self.validation_active:
                raise ValueError('请先等待此模型检查结束。')
            if action == 'pause':
                if active:
                    transfer.state = 'pausing'
                    transfer.stop.set()
            elif active:
                raise ValueError('请先暂停下载，等待文件写入结束。')
            elif action == 'delete':
                if identifier in self.in_use():
                    raise ValueError('有排队或运行中的任务使用此模型，请在任务结束后删除。')
                self.remove(directory, assets, body.get('confirmation'))
                self.transfers.pop(key, None)
            elif action in ('download', 'repair'):
                if action == 'repair' and identifier in self.in_use():
                    raise ValueError('有排队或运行中的任务使用此模型，请在任务结束后修复权重。')
                source = body.get('source', 'auto')
                if source not in ('auto', *MAIN_SOURCES):
                    raise ValueError('请选择支持的下载来源。')
                self.start(key, assets, source, repair=action == 'repair')
            else:
                raise ValueError('未知的模型操作。')
            return self.status(settings)

    def profile(self):
        if monotonic() - self.gpu_checked > 30:
            self.gpu = gpu_info()
            self.gpu_checked = monotonic()
        return self.gpu

    def signature(self, settings, identifier):
        files = []
        if identifier in MODEL_FILES:
            directory, assets = self.targets(settings, identifier)
            for asset in assets:
                path = directory / asset.name
                checked_path(path, directory)
                files.append(path)
        if identifier == LOCAL_TRIPOSR:
            files += [settings.triposr / name for name in TRIPOSR_FILES]
        elif identifier == LOCAL_TRIPOSG:
            files += [settings.triposg / name for name in TRIPOSG_FILES]
        elif settings.workflow_path and identifier == LOCAL_CUSTOM:
            files.append(Path(settings.workflow_path))
        if needs_comfy(identifier):
            runtime = settings.tools / 'ComfyUI_windows_portable'
            files.extend((runtime / 'ComfyUI/main.py', runtime / 'python_embeded/python.exe'))
        stats = []
        for path in files:
            try:
                stat = path.stat()
                stats.append((str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ino))
            except OSError:
                stats.append((str(path), None))
        devices = [{key: value for key, value in device.items() if key != 'free_mib'} for device in self.profile()]
        identity = [LOCAL_CAPABILITIES[identifier].revision, settings.comfy if needs_comfy(identifier) else None,
                    stats, devices]
        return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode('utf-8')).hexdigest()

    def readiness(self, settings, identifier):
        record = self.validation.get(identifier)
        phase = self.validation_active.get(identifier)
        if not record or not isinstance(record, dict):
            return {'phase': phase, 'weights': 'pending', 'environment': 'pending', 'smoke': 'pending'}
        try:
            valid = record['fingerprint'] == self.signature(settings, identifier)
        except (KeyError, OSError, ValueError):
            valid = False
        if not valid:
            return {'phase': phase, 'weights': 'pending', 'environment': 'pending', 'smoke': 'pending',
                    'message': '工具、权重或显卡环境已变化，请重新检查。'}
        return {**{key: value for key, value in record.items() if key != 'fingerprint'}, 'phase': phase}

    def start_validation(self, settings, identifier, action):
        if identifier not in {model['id'] for model in settings.local_catalog()}:
            raise ValueError('请选择已知的本地模型。')
        if self.busy():
            raise ValueError('等待正在进行的模型下载或检查后再试。')
        if action == 'smoke':
            with self.store.connection() as db:
                if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued', 'running') AND "
                              "id NOT IN (SELECT job_id FROM migrated_jobs WHERE held=1) AND "
                              "current_workflow(request) LIMIT 1").fetchone():
                    raise ValueError('请等待当前生产队列结束，再执行试跑。')
        self.validation_active[identifier] = action
        Thread(target=self.validate, args=(settings, identifier, action), daemon=True,
               name='model-check-' + identifier).start()

    def validate(self, settings, identifier, action):
        record = {'weights': 'pending', 'environment': 'pending', 'smoke': 'pending'}
        target = 'weights'
        try:
            record['fingerprint'] = self.signature(settings, identifier)
            previous = self.validation.get(identifier, {})
            if previous.get('fingerprint') == record['fingerprint']:
                for key in ('smoke', 'trial', 'seconds', 'peak_gpu_mib'):
                    if key in previous:
                        record[key] = previous[key]
            if identifier in MODEL_FILES:
                directory, assets = self.targets(settings, identifier)
                for asset in assets:
                    path = directory / asset.name
                    if file_size(path) != asset.size:
                        raise ValueError('该模型的权重未下载齐全。')
                    if file_digest(path) != asset.sha256:
                        raise ValueError('权重校验失败，请重新下载 {}。'.format(asset.name))
                record['weights'] = 'passed'
            else:
                record['weights'] = 'external'
            target = 'environment'
            record['runtime'] = environment_check(settings, identifier)
            record['gpu'] = self.profile()
            record['environment'] = 'passed'
            if action == 'smoke':
                target = 'smoke'
                started = monotonic()
                with TemporaryDirectory(prefix='.model-trial-', dir=str(self.store.root)) as path, GpuSample() as sample:
                    record['trial'] = smoke_geometry(settings, identifier, Path(path), uuid4().hex)
                record.update(smoke='passed', seconds=round(monotonic() - started, 1), peak_gpu_mib=sample.peak)
            if record['fingerprint'] != self.signature(settings, identifier):
                record['fingerprint'] = ''
                raise ValueError('检查期间模型或运行环境发生变化。')
        except (OSError, WorkflowError, ValueError, KeyError, TypeError, IndexError) as error:
            record[target] = 'failed'
            if target != 'smoke':
                record['smoke'] = 'pending'
            record['message'] = str(error)[:360] if isinstance(error, (WorkflowError, ValueError)) else '无法完成环境检查。'
        finally:
            record['checked_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
            with self.lock:
                self.validation[identifier] = record
                self.validation_active.pop(identifier, None)
                try:
                    write_json(self.validation_path, self.validation)
                except OSError:
                    record['message'] = '检查结果暂时无法写入工作区。'

    def start(self, key, assets, source, *, repair=False):
        identifier, directory = key
        directory.mkdir(parents=True, exist_ok=True)
        records = self.removal(directory, assets)
        known = {path.relative_to(directory).as_posix(): size for path, size, *_ in records}
        pending = [asset for asset in assets if repair or known.get(asset.name) != asset.size]
        if not repair and any(asset.name in known for asset in pending):
            raise ValueError('有尺寸不符的同名文件，请确认并删除后再下载。')
        if not pending:
            return
        if not repair:
            remaining = sum(max(0, asset.size - known.get(partial_path(directory / asset.name, asset).relative_to(directory).as_posix(), 0))
                            for asset in pending)
            if shutil.disk_usage(directory).free < remaining:
                raise ValueError('工具目录所在磁盘空间不足。')
        transfer = self.transfers[key] = Transfer()
        if self.activity:
            transfer.diagnostic_id = self.activity.case_for('weights', identifier)
            self.activity.record_diagnostic('environment_snapshot', case_id=transfer.diagnostic_id, component='weights',
                                            **environment_fields(directory))
            self.activity.record_diagnostic('tool_transfer', case_id=transfer.diagnostic_id, component='weights',
                                            model=identifier, source=source, phase='downloading', status='started',
                                            total=sum(asset.size for asset in pending))
        Thread(target=self.download, args=(directory, pending, source, transfer), daemon=True,
               kwargs={'repair': repair, 'identifier': identifier},
               name='local-model-' + identifier).start()

    def remove(self, directory, assets, confirmation):
        if not directory.is_dir():
            raise ValueError('模型文件已变更，请刷新后重试。')
        moved = []
        with ExitStack() as locks:
            for asset in assets:
                path = directory / asset.name
                if path.parent.is_dir():
                    checked_path(path, directory)
                    locks.enter_context(weight_lock(path))
            records = self.removal(directory, assets)
            if not records or not isinstance(confirmation, str) or self.delete_token(records) != confirmation:
                raise ValueError('模型文件已变更，请刷新并重新确认删除。')
            try:
                for path, *_ in records:
                    staged = path.with_name('.fablespool-remove-' + uuid4().hex)
                    path.rename(staged)
                    moved.append((path, staged))
            except OSError:
                for path, staged in reversed(moved):
                    staged.rename(path)
                raise ValueError('模型文件正被其他进程使用，请关闭该进程后重试。') from None
            for index, (_, staged) in enumerate(moved):
                try:
                    staged.unlink()
                except OSError:
                    for original, pending in reversed(moved[index:]):
                        pending.rename(original)
                    raise ValueError('无法删除正在占用的模型文件，请重试。') from None

    def download(self, directory, assets, source, transfer, *, repair=False, identifier=None):
        outcome, error = 'ready', ''
        failure = {}
        try:
            opener = build_opener(PublicDownloadRedirect())
            for asset in assets:
                transfer.check_pause()
                path = directory / asset.name
                checked_path(path, directory)
                path.parent.mkdir(parents=True, exist_ok=True)
                with weight_lock(path):
                    checked_path(path, directory)
                    existing = path.is_file()
                    if existing:
                        if repair:
                            transfer.state = 'verifying'
                        if file_size(path) == asset.size and (not repair or file_digest(path) == asset.sha256):
                            continue
                        if not repair:
                            raise DownloadFailed('下载目标有同名文件，请检查工具目录。')
                    part = partial_path(path, asset)
                    checked_path(part, directory)
                    transfer.resumed += file_size(part)
                    if repair and shutil.disk_usage(directory).free < max(0, asset.size - file_size(part)):
                        raise DownloadFailed('磁盘空间不足，无法下载替换权重。')
                    if existing:
                        staged = path.with_name('.fablespool-verified-' + uuid4().hex)
                        backup = path.with_name(path.name + '.invalid-' + uuid4().hex[:8])
                        try:
                            self.download_file(opener, asset, part, staged, source, transfer)
                            path.rename(backup)
                            try:
                                staged.replace(path)
                            except OSError:
                                backup.rename(path)
                                raise
                        finally:
                            staged.unlink(missing_ok=True)
                    else:
                        self.download_file(opener, asset, part, path, source, transfer)
        except DownloadPaused:
            outcome = 'paused'
        except DownloadFailed as exc:
            outcome, error = 'failed', str(exc)
            failure = error_fields(exc)
        except (OSError, ValueError, HTTPException) as exc:
            outcome, error = 'failed', '无法完成下载。请检查网络、工具目录权限和磁盘空间。'
            failure = error_fields(exc)
        finally:
            with self.lock:
                transfer.state, transfer.error = outcome, error
            if self.activity and transfer.diagnostic_id:
                if failure:
                    failure['error_code'] = transfer.error_code or 'weights_download_failed'
                self.activity.record_diagnostic('tool_transfer', case_id=transfer.diagnostic_id, component='weights',
                                                model=identifier, source=transfer.source or source, status=outcome,
                                                downloaded=transfer.received, resumed_bytes=transfer.resumed,
                                                total=sum(asset.size for asset in assets), retry_count=transfer.retries,
                                                **failure)
                if outcome == 'ready':
                    self.activity.resolve_case('weights', transfer.diagnostic_id, identifier)

    def download_file(self, opener, asset, part, path, preferred, transfer):
        choices = (preferred,) if preferred in asset.sources else tuple(asset.sources)
        for source in choices:
            transfer.source = source
            for _ in range(2):
                transfer.check_pause()
                transfer.state = 'downloading'
                try:
                    if file_size(part) > asset.size:
                        part.unlink()
                    while file_size(part) < asset.size:
                        transfer.check_pause()
                        self.download_range(opener, asset, source, part, transfer)
                    transfer.state = 'verifying'
                    if file_digest(part) != asset.sha256:
                        transfer.error_code = 'tool_archive_checksum'
                        part.unlink()
                        raise DownloadFailed('下载文件 SHA-256 校验失败。')
                    transfer.check_pause()
                    part.replace(path)
                    return
                except (OSError, HTTPException):
                    transfer.retries += 1
                    transfer.error_code = transfer.error_code or 'transfer_interrupted'
                    transfer.check_pause()
        raise DownloadFailed('可用下载源未能送达完整且校验通过的文件。已接收的进度会保留，可更换来源后重试。')

    def download_range(self, opener, asset, source, part, transfer):
        offset = file_size(part)
        end = min(offset + BLOCK_SIZE, asset.size) - 1
        request = Request(asset.sources[source], headers={'Range': 'bytes={}-{}'.format(offset, end),
                          'Accept-Encoding': 'identity', 'User-Agent': 'FableSpool/0.2.0'})
        with opener.open(request, timeout=15) as response:
            if response.status == 206:
                content_range = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
                if not content_range:
                    raise DownloadFailed('下载源返回了不一致的续传范围。')
                received_start, received_end, total = map(int, content_range.groups())
                if received_start != offset or not offset <= received_end <= end or total != asset.size:
                    raise DownloadFailed('下载源返回了不一致的续传范围。')
                length = received_end - offset + 1
            elif response.status == 200:
                if response.headers.get('Content-Length') not in (None, str(asset.size)):
                    raise DownloadFailed('文件长度与模型清单不一致。')
                offset = 0
                length = asset.size
            else:
                raise DownloadFailed('下载源未提供模型文件。')
            with part.open('ab' if offset else 'wb') as file:
                while length:
                    transfer.check_pause()
                    data = response.read(min(BUFFER_SIZE, length))
                    if not data:
                        raise DownloadFailed('文件传输中断。')
                    file.write(data)
                    transfer.received += len(data)
                    length -= len(data)
