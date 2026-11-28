"""Explicit model integrity, runtime and inference checks for Windows settings."""

import json
import shutil
import struct
import subprocess
import zlib

from .model_catalog import LOCAL_CAPABILITIES, LOCAL_TRIPOSG, LOCAL_TRIPOSR, needs_comfy
from .part_assets import internal_glb
from .workflow import (TRIPOSG_FILES, WORKERS, WorkflowError, json_api, local_geometry, tool_environment,
                       triposg_geometry, triposr_geometry)


def gpu_info():
    command = shutil.which('nvidia-smi')
    if not command:
        return []
    try:
        report = subprocess.run([command, '--query-gpu=name,driver_version,memory.total,memory.free',
                                 '--format=csv,noheader,nounits'], capture_output=True, text=True, check=True,
                                timeout=3, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        devices = []
        for row in report.stdout.splitlines():
            name, driver, total, free = [item.strip() for item in row.rsplit(',', 3)]
            devices.append({'name': name, 'driver': driver, 'total_mib': int(total), 'free_mib': int(free)})
        return devices
    except (ValueError, OSError, subprocess.SubprocessError):
        return []


def environment_check(settings, identifier):
    if needs_comfy(identifier):
        graph = settings.workflow(local_model=identifier)
        system = json_api(settings.comfy + '/system_stats', local=True, timeout=4)
        details = system.get('system', {})
        if not isinstance(details, dict) or not details:
            raise ValueError('ComfyUI 正在启动或未返回运行信息。')
        for node in sorted({item['class_type'] for item in graph.values()}):
            payload = json_api(settings.comfy + '/object_info/' + node, local=True, timeout=4)
            if node not in payload:
                raise ValueError('ComfyUI 缺少工作流节点 {}。'.format(node))
            if node == 'ImageOnlyCheckpointLoader':
                files = payload[node].get('input', {}).get('required', {}).get('ckpt_name', [[]])
                if any(item['inputs']['ckpt_name'] not in files[0] for item in graph.values()
                       if item['class_type'] == node):
                    raise ValueError('ComfyUI 尚未发现该工作流指定的权重。')
        return {'engine': 'ComfyUI', 'version': str(details.get('comfyui_version', '未知'))[:100]}
    if identifier == LOCAL_TRIPOSG:
        missing = settings.triposg_missing()
        command = [str(settings.triposg / TRIPOSG_FILES[0]), '-I', '-X', 'utf8', str(WORKERS / 'triposg.py'),
                   str(settings.triposg), '--probe']
    else:
        missing = settings.triposr_missing()
        command = [str(settings.triposr / '.venv/Scripts/python.exe'), '-I', '-X', 'utf8', '-c',
                   "import json, torch, trimesh, rembg; "
                   "assert torch.cuda.is_available(); "
                   "print(json.dumps({'torch':torch.__version__,'cuda':torch.version.cuda}))"]
    if missing:
        raise ValueError('缺少 {}'.format('、'.join(missing)))
    env = tool_environment()
    env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    try:
        result = subprocess.run(command, timeout=45, check=True, env=env, capture_output=True, text=True,
                                encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return {'engine': 'Python', **json.loads(result.stdout.strip().splitlines()[-1])}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        raise ValueError('独立 Python 无法载入模型依赖或 CUDA。') from None


def smoke_png(width=128):
    def chunk(name, content):
        return (struct.pack('>I', len(content)) + name + content
                + struct.pack('>I', zlib.crc32(name + content) & 0xffffffff))

    rows = bytearray()
    for y in range(width):
        rows.append(0)
        for x in range(width):
            d = ((x - .5 * width) / (.31 * width)) ** 2 + ((y - .51 * width) / (.38 * width)) ** 2
            shade = round(235 - 94 * min(d, 1) - (x / width) * 25)
            rows.extend((shade, int(shade * .87), int(shade * .69)) if d <= 1 else (255, 255, 255))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, width, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def smoke_geometry(settings, identifier, directory, client_id):
    reference = 'sample.png'
    (directory / reference).write_bytes(smoke_png())
    model = LOCAL_CAPABILITIES[identifier]
    job = {'id': client_id, 'request': {'source_views': {'front': reference}},
           'models': {'local_model': identifier, 'workflow_revision': model.revision,
                      'geometry_output_node': model.output_node}, 'details': {}}
    if identifier == LOCAL_TRIPOSG:
        triposg_geometry(settings, job, directory, quick=True)
    elif identifier == LOCAL_TRIPOSR:
        triposr_geometry(settings, job, directory)
    else:
        local_geometry(settings, job, directory, job['details'], lambda: None)
    path = directory / 'raw.glb'
    if path.stat().st_size > 256 * 1024 * 1024 or not internal_glb(path.read_bytes()):
        raise WorkflowError('试跑未返回包含网格的完整 GLB。', 'geometry_no_output')
    return {'bytes': path.stat().st_size}
