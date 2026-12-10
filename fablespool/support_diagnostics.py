"""Structured, local fault evidence shared by the engine and its workers."""

import os
import platform
import re
import shutil
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path


ACTIVE_DIAGNOSTICS = ContextVar('active_diagnostics', default=None)
CASE_ID = re.compile(r'[0-9a-f]{32}')
REQUEST_ID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
TOKEN = re.compile(r'[A-Za-z][A-Za-z0-9_.+-]{0,95}')
ROUTE = re.compile(r'/(?:[a-z0-9:-]+/?){1,10}')
VERSION = re.compile(r'v?\d+(?:\.\d+){0,5}(?:[A-Za-z0-9.+-]{0,30})')
PUBLIC_FILES = {
    'blender.exe', 'ollama.exe', 'python_embeded/python.exe', 'ComfyUI/main.py',
    'model.stl', 'asset.glb', 'raw.glb', 'preview.glb', 'model.3mf', 'part.FCStd', 'part.step',
}
TAG_FIELDS = {
    'component', 'tool', 'stage', 'phase', 'previous_phase', 'status', 'error_code', 'error_type',
    'source', 'mode', 'kind', 'provider', 'variant', 'download_mode', 'workflow', 'model',
    'category', 'method', 'architecture', 'check', 'version', 'system', 'cloud_state', 'asset_state',
}
COUNTER_FIELDS = {
    'elapsed_ms', 'timeout_ms', 'exit_code', 'winerror', 'errno', 'http_status', 'port', 'downloaded',
    'total', 'resumed_bytes', 'retry_count', 'repeat_count', 'free_bytes', 'required_bytes', 'gpu_memory_mib',
    'driver_count', 'file_count', 'completed_count', 'next_retry_seconds', 'attempt', 'started_at',
}
BOOL_FIELDS = {'retryable', 'port_open', 'remote_known', 'paid_confirmation_required', 'continued', 'recovered'}
TOOL_OUTPUT = {
    'planner_manifest_permission': (r'bad manifest[^\r\n]*(?:permission denied|access is denied|拒绝访问)',
                                    'Ollama 读取模型清单时遇到访问权限错误。'),
    'gpu_out_of_memory': (r'out of memory|cuda oom|hiperroroutofmemory', '运行时报告 GPU 显存不足。'),
    'gpu_driver_mismatch': (r'driver version is insufficient|cuda driver.*(?:old|version)|no nvidia driver',
                            '运行时报告显卡驱动不可用或版本不兼容。'),
    'gpu_runtime_unavailable': (r'torch not compiled with cuda|cuda is not available|no cuda gpus|no hip gpus',
                                '推理运行时未能使用显卡。'),
    'runtime_dependency_missing': (r'modulenotfounderror|no module named|dll load failed|importerror',
                                   '运行时报告 Python 模块或动态库加载失败。'),
    'tool_permission_denied': (r'permissionerror|permission denied|access is denied|winerror 5|拒绝访问',
                               '工具报告文件或目录访问被拒绝。'),
    'tool_disk_space': (r'no space left|disk full|not enough space|winerror 112|磁盘空间不足',
                        '工具报告磁盘空间不足。'),
    'tool_archive_unpack': (r'unrecognized archive format|truncated archive|unexpected end of archive|crc error',
                            '解压工具报告压缩包格式或数据不完整。'),
    'port_in_use': (r'address already in use|winerror 10048|only one usage of each socket address',
                    '服务报告端口已被占用。'),
    'tool_input_missing': (r'filenotfounderror|no such file or directory|winerror 2',
                           '工具报告所需文件不存在。'),
    'comfy_nodes_missing': (r'node class.*(?:not found|does not exist)|missing custom node',
                            'ComfyUI 报告所需节点缺失。'),
}


@contextmanager
def diagnostic_scope(sink):
    token = ACTIVE_DIAGNOSTICS.set(sink)
    try:
        yield
    finally:
        ACTIVE_DIAGNOSTICS.reset(token)


def active_diagnostics():
    return ACTIVE_DIAGNOSTICS.get() is not None


def diagnostic(event, **fields):
    sink = ACTIVE_DIAGNOSTICS.get()
    if sink is not None:
        sink(event, safe_fields(fields))


