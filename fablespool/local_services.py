"""Launch the portable local providers when FableSpool owns their ports."""

import os
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from .artifacts import write_json
from .diagnostics import windows_app_paths
from .support_diagnostics import diagnostic, error_fields
from .tool_install import REQUIRED_FILES, RUNTIME_DIR, ready
from .workflow import WORKERS, tool_environment


DESKTOP_COMFY_PORT = 18188
OLLAMA_ADDRESS = 'http://127.0.0.1:11434'
COMFY_PORTS = {'http://127.0.0.1:{}'.format(port): port for port in (8188, DESKTOP_COMFY_PORT)}


def unreadable_model_directory(folder):
    """Check the directory handles Ollama needs when resolving model manifests on Windows."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    open_directory = kernel.CreateFileW
    open_directory.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_directory.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    invalid_handle = ctypes.c_void_p(-1).value

    for directory in (*reversed(folder.parents[:-1]), folder):
        handle = open_directory(str(directory), 0x80000000, 7, None, 3, 0x02000000, None)
        if handle == invalid_handle:
            return directory
        close(handle)
    return None


def managed_service_files(settings, name):
    tools = settings.tools
    managed = tools / RUNTIME_DIR / name
    if name == 'ollama' and settings.ollama == OLLAMA_ADDRESS:
        folder = tools / 'ollama'
        for candidate in (folder, managed):
            if ready(candidate, name):
                return (candidate / 'ollama.exe',)
        paths = [shutil.which('ollama'), *windows_app_paths('ollama.exe')]
        if local := os.environ.get('LOCALAPPDATA'):
            paths.append(Path(local) / 'Programs/Ollama/ollama.exe')
        return (next((Path(path).absolute() for path in paths if path and Path(path).is_file()),
                     folder / 'ollama.exe'),)
    if name == 'comfy' and settings.comfy in COMFY_PORTS:
        portable = tools / 'ComfyUI_windows_portable'
        root = managed if not ready(portable, name) and ready(managed, name) else portable
        return tuple(root / path for path in REQUIRED_FILES[name])
    return ()


def start_local_service(executable, arguments, cwd, port, log_path, overrides=None):
    tool = 'ollama' if port == 11434 else 'comfy'
    if not executable.is_file():
        diagnostic('tool_service', tool=tool, port=port, phase='startup', status='failed', error_code='tool_missing')
        return None
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.3):
            diagnostic('tool_service', tool=tool, port=port, phase='startup', status='checking',
                       port_open=True, error_code='port_in_use')
            return None
    except OSError:
        pass
    env = tool_environment()
    env.update(overrides or {})
    try:
        with log_path.open('ab') as log:
            return subprocess.Popen(
                [str(executable), *arguments], cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
    except OSError as error:
        evidence = {**error_fields(error), 'error_code': 'tool_not_executable'}
        diagnostic('tool_service', tool=tool, port=port, phase='startup', status='failed', **evidence)
        print('FableSpool: {}: {}'.format(log_path.name, type(error).__name__), file=sys.stderr, flush=True)
        return None


@contextmanager
def local_services(settings, logs=None, *, planning=True, geometry=True):
    tools = settings.tools
    logs = tools if logs is None else logs
    processes = []
    try:
        if planning and settings.ollama == OLLAMA_ADDRESS:
            executable, = managed_service_files(settings, 'ollama')
            overrides = {'OLLAMA_HOST': '127.0.0.1:11434', 'OLLAMA_NO_CLOUD': '1'}
            configured = getattr(settings, 'ollama_models', None)
            models = Path(configured) if configured else tools / 'ollama/models'
            if configured or models.is_dir() or executable.is_relative_to(tools):
                overrides['OLLAMA_MODELS'] = str(models)
            processes.append(start_local_service(
                executable, ['serve'], executable.parent, 11434, logs / 'ollama.log', overrides))
        port = COMFY_PORTS.get(settings.comfy)
        if geometry and port:
            python, script = managed_service_files(settings, 'comfy')
            comfy = script.parent
            if python.is_file() and script.is_file():
                try:
                    runtime = (logs / 'comfy-runtime').absolute()
                    paths = {name: runtime / name for name in ('input', 'output', 'temp', 'user')}
                    for path in paths.values():
                        path.mkdir(parents=True, exist_ok=True)
                    nodes = runtime / 'extra-paths.json'
                    write_json(nodes, {'FableSpool': {'base_path': str(WORKERS), 'custom_nodes': 'comfy_nodes'},
                                       'FableSpoolModels': {'base_path': str(tools / 'ComfyUI_windows_portable/ComfyUI'),
                                                           'checkpoints': 'models/checkpoints'}})
                    directory_args = [arg for name, path in paths.items() for arg in ('--' + name + '-directory', str(path))]
                    processes.append(start_local_service(
                        python,
                        ['-s', str(script), '--listen', '127.0.0.1', '--port', str(port),
                         '--lowvram', '--cache-none', '--disable-auto-launch', '--disable-all-custom-nodes', '--offline',
                         '--whitelist-custom-nodes', 'FableSpoolGeometry', '--extra-model-paths-config', str(nodes),
                         *directory_args],
                        comfy, port, logs / 'comfyui.log', {'FABLE_GEOMETRY_PYTHON': str(settings.geometry_python),
                                                           'FABLE_GEOMETRY_SCRIPT': str(WORKERS / 'hunyuan.py')},
                    ))
                except OSError as error:
                    diagnostic('tool_service', tool='comfy', port=port, phase='startup', status='failed',
                               **{**error_fields(error), 'error_code': 'tool_permission_denied'})
                    print('FableSpool: ComfyUI 工作目录: {}'.format(type(error).__name__), file=sys.stderr, flush=True)
            else:
                missing = [name for path, name in zip((python, script), REQUIRED_FILES['comfy']) if not path.is_file()]
                diagnostic('tool_service', tool='comfy', port=port, phase='startup', status='failed',
                           error_code='tool_missing', missing_files=missing)
        yield [process for process in processes if process is not None]
    finally:
        for process in processes:
            if process is not None and process.poll() is None:
                process.terminate()
