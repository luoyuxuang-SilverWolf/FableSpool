"""Manage the Ollama planning model through the desktop's configured service."""

import json
import hashlib
import re
import shutil
from http.client import HTTPException
from threading import Lock, Thread
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .diagnostics import ollama_checks
from .support_diagnostics import diagnostic, error_fields
from .tool_download import download_archive
from .workflow import NoRedirectHandler, WorkflowError, json_api


PULL_PHASES = {'starting', 'downloading', 'verifying'}
OFFICIAL_MODEL = 'qwen2.5:3b'
OFFICIAL_BLOBS = 'https://ollama.com/v2/library/qwen2.5/blobs/'
MODEL_SIZE = 1929903008
MODEL_DIGEST = '5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6'
MODEL_FIELDS = {
    'system': ('66b9ea09bd5b7099cbb4fc820f31b575c0366fa439b08245566692c6784e281e', 68),
    'template': ('eb4402837c7829a690fa845de4d7f3fd842c2adee476d5341da8a46ea9255175', 1482),
    'license': ('b5c0e5cf74cf51af1ecbc4af597cfcd13fd9925611838884a681070838a14a50', 7387),
}
OFFICIAL_HOSTS = {'ollama.com', 'registry.ollama.ai', 'registry.ollama.com',
                  'dd20bb891979d25aebc8bec07b2b3bbc.r2.cloudflarestorage.com'}
PULL_ERRORS = (
    ('tool_disk_space', r'no space left|disk full|not enough space', '磁盘空间不足。请释放空间后重试。'),
    ('tool_permission_denied', r'permission denied|access is denied', 'Ollama 无法写入模型目录。请检查目录权限。'),
    ('planner_registry_tls', r'x509|tls handshake|certificate', 'Ollama 无法验证模型仓库的网络连接。请检查系统时间和证书，再重试。'),
    ('planner_registry_network', r'timeout|deadline|no such host|dial tcp|connection (?:reset|refused)|unexpected eof|proxyconnect',
     'Ollama 连接模型仓库失败或下载中断。请检查网络后重试。'),
    ('planner_model_unavailable', r'file does not exist|manifest unknown|model.*not found', 'Ollama 模型仓库找不到配置的模型。'),
    ('planner_registry_denied', r'unauthorized|forbidden|status(?: code)?[: ]+40[13]', '模型仓库拒绝了 Ollama 的下载请求。'),
    ('planner_registry_redirect', r'redirect target not allowed|resolves to non-public', 'Ollama 无法连接模型仓库的下载节点。'),
    ('planner_runtime_outdated', r'(?:newer|latest) version of ollama', '此模型需要更新 Ollama 后才能下载。'),
)


def pull_error(message='', status=None):
    for code, pattern, text in PULL_ERRORS:
        if re.search(pattern, message, re.IGNORECASE):
            break
    else:
        code, text = 'planner_pull_failed', 'Ollama 未能下载规划模型。请重试或查看本次诊断。'
        if status is not None and status >= 400:
            text = 'Ollama 下载接口返回 HTTP {}。请查看本次诊断后重试。'.format(status)
    error = WorkflowError(text, code)
    error.status = status
    return error


class ModelRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if (url.scheme != 'https' or url.hostname not in OFFICIAL_HOSTS or url.port not in (None, 443)
                or url.username is not None or url.password is not None):
            raise OSError('Unknown Ollama download host')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def install_verified_model(settings, update, stop):
    cache = settings.tools / '.fablespool-runtime' / 'planner' / MODEL_DIGEST
    cache.mkdir(parents=True, exist_ok=True)
    checkpoint = cache / 'qwen2.5-3b.gguf'
    if not checkpoint.is_file() and shutil.disk_usage(cache).free < MODEL_SIZE * 2 + 128 * 1024**2:
        raise WorkflowError('磁盘空间不足。请释放至少 4 GB 后继续下载。', 'tool_disk_space')
    public = build_opener(ModelRedirect())

    def open_blob(url, headers=None):
        path = urlsplit(url).path
        for attempt, host in enumerate(('ollama.com', 'registry.ollama.ai', 'ollama.com')):
            if stop.is_set():
                raise OSError('Workspace is closing')
            try:
                response = public.open(Request('https://' + host + path, headers={
                    'Accept-Encoding': 'identity', 'Cache-Control': 'no-cache', **(headers or {}),
                }), timeout=20)
                if response.status == 206 and headers and 'Range' in headers:
                    expected = 'bytes ' + headers['Range'].removeprefix('bytes=') + '/'
                    if not response.headers.get('Content-Range', '').startswith(expected):
                        response.close()
                        raise OSError('Official server returned a different byte range')
                return response
            except (OSError, HTTPException) as error:
                if attempt == 2:
                    raise
                if isinstance(error, HTTPError):
                    error.close()
                stop.wait(.3 * (attempt + 1))

    def report(phase, downloaded, total):
        update(phase, downloaded=downloaded, total=total, source='official_fallback')

    try:
        path = download_archive(open_blob, OFFICIAL_BLOBS + 'sha256:' + MODEL_DIGEST, checkpoint, MODEL_SIZE, MODEL_DIGEST, report)
        fields = {}
        for key, (digest, size) in MODEL_FIELDS.items():
            with open_blob(OFFICIAL_BLOBS + 'sha256:' + digest) as response:
                data = response.read(size + 1)
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise WorkflowError('Ollama 模型配置校验失败。请重新下载。', 'tool_archive_checksum')
            fields[key] = data.decode('utf-8')
    except ValueError:
        raise WorkflowError('备用下载未通过校验。请重试。', 'tool_archive_checksum') from None
    except (OSError, HTTPException) as error:
        reason = str(error.reason) if isinstance(error, URLError) else str(error)
        issue = pull_error(reason, getattr(error, 'code', None))
        if issue.code == 'planner_pull_failed' and not isinstance(error, HTTPError):
            issue = pull_error('connection reset')
        raise issue from None
    if stop.is_set():
        return
    local = build_opener(ProxyHandler({}), NoRedirectHandler())
    digest = 'sha256:' + MODEL_DIGEST
    endpoint = settings.ollama + '/api/blobs/' + digest
    try:
        with local.open(Request(endpoint, method='HEAD'), timeout=4):
            pass
    except HTTPError as error:
        with error:
            if error.code != 404:
                raise pull_error(status=error.code) from None
        try:
            with path.open('rb') as source:
                request = Request(endpoint, data=source, method='POST', headers={'Content-Length': str(MODEL_SIZE)})
                with local.open(request, timeout=120):
                    pass
        except HTTPError as error:
            with error:
                raise pull_error(error.read(16384).decode('utf-8', 'replace'), error.code) from None
    created = json_api(settings.ollama + '/api/create', {
        'model': OFFICIAL_MODEL, 'files': {path.name: digest}, **fields, 'stream': False,
    }, local=True, timeout=120)
    if created.get('status') != 'success':
        raise pull_error(str(created.get('error') or ''))
    return path


def pull_model(settings, update, stop):
    request = Request(settings.ollama + '/api/pull',
                      data=json.dumps({'model': settings.ollama_model, 'stream': True}).encode(),
                      headers={'Content-Type': 'application/json', 'Accept': 'application/x-ndjson'})
    opener = build_opener(ProxyHandler({}), NoRedirectHandler())
    layers = {}
    try:
        with opener.open(request, timeout=120) as response:
            while not stop.is_set():
                line = response.readline(65537)
                if not line:
                    break
                if len(line) > 65536:
                    raise WorkflowError('Ollama 返回了无效的下载进度。', 'planner_pull_protocol')
                if not line.strip():
                    continue
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError('expected a JSON object')
                if isinstance(item.get('error'), str):
                    raise pull_error(item['error'], response.status)
                status = item.get('status')
                if status == 'success':
                    return
                if status in ('verifying sha256 digest', 'writing manifest', 'removing any unused layers'):
                    update('verifying')
                digest, total, done = (item.get(key) for key in ('digest', 'total', 'completed'))
                if (isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest)
                        and type(total) is int and type(done) is int and 0 <= done <= total < 2**53):
                    layers[digest] = (done, total)
                    update('downloading', downloaded=sum(value[0] for value in layers.values()),
                           total=sum(value[1] for value in layers.values()))
    except HTTPError as error:
        with error:
            message = error.read(16384).decode('utf-8', 'replace')
        raise pull_error(message, error.code) from None
    except (ValueError, UnicodeError):
        raise WorkflowError('Ollama 返回了无法识别的下载进度。', 'planner_pull_protocol') from None
    except (OSError, HTTPException):
        raise WorkflowError('与 Ollama 的模型下载连接已中断。请重试。', 'transfer_interrupted') from None
    if not stop.is_set():
        raise WorkflowError('模型下载未完成。请重试以继续下载。', 'transfer_interrupted')


