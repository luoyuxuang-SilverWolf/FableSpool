import ctypes
import json
import os
import re
from copy import copy
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4

from .artifacts import file_digest, write_json
from .jobs import timestamp
from .workflow import (FAL_ROUTE, TOKENHUB_MODELS, EndpointHTTPError, WorkflowError, fal_request, json_api, meshy_request, tencent,
                       tokenhub_request, tripo_request)


FIELDS = {
    'dashscope': ('ali_key', 'ali_url', 'ali_model'),
    'tokenhub': ('tokenhub_key', 'tokenhub_model', 'tokenhub_face_count'),
    'meshy': ('meshy_key',),
    'tripo': ('tripo_key',),
    'fal': ('fal_key',),
    'tencent': ('tencent_id', 'tencent_key', 'tencent_region', 'tencent_model', 'face_count'),
}
SECRETS = {'ali_key', 'tencent_id', 'tencent_key', 'tokenhub_key', 'meshy_key', 'tripo_key', 'fal_key'}
DASHSCOPE_HOSTS = {'dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com',
                   'dashscope-us.aliyuncs.com', 'cn-hongkong.dashscope.aliyuncs.com'}


def protect(data, encrypt):
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    transform = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    transform.argtypes = (ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob))
    transform.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = (wintypes.HLOCAL,)
    kernel32.LocalFree.restype = wintypes.HLOCAL
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, output = Blob(len(data), buffer), Blob()
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel32.LocalFree(output.data)


def dashscope_url(value):
    value = value.rstrip('/')
    parsed = urlsplit(value)
    host = parsed.netloc.lower()
    workspace = re.fullmatch(r'[a-z0-9][a-z0-9-]*\.[a-z0-9-]+\.maas\.aliyuncs\.com', host)
    if (parsed.scheme != 'https' or parsed.path != '/compatible-mode/v1'
            or '?' in value or '#' in value or (host not in DASHSCOPE_HOSTS and not workspace)):
        raise ValueError('请填写百炼官方 HTTPS Base URL，路径应为 /compatible-mode/v1。')
    return 'https://' + host + parsed.path


def validated(provider, values):
    if not isinstance(provider, str) or provider not in FIELDS or not isinstance(values, dict):
        raise ValueError('请选择有效的云服务和配置。')
    result = {}
    for name, value in values.items():
        if name not in FIELDS[provider]:
            raise ValueError('配置包含无法识别的字段。')
        if name in ('face_count', 'tokenhub_face_count'):
            if type(value) is not int or not 3000 <= value <= 1500000:
                raise ValueError('目标面数须在 3000–1500000 之间。')
            result[name] = value
            continue
        if not isinstance(value, str) or len(value) > 512 or any(ord(char) < 32 for char in value):
            raise ValueError('配置内容格式不正确。')
        value = value.strip()
        if name in SECRETS:
            if not value:
                continue
            if not re.fullmatch(r'[!-~]+', value):
                raise ValueError('凭据须为单行字符，且不可包含空格。')
        elif name == 'ali_url':
            value = dashscope_url(value)
        elif name == 'ali_model' and not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}', value):
            raise ValueError('请填写有效的百炼模型 ID。')
        elif name == 'tencent_region' and not re.fullmatch(r'[a-z][a-z0-9-]{0,39}', value):
            raise ValueError('请填写腾讯云地域 ID，例如 ap-guangzhou。')
        elif name == 'tencent_model' and value not in ('3.0', '3.1'):
            raise ValueError('请选择腾讯混元 3.0 或 3.1。')
        elif name == 'tokenhub_model' and value not in TOKENHUB_MODELS:
            raise ValueError('请选择 TokenHub 的 HY‑3D 3.0 或 3.1。')
        result[name] = value
    return result


def snapshot(provider, settings, record_id, saved_at):
    return {'id': record_id, 'provider': provider, 'saved_at': saved_at,
            'values': {name: getattr(settings, name) for name in FIELDS[provider]}}