def safe_fields(fields):
    """Persist machine fields and recognized evidence, never raw arguments or errors."""
    result = {}
    for key, value in fields.items():
        if key in TAG_FIELDS and isinstance(value, str) and TOKEN.fullmatch(value):
            result[key] = value
        elif key in COUNTER_FIELDS and type(value) is int and abs(value) < 2**53:
            result[key] = value
        elif key in BOOL_FIELDS and type(value) is bool:
            result[key] = value
        elif key == 'operation' and isinstance(value, str) and (TOKEN.fullmatch(value) or ROUTE.fullmatch(value)):
            result[key] = value
        elif key in ('case_id', 'job_id', 'related_case_id') and isinstance(value, str) and CASE_ID.fullmatch(value):
            result[key] = value
        elif key == 'request_id' and isinstance(value, str) and REQUEST_ID.fullmatch(value):
            result[key] = value
        elif key == 'planning_model' and isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}(?::[a-zA-Z0-9_.-]{1,32})?', value):
            result[key] = value
        elif key in ('app_version', 'python_version', 'os_version', 'driver_version', 'workflow') and isinstance(value, str) and VERSION.fullmatch(value):
            result[key] = value
        elif key == 'gpu' and isinstance(value, str) and re.fullmatch(
                r'(?:NVIDIA|AMD|Intel|Microsoft)[A-Za-z0-9 ().+-]{0,75}', value):
            result[key] = value
        elif key in ('missing_files', 'artifacts') and isinstance(value, (list, tuple)):
            result[key] = [item for item in value if isinstance(item, str) and item in PUBLIC_FILES][:12]
        elif key == 'evidence' and isinstance(value, (list, tuple)):
            result[key] = [item for item in value if isinstance(item, str) and item in TOOL_OUTPUT][:8]
    return result


def tool_evidence(value):
    if isinstance(value, bytes):
        value = value[-16384:].decode('utf-8', 'replace')
    if not isinstance(value, str):
        return ()
    return tuple(code for code, (pattern, _) in TOOL_OUTPUT.items()
                 if re.search(pattern, value[-16384:], re.IGNORECASE))


def file_evidence(path, offset=0):
    try:
        with path.open('rb') as source:
            size = source.seek(0, 2)
            source.seek(max(offset, size - 16384))
            return tool_evidence(source.read(16384))
    except OSError:
        return ()


def error_fields(error):
    code = getattr(error, 'code', None)
    return {'error_code': code if isinstance(code, str) else None, 'error_type': type(error).__name__,
            'http_status': getattr(error, 'status', None) or (code if type(code) is int and 100 <= code <= 599 else None),
            'winerror': getattr(error, 'winerror', None), 'errno': getattr(error, 'errno', None),
            'exit_code': getattr(error, 'returncode', None)}


@lru_cache(maxsize=1)
def hardware():
    if os.name != 'nt':
        return {}
    from .model_readiness import gpu_info
    devices = gpu_info()
    if devices:
        primary = devices[0]
        return safe_fields({'gpu': primary['name'], 'driver_version': primary['driver'],
                            'gpu_memory_mib': primary['total_mib'], 'driver_count': len(devices)})
    command = [str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'),
               '-NoProfile', '-NonInteractive', '-Command',
               "Get-CimInstance Win32_VideoController | ForEach-Object { '{0}, {1}' -f $_.Name,$_.DriverVersion }"]
    try:
        result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, check=True, timeout=3,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return {}
    for line in result.stdout.decode('utf-8', 'replace').splitlines():
        name, separator, driver = line.rpartition(',')
        if not separator:
            continue
        fields = safe_fields({'gpu': name.strip(), 'driver_version': driver.strip()})
        if 'gpu' in fields:
            return fields
    return {}


def environment_fields(tools, *, include_hardware=False):
    result = {'app_version': os.environ.get('FABLESPOOL_APP_VERSION'), 'system': platform.system(),
              'os_version': platform.version(), 'architecture': platform.machine(), 'python_version': platform.python_version()}
    if tools is not None:
        try:
            folder = next(path for path in (tools, *tools.parents) if path.is_dir())
            result['free_bytes'] = shutil.disk_usage(folder).free
        except (OSError, StopIteration):
            pass
    if include_hardware:
        result.update(hardware())
    return safe_fields(result)