class PlanningModel:
    def __init__(self, activity, open_case, ensure_service, stop):
        self.activity = activity
        self.open_case = open_case
        self.ensure_service = ensure_service
        self.stop = stop
        self.lock = Lock()
        self.transfer = {}

    @staticmethod
    def key(settings):
        return settings.ollama, settings.ollama_model, settings.tools, getattr(settings, 'ollama_models', None)

    def progress(self, settings):
        with self.lock:
            return dict(self.transfer) if self.transfer.get('key') == self.key(settings) else {}

    def busy(self):
        with self.lock:
            return self.transfer.get('phase') in PULL_PHASES

    def status(self, settings):
        checks = ollama_checks(settings)
        service = checks[0]
        progress = self.progress(settings)
        progress.pop('key', None)
        installed = len(checks) == 2 and checks[1]['status'] == 'ready'
        if installed and progress.get('phase') == 'failed':
            progress = {}
        return {'model': settings.ollama_model, 'service': service['status'], 'service_message': service['message'],
                'installed': installed, **progress}

    def start(self, settings):
        with self.lock:
            if self.transfer.get('phase') in PULL_PHASES:
                return
            case_id = self.open_case('planner')
            self.transfer = {'key': self.key(settings), 'phase': 'starting', 'diagnostic_id': case_id}
            Thread(target=self.run, args=(settings, case_id), name='planning-model-download', daemon=True).start()

    def run(self, settings, case_id):
        def update(phase, **fields):
            with self.lock:
                previous = self.transfer['phase']
                self.transfer.update(phase=phase, **fields)
            if previous != phase:
                diagnostic('planner_pull', phase=phase, **fields)

        with self.activity.scoped(case_id, 'planner', planning_model=settings.ollama_model, tool='ollama'):
            diagnostic('planner_pull', phase='starting', status='started')
            verified = None
            try:
                self.ensure_service()
                if self.stop.is_set():
                    return
                status = self.status(settings)
                if status['service'] != 'ready':
                    raise WorkflowError('Ollama 服务尚未就绪。请先在「内置工具」中配置或启动。', 'planner_service_unavailable')
                if not status['installed']:
                    update('downloading')
                    try:
                        pull_model(settings, update, self.stop)
                    except WorkflowError as error:
                        if settings.ollama_model != OFFICIAL_MODEL or error.code not in (
                                'planner_registry_redirect', 'planner_registry_network', 'transfer_interrupted'):
                            raise
                        diagnostic('planner_pull', phase='downloading', status='retrying',
                                   source='official_fallback', **error_fields(error))
                        update('downloading', source='official_fallback', downloaded=0, total=MODEL_SIZE)
                        verified = install_verified_model(settings, update, self.stop)
                    if self.stop.is_set():
                        return
                    update('verifying')
                    if not self.status(settings)['installed']:
                        raise WorkflowError('下载已返回完成，Ollama 尚未列出这个模型。请重新检测。', 'planner_model_missing')
            except (WorkflowError, OSError) as error:
                evidence = error_fields(error)
                evidence['error_code'] = evidence['error_code'] or 'planner_pull_failed'
                details = self.progress(settings)
                diagnostic('planner_pull', phase='failed', previous_phase=details['phase'], status='failed',
                           downloaded=details.get('downloaded'), total=details.get('total'), **evidence)
                with self.lock:
                    self.transfer.update(phase='failed', error=str(error) if isinstance(error, WorkflowError) else
                                         '模型下载失败。请查看本次诊断。', error_code=evidence['error_code'])
                return
            if verified is not None:
                try:
                    verified.unlink(missing_ok=True)
                except OSError:
                    pass
            details = self.progress(settings)
            diagnostic('planner_pull', phase='completed', status='ready', downloaded=details.get('downloaded'), total=details.get('total'))
            self.activity.resolve_case('planner', case_id)
            with self.lock:
                self.transfer['phase'] = 'completed'