class CloudSettings:
    def __init__(self, root, base):
        self.path = root / 'cloud-settings.dpapi'
        self.base = base
        self.lock = Lock()
        self.overrides = {}
        self.history = []
        self.revision = uuid4().hex
        self.windows = os.name == 'nt'
        self.load_error = False
        if self.windows and self.path.exists():
            try:
                saved = json.loads(protect(self.path.read_bytes(), encrypt=False))
                self._load(saved)
            except (KeyError, OSError, TypeError, ValueError):
                self.load_error = True

    def _load(self, saved):
        if not isinstance(saved, dict):
            raise ValueError('Invalid cloud settings file')
        legacy = 'version' not in saved
        overrides = saved if legacy else saved['overrides']
        if not isinstance(overrides, dict) or (not legacy and saved['version'] != 1):
            raise ValueError('Unsupported cloud settings format')
        overrides = {name: value for provider, fields in FIELDS.items()
                     for name, value in validated(provider, {key: overrides[key] for key in fields if key in overrides}).items()}
        if legacy:
            current = self._settings(overrides)
            history = [snapshot(provider, current, 'existing-' + provider, None)
                       for provider, fields in FIELDS.items() if overrides.keys() & fields]
        else:
            history = saved['history']
            if not isinstance(history, list):
                raise ValueError('Invalid cloud settings history')
            history = [entry for entry in history if not isinstance(entry, dict)
                       or not isinstance(entry.get('provider'), str) or entry['provider'] in FIELDS]
            if any(
                    not isinstance(entry, dict) or not isinstance(entry['id'], str)
                    or not isinstance(entry['saved_at'], (str, type(None)))
                    or not isinstance(entry['values'], dict) or entry['values'].keys() != set(FIELDS[entry['provider']])
                    for entry in history):
                raise ValueError('Invalid cloud settings history')
        self.overrides = overrides
        self.history = history
        self.revision = uuid4().hex

    def _settings(self, overrides):
        current = copy(self.base)
        for key, value in overrides.items():
            setattr(current, key, value)
        return current

    def effective(self):
        with self.lock:
            return self._settings(self.overrides)

    def effective_with_revision(self):
        with self.lock:
            return self._settings(self.overrides), self.revision

    def _public(self):
        current = self._settings(self.overrides)
        providers = {}
        for provider, fields in FIELDS.items():
            providers[provider] = {name: bool(getattr(current, name)) if name in SECRETS else getattr(current, name)
                                   for name in fields}
        return {'providers': providers, 'storage': 'windows' if self.windows else 'session',
                'load_error': self.load_error}

    def public(self):
        with self.lock:
            return self._public()

    def records(self):
        with self.lock:
            return [{name: entry[name] for name in ('id', 'provider', 'saved_at')} for entry in self.history]

    def record_detail(self, record_id):
        with self.lock:
            return next((entry for entry in self.history if entry['id'] == record_id), None)

    def save(self, provider, values):
        changes = validated(provider, values)
        with self.lock:
            updated = {**self.overrides, **changes}
            entry = snapshot(provider, self._settings(updated), uuid4().hex, timestamp())
            history = [entry, *self.history]
            self._save(updated, history)
            return self._public()

    def _write_blob(self, data):
        staging = self.path.with_suffix('.tmp')
        try:
            staging.write_bytes(data)
            staging.replace(self.path)
        finally:
            staging.unlink(missing_ok=True)

    def _save(self, overrides, history):
        if self.windows:
            saved = {'version': 1, 'overrides': overrides, 'history': history}
            self._write_blob(protect(json.dumps(saved).encode('utf-8'), encrypt=True))
        self.overrides = overrides
        self.history = history
        self.revision = uuid4().hex
        self.load_error = False

    def import_migration(self, folder):
        source_file = folder / 'source.dpapi'
        if not source_file.is_file():
            return 'skipped'
        if not self.windows:
            return 'unreadable'
        with self.lock:
            before = folder / 'settings-before.dpapi'
            after = folder / 'settings-after.dpapi'
            journal = folder / 'settings.json'
            current = file_digest(self.path) if self.path.is_file() else None
            if not journal.is_file():
                source = CloudSettings(folder, self.base)
                try:
                    source._load(json.loads(protect(source_file.read_bytes(), encrypt=False)))
                except (KeyError, OSError, TypeError, ValueError):
                    return 'unreadable'
                if self.load_error:
                    return 'target_unreadable'
                overrides = dict(self.overrides)
                for names in FIELDS.values():
                    if not self.overrides.keys() & set(names) and not any(
                            getattr(self.base, key) for key in SECRETS.intersection(names)):
                        overrides.update({key: source.overrides[key] for key in names if key in source.overrides})
                existing = {entry['id'] for entry in self.history}
                history = self.history + [entry for entry in source.history if entry['id'] not in existing]
                history.sort(key=lambda entry: entry['saved_at'] or '', reverse=True)
                if overrides == self.overrides and history == self.history:
                    return 'unchanged'
                if current:
                    before.write_bytes(self.path.read_bytes())
                saved = {'version': 1, 'overrides': overrides, 'history': history}
                after.write_bytes(protect(json.dumps(saved).encode('utf-8'), encrypt=True))
                write_json(journal, {'before': current, 'after': file_digest(after)})
            state = json.loads(journal.read_text(encoding='utf-8'))
            if current not in (state['before'], state['after']):
                return 'changed'
            if current != state['after']:
                self._write_blob(after.read_bytes())
            self._load(json.loads(protect(self.path.read_bytes(), encrypt=False)))
            return 'restored'

    def rollback_migration(self, folder):
        journal = folder / 'settings.json'
        if not journal.is_file():
            return 'skipped'
        with self.lock:
            state = json.loads(journal.read_text(encoding='utf-8'))
            current = file_digest(self.path) if self.path.is_file() else None
            if current not in (state['before'], state['after']):
                return 'changed'
            if state['before']:
                encrypted = (folder / 'settings-before.dpapi').read_bytes()
                saved = json.loads(protect(encrypted, encrypt=False))
                if current != state['before']:
                    self._write_blob(encrypted)
                self._load(saved)
            else:
                self.path.unlink(missing_ok=True)
                self.overrides, self.history = {}, []
                self.revision = uuid4().hex
            self.load_error = False
            return 'restored'

    def probe(self, provider, values):
        changes = validated(provider, values)
        with self.lock:
            current = self._settings({**self.overrides, **changes})
        probes = {'dashscope': probe_dashscope, 'tokenhub': probe_tokenhub, 'meshy': probe_meshy,
                  'tripo': probe_tripo, 'fal': probe_fal, 'tencent': probe_tencent}
        return probes[provider](current)


