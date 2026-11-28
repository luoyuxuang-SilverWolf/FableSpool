"""Launch the portable local providers when FableSpool owns their ports."""

import socket
import subprocess
import sys
from contextlib import contextmanager

from .artifacts import write_json
from .workflow import WORKERS, tool_environment


DESKTOP_COMFY_PORT = 18188
OLLAMA_ADDRESS = 'http://127.0.0.1:11434'
COMFY_PORTS = {'http://127.0.0.1:{}'.format(port): port for port in (8188, DESKTOP_COMFY_PORT)}


def managed_service_files(settings, name):
    if name == 'ollama' and settings.ollama == OLLAMA_ADDRESS:
        return (settings.tools / 'ollama/ollama.exe',)
    if name == 'comfy' and settings.comfy in COMFY_PORTS:
        portable = settings.tools / 'ComfyUI_windows_portable'
        return portable / 'python_embeded/python.exe', portable / 'ComfyUI/main.py'
    return ()


def start_local_service(executable, arguments, cwd, port, log_path, overrides=None):
    if not executable.is_file():
        return None
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.3):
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
        print('FableSpool: {}: {}'.format(log_path.name, type(error).__name__), file=sys.stderr, flush=True)
        return None


@contextmanager
def local_services(settings, logs=None, *, planning=True, geometry=True):
    tools = settings.tools
    logs = tools if logs is None else logs
    processes = []
    try:
        if planning and settings.ollama == OLLAMA_ADDRESS:
            ollama = tools / 'ollama'
            processes.append(start_local_service(
                ollama / 'ollama.exe', ['serve'], ollama, 11434, logs / 'ollama.log',
                {'OLLAMA_HOST': '127.0.0.1:11434', 'OLLAMA_MODELS': str(ollama / 'models'),
                 'OLLAMA_NO_CLOUD': '1'},
            ))
        port = COMFY_PORTS.get(settings.comfy)
        if geometry and port:
            portable = tools / 'ComfyUI_windows_portable'
            comfy = portable / 'ComfyUI'
            if (comfy / 'main.py').is_file():
                try:
                    runtime = (logs / 'comfy-runtime').absolute()
                    paths = {name: runtime / name for name in ('input', 'output', 'temp', 'user')}
                    for path in paths.values():
                        path.mkdir(parents=True, exist_ok=True)
                    nodes = runtime / 'extra-paths.json'
                    write_json(nodes, {'FableSpool': {'base_path': str(WORKERS), 'custom_nodes': 'comfy_nodes'}})
                    directory_args = [arg for name, path in paths.items() for arg in ('--' + name + '-directory', str(path))]
                    processes.append(start_local_service(
                        portable / 'python_embeded' / 'python.exe',
                        ['-s', str(comfy / 'main.py'), '--listen', '127.0.0.1', '--port', str(port),
                         '--lowvram', '--cache-none', '--disable-auto-launch', '--disable-all-custom-nodes', '--offline',
                         '--whitelist-custom-nodes', 'FableSpoolGeometry', '--extra-model-paths-config', str(nodes),
                         *directory_args],
                        comfy, port, logs / 'comfyui.log', {'FABLE_GEOMETRY_PYTHON': str(settings.geometry_python),
                                                           'FABLE_GEOMETRY_SCRIPT': str(WORKERS / 'hunyuan.py')},
                    ))
                except OSError as error:
                    print('FableSpool: ComfyUI 工作目录: {}'.format(type(error).__name__), file=sys.stderr, flush=True)
        yield [process for process in processes if process is not None]
    finally:
        for process in processes:
            if process is not None and process.poll() is None:
                process.terminate()