def result(status, message):
    return {'status': status, 'message': message}


def probe_dashscope(settings):
    if not settings.ali_key:
        return result('error', '请填写百炼 API Key。')
    try:
        response = json_api(dashscope_url(settings.ali_url) + '/models',
                            headers={'Authorization': 'Bearer ' + settings.ali_key}, timeout=10)
    except WorkflowError as error:
        if str(error) in ('接口返回 HTTP 401。', '接口返回 HTTP 403。'):
            return result('error', '百炼拒绝鉴权，请核对 API Key 与接入地址的地域和工作空间。')
        if str(error) in ('接口返回 HTTP 404。', '接口返回 HTTP 405。'):
            return result('limited', '百炼地址已响应，模型列表接口不可用，凭据尚待验证。')
        return result('error', '百炼连接测试失败。' + str(error))
    models = response.get('data')
    if not isinstance(models, list):
        return result('limited', '百炼地址已响应，模型列表格式异常，凭据尚待验证。')
    if any(isinstance(model, dict) and model.get('id') == settings.ali_model for model in models):
        return result('connected', '百炼鉴权通过，已在模型列表中找到规划模型。')
    return result('limited', '百炼鉴权通过，模型列表中未找到所填模型。')


def probe_tencent(settings):
    if not (settings.tencent_id and settings.tencent_key and settings.tencent_region):
        return result('error', '请填写 SecretId、SecretKey 和地域。')
    try:
        client, models, _ = tencent(settings, {'models': {}}, timeout=10)
    except WorkflowError as error:
        return result('error', str(error))
    from tencentcloud.common.exception.tencent_cloud_sdk_exception import TencentCloudSDKException

    request = models.QueryHunyuanTo3DProJobRequest()
    # A read-only query for a reserved test ID. Do not create a generation job here.
    request.JobId = '9000000000000000000'
    try:
        response = client.QueryHunyuanTo3DProJob(request)
    except TencentCloudSDKException as error:
        code = error.get_code() or ''
        if code.startswith(('AuthFailure', 'UnauthorizedOperation')):
            return result('error', '腾讯云拒绝鉴权，请核对凭据及混元生 3D 查询权限。')
        if code == 'UnsupportedRegion':
            return result('error', '腾讯云不支持当前地域，请核对服务开通地域。')
        if not error.get_request_id():
            return result('error', '腾讯云连接失败或超时。')
        if code in ('ResourceNotFound', 'ResourceNotFound.JobId', 'FailedOperation.JobNotExist', 'FailedOperation.JobNotFound'):
            return result('connected', '腾讯混元查询接口已通过鉴权，测试任务编号不存在。')
        code = code if re.fullmatch(r'[A-Za-z][A-Za-z0-9.]{0,63}', code) else '未知错误'
        return result('limited', '腾讯云已响应，查询权限尚待确认（{}）。'.format(code))
    if response.RequestId:
        return result('connected', '腾讯混元查询接口已响应。')
    return result('limited', '腾讯云响应未包含请求编号，凭据尚待验证。')


def probe_tokenhub(settings):
    try:
        reply = tokenhub_request(settings, '/models', timeout=10)
    except EndpointHTTPError as error:
        if error.status in (401, 403):
            return result('error', 'TokenHub 拒绝鉴权。请核对广州地域的按量付费 API Key。')
        return result('error', 'TokenHub 连接测试失败。' + str(error))
    except WorkflowError as error:
        return result('error', str(error))
    models = reply.get('data')
    if not isinstance(models, list):
        return result('limited', 'TokenHub 已响应，但模型列表格式异常。')
    if any(isinstance(item, dict) and item.get('id') == settings.tokenhub_model
           and item.get('status', 'online') == 'online' for item in models):
        return result('connected', 'TokenHub 鉴权通过，所选 HY‑3D 模型在线。')
    return result('limited', 'TokenHub 鉴权通过。请在控制台确认所选 HY‑3D 已开通并在密钥访问范围内。')


def probe_meshy(settings):
    try:
        reply = meshy_request(settings, '/balance', timeout=10)
    except EndpointHTTPError as error:
        if error.status in (401, 403):
            return result('error', 'Meshy 拒绝鉴权，请核对 API Key 和访问权限。')
        return result('error', 'Meshy 连接测试失败。' + str(error))
    except WorkflowError as error:
        return result('error', str(error))
    balance = reply.get('balance')
    if type(balance) is not int or balance < 0:
        return result('limited', 'Meshy 已响应，积分余额暂不可读。')
    return result('connected', 'Meshy 鉴权通过，可用积分 {}。'.format(balance))


def probe_fal(settings):
    try:
        fal_request(settings, FAL_ROUTE + '/requests/00000000-0000-0000-0000-000000000000/status', timeout=10)
    except EndpointHTTPError as error:
        if error.status in (401, 403):
            return result('error', 'fal 拒绝访问，请核对 API Key 与端点权限。')
        if error.status == 404:
            return result('limited', 'fal 已响应，测试编号不存在。实际生成权限以提交结果为准。')
        return result('error', 'fal 连接测试失败。' + str(error))
    except WorkflowError as error:
        return result('error', str(error))
    return result('limited', 'fal 队列已响应。实际生成权限以提交结果为准。')


def probe_tripo(settings):
    try:
        reply = tripo_request(settings, '/account/balance', timeout=10)
    except EndpointHTTPError as error:
        if error.status in (401, 403):
            return result('error', 'Tripo 鉴权失败，请核对中国站 API Key 与访问权限。')
        return result('error', 'Tripo 连接测试失败。' + str(error))
    except WorkflowError as error:
        return result('error', str(error))
    balance = reply.get('balance')
    if type(balance) not in (int, float) or not 0 <= balance < float('inf'):
        return result('limited', 'Tripo 已响应，积分余额暂不可读。')
    if balance < 40:
        return result('limited', 'Tripo 鉴权通过，可用积分 {:g}。高精度白模预计需要 40 积分。'.format(balance))
    return result('connected', 'Tripo 鉴权通过，可用积分 {:g}。'.format(balance))
