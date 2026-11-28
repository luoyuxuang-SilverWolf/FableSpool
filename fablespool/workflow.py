import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies, proxy_bypass

from .artifacts import (CLOUD_VIEWS_FILE, GLB_NAME, committed_outputs, complete_glb, file_digest, file_size, publish_outputs, valid_glb,
                        validate_snapshot, write_json)
from .jobs import (CLOUD_MODELS, FILE_MODEL_FIELDS, LOCAL_CUSTOM, LOCAL_STANDARD, LOCAL_TRIPOSR, LOCAL_TURBO, MESHY_MODEL,
                   SUPPORTED_MODES, TOKENHUB_MULTIVIEW, TRIPO_MODEL, VIEWS, parse_cloud_views, timestamp)
from .model_catalog import HUNYUAN_SURFACE_NODE, LOCAL_CAPABILITIES, LOCAL_TRIPOSG, needs_comfy
from .model_files import MODEL_FILES, TRIPOSG_CODE, TRIPOSG_REVISION, U2NET_WEIGHT
from .progress import STAGES, event, preview_model_path, preview_path
from .recipes import INCOMPATIBLE, compatible, is_precision, stage_spec


PACKAGE = Path(os.path.abspath(__file__)).parent
WORKERS = (Path(sys._MEIPASS) / 'worker-runtime' / 'fablespool' if getattr(sys, 'frozen', False) else PACKAGE) / 'workers'
PORTABLE_TOOLS = PACKAGE.parent / 'data' / 'tools'
HUNYUAN_CHECKPOINT = 'hunyuan3d-dit-v2-mv-turbo_fp16.safetensors'
HUNYUAN_STANDARD_CHECKPOINT = 'hunyuan3d-dit-v2-mv_fp16.safetensors'
HUNYUAN_MODELS = {
    LOCAL_TURBO: ('Hunyuan3D-2mv Turbo', HUNYUAN_CHECKPOINT, 20),
    LOCAL_STANDARD: ('Hunyuan3D-2mv 标准版', HUNYUAN_STANDARD_CHECKPOINT, 50),
}
TRIPOSR_FILES = ('.venv/Scripts/python.exe', 'run.py', 'weights/config.yaml', 'weights/model.ckpt',
                 'weights/dino-config.json', 'weights/u2net.onnx')
TRIPOSG_FILES = ('.venv/Scripts/python.exe', 'upstream/triposg/pipelines/pipeline_triposg.py',
                 'upstream/triposg/inference_utils.py', 'recipe.json')
TOKENHUB_URL = 'https://tokenhub.tencentmaas.com/v1'
TOKENHUB_MODELS = ('hy-3d-3.0', 'hy-3d-3.1')
MESHY_URL = 'https://api.meshy.ai/openapi/v1'
MESHY_MULTI_IMAGE = '/multi-image-to-3d'
TRIPO_URL = 'https://openapi.tripo3d.com/v3'
TRIPO_VERSION = 'v3.1-20260211'


def hunyuan_workflow(views, model_id=LOCAL_TURBO):
    """Build the selected native ComfyUI multiview job."""
    _, checkpoint, steps = HUNYUAN_MODELS[model_id]
    graph = {}

    def add(node_id, class_type, **inputs):
        graph[node_id] = {'class_type': class_type, 'inputs': inputs}
        return [node_id, 0]

    model = add('checkpoint', 'ImageOnlyCheckpointLoader', ckpt_name=checkpoint)
    sampling = add('sampling', 'ModelSamplingAuraFlow', model=model, shift=1.0)
    conditioning = {}
    for view in VIEWS:
        if view in views:
            image = add('ref_' + view, 'LoadImage', image='FABLE_' + view.upper())
            conditioning[view] = add('encode_' + view, 'CLIPVisionEncode', clip_vision=['checkpoint', 1],
                                     image=image, crop='none')
    positive = add('views', 'Hunyuan3Dv2ConditioningMultiView', **conditioning)
    guided = add('guidance', 'FluxGuidance', conditioning=positive, guidance=3.5)
    latent = add('latent', 'EmptyLatentHunyuan3Dv2', resolution=3072, batch_size=1)
    shape = add('shape', 'KSampler', model=sampling, positive=guided, negative=['views', 1], latent_image=latent,
                seed=secrets.randbits(52), steps=steps, cfg=4.0, sampler_name='euler', scheduler='normal', denoise=1.0)
    volume = add('volume', 'VAEDecodeHunyuan3D', samples=shape, vae=['checkpoint', 2],
                 num_chunks=8000, octree_resolution=256)
    mesh = add('mesh', HUNYUAN_SURFACE_NODE, voxel=volume, threshold=.6, subject_only=False)
    add('save', 'SaveGLB', mesh=mesh, filename_prefix='fablespool/model')
    return graph


class WorkflowError(Exception):
    def __init__(self, message, code='workflow_blocked', metrics=None):
        super().__init__(message)
        self.code = code
        self.metrics = metrics or {}


class EndpointHTTPError(WorkflowError):
    def __init__(self, status):
        super().__init__('接口返回 HTTP {}。'.format(status), 'endpoint_http_error')
        self.status = status


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configured_tool(configured, default):
    if not configured:
        return shutil.which(default)
    if Path(configured).is_file():
        return str(Path(configured).absolute())
    return shutil.which(configured) or configured


class Settings:
    def __init__(self, environ=None, tools=None, *, default_comfy_port=8188):
        env = os.environ if environ is None else environ
        self.tools = tools if tools is not None else PORTABLE_TOOLS
        self.ollama = env.get('FABLE_OLLAMA_URL', 'http://127.0.0.1:11434').rstrip('/')
        self.comfy = env.get('FABLE_COMFY_URL', 'http://127.0.0.1:{}'.format(default_comfy_port)).rstrip('/')
        for endpoint in (self.ollama, self.comfy):
            parsed = urlsplit(endpoint)
            if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1') or parsed.username:
                raise ValueError('本地模型地址必须使用回环 HTTP。')
        self.ollama_model = env.get('FABLE_OLLAMA_MODEL', 'qwen2.5:3b')
        self.workflow_path = env.get('FABLE_COMFY_WORKFLOW')
        self.comfy_model = (env.get('FABLE_COMFY_MODEL', '自定义 ComfyUI 工作流') if self.workflow_path
                            else 'Hunyuan3D-2mv Turbo')
        self.triposr = Path(env.get('FABLE_TRIPOSR_HOME') or self.tools / 'TripoSR').absolute()
        self.triposg = Path(env.get('FABLE_TRIPOSG_HOME') or self.tools / 'TripoSG').absolute()
        bundled = Path(sys._MEIPASS) / 'geometry-runtime/python.exe' if getattr(sys, 'frozen', False) else None
        self.geometry_python = Path(env.get('FABLE_GEOMETRY_PYTHON') or bundled
                                    or self.triposr / '.venv/Scripts/python.exe').absolute()
        self.blender = configured_tool(env.get('FABLE_BLENDER'), 'blender')
        portable_blender = self.tools / 'blender-4.5.16-windows-x64' / 'blender.exe'
        if environ is None and not self.blender and portable_blender.is_file():
            self.blender = str(portable_blender)
        self.freecad = configured_tool(env.get('FABLE_FREECAD'), 'FreeCAD')
        self.ali_key = env.get('DASHSCOPE_API_KEY')
        self.ali_model = env.get('FABLE_DASHSCOPE_MODEL', 'qwen3.7-plus')
        self.ali_url = env.get('FABLE_DASHSCOPE_URL', 'https://dashscope.aliyuncs.com/compatible-mode/v1').rstrip('/')
        self.tencent_id = env.get('TENCENTCLOUD_SECRET_ID')
        self.tencent_key = env.get('TENCENTCLOUD_SECRET_KEY')
        self.tencent_region = env.get('FABLE_TENCENT_REGION')
        self.tencent_model = env.get('FABLE_TENCENT_MODEL', '3.1')
        self.face_count = int(env.get('FABLE_TENCENT_FACE_COUNT', '150000'))
        self.tokenhub_key = env.get('TOKENHUB_API_KEY')
        self.meshy_key = env.get('MESHY_API_KEY')
        self.tripo_key = env.get('TRIPO_API_KEY')
        self.tokenhub_model = env.get('FABLE_TOKENHUB_MODEL', 'hy-3d-3.1')
        self.tokenhub_face_count = int(env.get('FABLE_TOKENHUB_FACE_COUNT', '150000'))
        if self.tencent_model not in ('3.0', '3.1') or not 3000 <= self.face_count <= 1500000:
            raise ValueError('腾讯混元模型需为 3.0 或 3.1，面数须在 3000–1500000。')
        if self.tokenhub_model not in TOKENHUB_MODELS or not 3000 <= self.tokenhub_face_count <= 1500000:
            raise ValueError('TokenHub 模型需为 hy-3d-3.0 或 hy-3d-3.1，面数须在 3000–1500000。')

    @property
    def default_local_model(self):
        return LOCAL_CUSTOM if self.workflow_path else LOCAL_TURBO

    def local_catalog(self):
        checkpoints = self.tools / 'ComfyUI_windows_portable' / 'ComfyUI' / 'models' / 'checkpoints'
        models = []
        for key, (label, checkpoint, _) in HUNYUAN_MODELS.items():
            installed = file_size(checkpoints / checkpoint) > 0
            models.append({**LOCAL_CAPABILITIES[key].public(key),
                           'installed': installed, 'installation': '已找到权重' if installed else '待检查',
                           'requirements': checkpoint})
        installed = not self.triposr_missing()
        models.append({**LOCAL_CAPABILITIES[LOCAL_TRIPOSR].public(LOCAL_TRIPOSR),
                       'installed': installed, 'installation': '已找到运行文件' if installed else '待配置',
                       'requirements': '将 TripoSR、独立 Python 环境与权重放入工具目录。'})
        models.append({**LOCAL_CAPABILITIES[LOCAL_TRIPOSG].public(LOCAL_TRIPOSG),
                       'installed': not self.triposg_missing(), 'selectable': False,
                       'installation': '试验验证中',
                       'requirements': '单张干净背景或透明底正面图。环境和完整流程通过验收后开放。'})
        if self.workflow_path:
            installed = Path(self.workflow_path).is_file()
            models.append({**LOCAL_CAPABILITIES[LOCAL_CUSTOM].public(LOCAL_CUSTOM), 'label': self.comfy_model,
                           'installed': installed, 'installation': '已找到工作流' if installed else '待配置',
                           'requirements': '使用 FABLE_COMFY_WORKFLOW 指定的 API 工作流。'})
        return models

    def triposr_missing(self):
        return [name for name in TRIPOSR_FILES if not file_size(self.triposr / name)]

    def triposg_missing(self):
        missing = [name for name in TRIPOSG_FILES if not file_size(self.triposg / name)]
        try:
            recipe = json.loads((self.triposg / 'recipe.json').read_text(encoding='utf-8'))
            if (recipe.get('commit') != TRIPOSG_CODE or recipe.get('decoder') != 'marching-cubes'
                    or recipe.get('compatibility') != 1 or recipe.get('weights_revision') != TRIPOSG_REVISION):
                raise ValueError
        except (OSError, TypeError, AttributeError, ValueError):
            if 'recipe.json' not in missing:
                missing.append('recipe.json')
        return missing + [asset.name for asset in MODEL_FILES[LOCAL_TRIPOSG]
                          if file_size(self.triposg / 'weights' / asset.name) != asset.size]

    def models(self, mode, kind, cloud_model=None, *, local_model=None):
        if mode not in SUPPORTED_MODES:
            raise ValueError('请选择本地模式或 API 模式。')
        if cloud_model and (mode != 'cloud_api' or kind != 'figurine' or cloud_model not in CLOUD_MODELS):
            raise ValueError('请选择有效的云端手办模型。')
        if local_model is not None and (mode != 'local' or kind != 'figurine'):
            raise ValueError('本地几何模型用于本地手办任务。')
        if mode == 'local':
            result = {'planning': self.ollama_model, 'geometry': 'FreeCAD'}
            if kind == 'figurine':
                selected = local_model or self.default_local_model
                model = next((item for item in self.local_catalog() if item['id'] == selected), None)
                if model is None or not model.get('selectable', True):
                    raise ValueError('该本地模型不可用，请检查工具目录和工作流配置。')
                result.update(geometry=model['label'], local_model=selected, workflow_revision=model['workflow_revision'])
                if model['id'] in HUNYUAN_MODELS:
                    result['geometry_output_node'] = LOCAL_CAPABILITIES[selected].output_node
            return result
        if cloud_model == TRIPO_MODEL:
            if not self.tripo_key:
                raise ValueError('请先在设置中保存 Tripo API Key。')
            return {'planning': self.ollama_model, 'geometry': 'Tripo H3.1 高精度白模',
                    'tripo_model': TRIPO_VERSION}
        if cloud_model == MESHY_MODEL:
            if not self.meshy_key:
                raise ValueError('请先在设置中保存 Meshy API Key。')
            return {'planning': self.ollama_model, 'geometry': 'Meshy 7.1 Ultra 2K',
                    'meshy_model': MESHY_MODEL, 'meshy_resolution': '2k'}
        if cloud_model and not self.tokenhub_key:
            raise ValueError('请先在设置中保存 TokenHub API Key。')
        models = {'planning': self.ali_model,
                  'geometry': 'FreeCAD' if kind == 'dimension' else '腾讯混元 {}'.format(self.tencent_model)}
        if kind == 'figurine' and self.tokenhub_key:
            native = cloud_model == TOKENHUB_MULTIVIEW
            selected = 'hy-3d-3.1' if native else cloud_model or self.tokenhub_model
            models.update(geometry='TokenHub ' + selected + (' 原生多视角' if native else ''),
                          tokenhub_model=selected, face_count=self.tokenhub_face_count)
        else:
            models.update(tencent_model=self.tencent_model, tencent_region=self.tencent_region, face_count=self.face_count)
        return models

    def public(self):
        return {
            'local': {'planning': self.ollama_model, 'geometry': self.comfy_model,
                      'workflow_configured': not self.workflow_path or Path(self.workflow_path).is_file(),
                      'models': [model for model in self.local_catalog() if model.get('selectable', True)],
                      'default_model': self.default_local_model},
            'cloud_api': {'planning': self.ali_model, 'geometry': self.models('cloud_api', 'figurine')['geometry'],
                          'planning_configured': bool(self.ali_key),
                          'geometry_configured': bool(self.tokenhub_key or self.tencent_id and self.tencent_key and self.tencent_region),
                          'tokenhub_configured': bool(self.tokenhub_key), 'meshy_configured': bool(self.meshy_key),
                          'tripo_configured': bool(self.tripo_key)},
            'blender': bool(self.blender and Path(self.blender).is_file()),
            'freecad': bool(self.freecad and Path(self.freecad).is_file()),
        }

    def workflow(self, views=('front',), local_model=None):
        selected = local_model or self.default_local_model
        if selected in HUNYUAN_MODELS:
            return hunyuan_workflow(views, selected)
        if not needs_comfy(selected):
            return None
        if selected != LOCAL_CUSTOM or not self.workflow_path:
            raise ValueError('请选择已配置的 ComfyUI 工作流。')
        with Path(self.workflow_path).open(encoding='utf-8-sig') as source:
            graph = json.load(source)
        if not isinstance(graph, dict) or not graph or not all(
                isinstance(node, dict) and isinstance(node.get('class_type'), str) and isinstance(node.get('inputs'), dict)
                for node in graph.values()):
            raise ValueError('ComfyUI 工作流须导出为 API 格式 JSON。')
        return graph


def fetch(url, payload=None, headers=None, local=False, timeout=30, limit=10 * 1024 * 1024):
    request = Request(url, data=payload, headers=headers or {})
    if local:
        opener = build_opener(ProxyHandler({}), NoRedirectHandler())
    elif request.has_header('Authorization'):
        opener = build_opener(NoRedirectHandler())
    else:
        opener = build_opener()
    try:
        with opener.open(request, timeout=timeout) as response:
            content = response.read(limit + 1)
            declared_size = response.headers.get('Content-Length', '')
    except HTTPError as error:
        raise EndpointHTTPError(error.code) from None
    except HTTPException:
        raise WorkflowError('接口响应中断，请恢复任务后重试。', 'transfer_interrupted') from None
    except (URLError, TimeoutError, OSError):
        raise WorkflowError('接口连接失败或超时。', 'endpoint_unreachable') from None
    if len(content) > limit:
        raise WorkflowError('接口返回超过文件大小上限。', 'transfer_limit')
    if declared_size.isdigit() and int(declared_size) != len(content):
        raise WorkflowError('接口响应中断，请恢复任务后重试。', 'transfer_interrupted')
    return content


def json_api(url, payload=None, headers=None, local=False, timeout=30):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    try:
        value = json.loads(fetch(url, data, {'Content-Type': 'application/json', **(headers or {})}, local, timeout))
    except (ValueError, UnicodeError):
        raise WorkflowError('接口未返回有效 JSON。') from None
    if not isinstance(value, dict):
        raise WorkflowError('接口返回的 JSON 结构不正确。')
    return value


def read_plan(text):
    try:
        value = json.loads(text)
        summary, checks = value['summary'], value['checks']
        if not isinstance(summary, str) or not summary.strip() or not isinstance(checks, list) or any(not isinstance(item, str) for item in checks):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise WorkflowError('规划模型未返回有效任务单，请重试规划。', 'invalid_asset_plan') from None
    return {'summary': summary.strip()[:3000], 'checks': [item[:500] for item in checks[:12]]}


def image_data(path):
    return base64.b64encode(path.read_bytes()).decode('ascii')


def agent_reply(settings, job, prompt, schema, directory, with_views=False):
    if job['request']['mode'] == 'local' or job['models'].keys() & FILE_MODEL_FIELDS:
        response = json_api(settings.ollama + '/api/generate', {
            'model': job['models']['planning'], 'prompt': prompt, 'format': schema, 'stream': False, 'keep_alive': 0,
        }, local=True, timeout=180)
        return response.get('response')
    else:
        if not settings.ali_key:
            raise WorkflowError('尚未配置百炼 API Key。')
        if urlsplit(settings.ali_url).scheme != 'https':
            raise WorkflowError('百炼接口须使用 HTTPS。')
        parts = [{'type': 'text', 'text': prompt}]
        views = job['request']['source_views'] if with_views else {}
        for view, relative in views.items():
            path = directory / relative
            mime = 'png' if path.suffix == '.png' else 'jpeg'
            parts.append({'type': 'text', 'text': view})
            parts.append({'type': 'image_url', 'image_url': {'url': 'data:image/{};base64,{}'.format(mime, image_data(path))}})
        response = json_api(settings.ali_url + '/chat/completions', {
            'model': job['models']['planning'], 'messages': [{'role': 'user', 'content': parts}],
            'response_format': {'type': 'json_object'}, 'enable_thinking': False,
        }, headers={'Authorization': 'Bearer ' + settings.ali_key}, timeout=90)
        try:
            return response['choices'][0]['message']['content']
        except (KeyError, IndexError, TypeError):
            raise WorkflowError('百炼未返回规划内容。') from None


def plan(settings, job, directory):
    task = job['request']
    asset = task.get('pipeline') == 'asset'
    prompt = ('按原始任务给出加工提醒。用中文以 JSON 对象输出 summary（文字）和 checks（文字数组）。'
              '不可更改已填尺寸、机型或材料，也不可推断缺失的装配间隙。\n' + json.dumps(task, ensure_ascii=False))
    schema = {'type': 'object', 'properties': {'summary': {'type': 'string'},
              'checks': {'type': 'array', 'items': {'type': 'string'}}}, 'required': ['summary', 'checks']}
    if asset:
        profiles = ['rigid'] if task['kind'] == 'dimension' else ['rigid', 'bust', 'humanoid']
        schema['properties']['rig_profile'] = {'type': 'string', 'enum': profiles}
        schema['required'].append('rig_profile')
        prompt += ('\n另外输出 rig_profile，依据模型性质从 {} 选择。bust 适合胸像，humanoid 适合正立伸展的完整人形，'
                   'rigid 适合静态或规则物件。检查应针对输入中的造型、尺寸和质量要求。').format(', '.join(profiles))
    try:
        text = agent_reply(settings, job, prompt, schema, directory, with_views=True)
        parsed = read_plan(text)
        if asset:
            profile = json.loads(text).get('rig_profile')
            if profile not in profiles:
                raise WorkflowError('Agent 未给出有效的绑定类型。', 'invalid_asset_plan')
            parsed['rig_profile'] = profile
    except WorkflowError:
        if not job['models'].keys() & FILE_MODEL_FIELDS:
            raise
        description = task['description']
        profile = 'bust' if '胸像' in task['title'] or '胸像绑定' in description else (
            'humanoid' if '人形绑定' in description else 'rigid')
        parsed = {'summary': description or task['title'], 'checks': ['复测模型尺寸', '按要求检查网格闭合'],
                  'rig_profile': profile}
        event(directory, 'plan', '本机规划模型暂不可用，采用基础生产计划。', level='warning')
    write_json(directory / 'plan.json', {'input': task, 'plan': parsed})


def file_form(path, field_name, mime):
    boundary = uuid.uuid4().hex
    local_name = uuid.uuid4().hex + path.suffix
    field = ('--{}\r\nContent-Disposition: form-data; name="{}"; filename="{}"\r\n'
             'Content-Type: {}\r\n\r\n').format(boundary, field_name, local_name, mime)
    tail = '\r\n--{}--\r\n'.format(boundary)
    return field.encode() + path.read_bytes() + tail.encode(), 'multipart/form-data; boundary=' + boundary


def comfy_upload(endpoint, path):
    content, mime = file_form(path, 'image', 'application/octet-stream')
    response = json.loads(fetch(endpoint + '/upload/image', content, {'Content-Type': mime}, local=True))
    return '/'.join(filter(None, (response.get('subfolder'), response['name'])))


def files_in(value):
    if isinstance(value, dict):
        if isinstance(value.get('filename'), str):
            yield value
        for item in value.values():
            yield from files_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from files_in(item)


def save_glb(path, content):
    if not valid_glb(content, len(content)):
        raise WorkflowError('几何服务返回的文件不是完整 GLB。', 'invalid_geometry_file')
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(content)
    temporary.replace(path)


def select_comfy_mesh(outputs, output_node=None):
    choices = [file for file in files_in(outputs.get(output_node, {}) if output_node else outputs)
               if file['filename'].lower().endswith('.glb')]
    if len(choices) > 1:
        raise WorkflowError('几何结果有多个 GLB。请使用单一明确的 SaveGLB 输出节点。', 'geometry_ambiguous')
    return choices[0] if choices else None


def hunyuan_subject_only(description):
    return bool(re.search(r'只(?:保留|生成|建模)[^，。；\n]{0,10}(?:主体|本体|人物|角色)'
                          r'|(?:不要|不含|不包含|去掉|去除|清除|移除|剔除|忽略)(?:场景|画面)?(?:的)?(?:背景|地板|天花板)',
                          description))


def foreground_weight(settings, directory, stage='geometry'):
    asset = U2NET_WEIGHT
    cache = settings.tools / 'foreground'
    target = cache / asset.name
    try:
        for path in (target, settings.triposr / 'weights' / asset.name):
            if file_size(path) == asset.size and file_digest(path) == asset.sha256:
                return path
        cache.mkdir(parents=True, exist_ok=True)
        event(directory, stage, '正在下载本地前景分割权重并校验完整性。', .30)
        with TemporaryDirectory(prefix='foreground-', dir=str(cache)) as scratch:
            temporary = Path(scratch) / asset.name
            temporary.write_bytes(fetch(asset.sources['github'], timeout=60, limit=asset.size))
            if file_size(temporary) != asset.size or file_digest(temporary) != asset.sha256:
                raise ValueError
            temporary.replace(target)
    except (OSError, ValueError, WorkflowError):
        raise WorkflowError('前景分割权重未能下载或校验，请检查连接和工具目录后恢复任务。',
                            'foreground_weight_unavailable') from None
    return target


def hunyuan_references(settings, directory, views, subject_only, stage='geometry'):
    if not settings.geometry_python.is_file():
        raise WorkflowError('未找到混元网格处理组件，请重新解压完整客户端。', 'geometry_runtime_missing')
    prepared = directory / '.pipeline' / 'geometry-refs'
    prepared.mkdir(parents=True, exist_ok=True)
    uploads = {view: directory / relative for view, relative in views.items()}
    weight = None
    with TemporaryDirectory(prefix='refs-', dir=str(prepared)) as scratch:
        staging = Path(scratch)
        for view, source in uploads.items():
            matte = staging / (view + '.png')
            command = [str(settings.geometry_python), '-I', '-B', str(WORKERS / 'hunyuan.py'),
                       'reference', str(source), str(matte)]
            if subject_only:
                command.append('--subject-only')
            try:
                result = subprocess.run(command, check=False, timeout=75, capture_output=True, env=tool_environment(),
                                        stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                if result.returncode == 3:
                    if weight is None:
                        weight = foreground_weight(settings, directory, stage)
                    result = subprocess.run([*command, '--weight', str(weight)], check=False, timeout=75,
                                            capture_output=True, env=tool_environment(), stdin=subprocess.DEVNULL,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                if result.returncode:
                    raise ValueError
            except (OSError, ValueError, subprocess.SubprocessError):
                raise WorkflowError('无法提取 {} 视图的前景，请检查图片是否完整并包含清楚的主体。'.format(view),
                                    'foreground_invalid') from None
        for view in uploads:
            matte = staging / (view + '.png')
            if matte.is_file():
                matte.replace(prepared / matte.name)
                rgb = staging / (view + '-rgb.png')
                uploads[view] = prepared / rgb.name
                rgb.replace(uploads[view])
                metadata = staging / (view + '.json')
                if metadata.is_file():
                    metadata.replace(prepared / metadata.name)
    return uploads


def local_geometry(settings, job, directory, details, persist, *, destination=None, prepared=None,
                   graph_path=None, log_stage='geometry', progress_range=(0, 1)):
    snapshot = graph_path or directory / 'workflow-api.json'
    views = job['request']['source_views'] if prepared is None else prepared
    destination = destination or directory / GLB_NAME
    start, end = progress_range

    def log(message, progress=None):
        if job['request'].get('pipeline') == 'asset':
            event(directory, log_stage, message, None if progress is None else start + (end - start) * progress)

    if not snapshot.is_file():
        write_json(snapshot, settings.workflow(views, job['models'].get('local_model')))
    graph = json.loads(snapshot.read_text(encoding='utf-8'))
    selected = job['models'].get('local_model')
    output_node = job['models'].get('geometry_output_node') if job['request'].get('pipeline') == 'asset' else None
    if output_node and graph.get(output_node, {}).get('class_type') != 'SaveGLB':
        raise WorkflowError('工作流的主网格节点无效，请重新提交任务。', 'geometry_ambiguous')
    provenance = details.setdefault('geometry_source', {
        'recipe': job['models'].get('workflow_revision'),
        'output_node': output_node,
        'seed': graph.get('shape', {}).get('inputs', {}).get('seed') if selected in HUNYUAN_MODELS else None,
        'weight_digests': {asset.name: asset.sha256 for asset in MODEL_FILES.get(selected, ())},
    })
    prompt_id = details.get('comfy_prompt_id')
    if not prompt_id:
        source_images = {view: directory / relative for view, relative in views.items()} if prepared is None else prepared
        if selected in HUNYUAN_MODELS and graph.get('mesh', {}).get('class_type') == HUNYUAN_SURFACE_NODE:
            if HUNYUAN_SURFACE_NODE not in json_api(settings.comfy + '/object_info/' + HUNYUAN_SURFACE_NODE,
                                                   local=True, timeout=5):
                raise WorkflowError('当前 ComfyUI 缺少混元曲面节点，请使用 FableSpool 启动的本机 ComfyUI。',
                                    'geometry_runtime_missing')
            subject_only = (hunyuan_subject_only(job['request'].get('description', '')) if prepared is None
                            else graph['mesh']['inputs']['subject_only'])
            graph['mesh']['inputs']['subject_only'] = subject_only
            if prepared is None:
                source_images = hunyuan_references(settings, directory, views, subject_only)
            provenance['mesh_extraction'] = 'marching-cubes'
            provenance['foreground_views'] = [view for view in views
                                              if source_images[view] != directory / job['request']['source_views'][view]]
            if provenance['foreground_views']:
                log('已分离参考图前景，使用主体视图生成。', .12)
            write_json(snapshot, graph)
        snapshot_text = json.dumps(graph)
        expected = {'FABLE_' + view.upper(): view for view in VIEWS}
        missing = [view for marker, view in expected.items() if '"' + marker + '"' in snapshot_text and view not in views]
        if missing:
            raise WorkflowError('当前模板需要 {} 视图，请补齐参考图后新建任务。'.format('、'.join(missing)))
        for view, source in source_images.items():
            marker = 'FABLE_{}'.format(view.upper())
            if '"' + marker + '"' not in snapshot_text:
                raise WorkflowError('工作流未接入所选的 {} 视图。'.format(view))
            snapshot_text = snapshot_text.replace('"' + marker + '"', json.dumps(comfy_upload(settings.comfy, source)))
            log('参考图已载入本机生成器 · {}'.format(view), .15)
        reply = json_api(settings.comfy + '/prompt', {'prompt': json.loads(snapshot_text), 'client_id': job['id']}, local=True)
        prompt_id = reply.get('prompt_id')
        if not prompt_id:
            raise WorkflowError('ComfyUI 没有返回任务编号。')
        details['comfy_prompt_id'] = prompt_id
        persist()
    log('已取得 ComfyUI 任务编号，等待几何生成。', .30)
    for attempt in range(300):
        record = json_api(settings.comfy + '/history/' + prompt_id, local=True).get(prompt_id)
        if record:
            file = select_comfy_mesh(record.get('outputs', {}), output_node)
            if file:
                log('网格已生成，正在接收并验证 GLB。', .85)
                query = urlencode({key: file[key] for key in ('filename', 'subfolder', 'type') if key in file})
                save_glb(destination,
                         fetch(settings.comfy + '/view?' + query, local=True, limit=256 * 1024 * 1024))
                provenance['prompt_id'] = prompt_id
                return
            details['comfy_prompt_id'] = None
            persist()
            raise WorkflowError('ComfyUI 任务结束，未得到 GLB。请查看其执行日志。', 'geometry_no_output')
        if attempt == 3:
            queues = json_api(settings.comfy + '/queue', local=True)
            entries = queues.get('queue_running', []) + queues.get('queue_pending', [])
            if not any(len(entry) > 1 and entry[1] == prompt_id for entry in entries):
                if not json_api(settings.comfy + '/history/' + prompt_id, local=True).get(prompt_id):
                    details['comfy_prompt_id'] = None
                    persist()
                    raise WorkflowError('ComfyUI 已丢失此任务。恢复时将重新提交本地生成。', 'geometry_no_output')
        if attempt and attempt % 8 == 0:
            log('仍在等待 ComfyUI 返回网格 · 约 {} 秒'.format(attempt * 2))
            persist()
        time.sleep(2)
    raise WorkflowError('ComfyUI 等待超时。恢复任务时继续查询原编号。', 'geometry_timeout')


def triposg_geometry(settings, job, directory, *, quick=False):
    missing = settings.triposg_missing()
    if missing:
        raise WorkflowError('TripoSG 独立环境或权重缺失。', 'triposg_missing', {'missing': missing})
    pipeline = directory / '.pipeline'
    pipeline.mkdir(exist_ok=True)
    reference = directory / job['request']['source_views']['front']
    env = tool_environment()
    env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONUTF8='1')
    seed = 42
    event(directory, 'geometry', 'TripoSG 正在从正面图生成本机白模。', .22)
    with TemporaryDirectory(prefix='triposg-', dir=str(pipeline)) as scratch:
        output = Path(scratch) / 'mesh.glb'
        command = [str(settings.triposg / TRIPOSG_FILES[0]), '-I', '-X', 'utf8', str(WORKERS / 'triposg.py'),
                   str(settings.triposg), str(reference), str(output), '--seed', str(seed)]
        if quick:
            command.append('--quick')
        try:
            result = subprocess.run(command, cwd=str(settings.triposg), env=env, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=900, check=False,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise WorkflowError('TripoSG 运行超时。', 'triposg_timeout') from None
        except OSError:
            raise WorkflowError('无法启动 TripoSG 独立运行器。', 'triposg_missing') from None
        (pipeline / 'triposg.log').write_bytes(result.stdout + b'\n' + result.stderr)
        if result.returncode or not complete_glb(output):
            if b'out of memory' in result.stderr.lower():
                raise WorkflowError('TripoSG 显存不足。请释放 GPU 资源后重试。', 'geometry_gpu_oom')
            raise WorkflowError('TripoSG 未产生有效 GLB，详情见任务日志。', 'triposg_failed')
        output.replace(directory / GLB_NAME)
    job['details']['geometry_source'] = {'recipe': 'triposg-1', 'revision': TRIPOSG_REVISION,
                                         'code_commit': TRIPOSG_CODE, 'seed': seed,
                                         'weight_digests': {asset.name: asset.sha256
                                                            for asset in MODEL_FILES[LOCAL_TRIPOSG]}}


def triposr_geometry(settings, job, directory):
    missing = settings.triposr_missing()
    if missing:
        raise WorkflowError('请配置本地 TripoSR。缺少 {}。'.format('、'.join(missing)), 'triposr_missing')
    weights = settings.triposr / 'weights'
    reference = directory / job['request']['source_views']['front']
    pipeline = directory / '.pipeline'
    pipeline.mkdir(exist_ok=True)
    env = tool_environment()
    env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', U2NET_HOME=str(weights),
               PYTHONUTF8='1', CUDA_VISIBLE_DEVICES=env.get('CUDA_VISIBLE_DEVICES', '0'))
    event(directory, 'geometry', 'TripoSR 正在处理正面参考图并生成白模。', .2)
    with TemporaryDirectory(prefix='.triposr-', dir=str(pipeline)) as scratch:
        target = Path(scratch)
        command = [str(settings.triposr / TRIPOSR_FILES[0]), '-I', '-X', 'utf8',
                   str(WORKERS / 'triposr.py'), str(settings.triposr / 'run.py'), str(reference),
                   '--pretrained-model-name-or-path', str(weights), '--model-save-format', 'glb',
                   '--output-dir', str(target)]
        try:
            with (pipeline / 'triposr.log').open('wb') as log:
                subprocess.run(command, cwd=str(settings.triposr), env=env, stdout=log, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, timeout=600, check=True,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise WorkflowError('TripoSR 运行超时。可查看工作区内的 triposr.log。', 'triposr_timeout') from None
        except (OSError, subprocess.CalledProcessError):
            raise WorkflowError('TripoSR 未能生成网格。请检查 Python、CUDA 和 triposr.log。', 'triposr_failed') from None
        output = target / '0' / 'mesh.glb'
        if not complete_glb(output):
            raise WorkflowError('TripoSR 没有输出完整的 GLB。请查看 triposr.log。', 'triposr_failed')
        output.replace(directory / GLB_NAME)
    event(directory, 'geometry', 'TripoSR 白模已保存，准备按任务尺寸加工。', .88)


def tencent(settings, job, timeout=30):
    region = job['models'].get('tencent_region') or settings.tencent_region
    if not (settings.tencent_id and settings.tencent_key and region):
        raise WorkflowError('请配置腾讯云凭据及开通服务的地域。')
    try:
        from tencentcloud.common.credential import Credential
        from tencentcloud.common.profile.client_profile import ClientProfile
        from tencentcloud.common.profile.http_profile import HttpProfile
        from tencentcloud.ai3d.v20250513 import ai3d_client, models
    except ImportError:
        raise WorkflowError('请先安装腾讯 ai3d Python SDK。') from None
    endpoint = 'ai3d.tencentcloudapi.com'
    proxies = getproxies()
    http = urlsplit(proxies.get('http', ''))
    https = urlsplit(proxies.get('https', ''))
    # A shared loopback proxy can use plain HTTP CONNECT while the provider stays on TLS.
    same_local_proxy = (http.scheme == 'http' and https.scheme == 'https' and http.netloc == https.netloc
                        and http.hostname in ('localhost', '127.0.0.1', '::1') and http.username is None)
    proxy = proxies['http'] if same_local_proxy and not proxy_bypass(endpoint) else None
    profile = ClientProfile(httpProfile=HttpProfile(endpoint=endpoint, reqTimeout=timeout, proxy=proxy))
    client = ai3d_client.Ai3dClient(Credential(settings.tencent_id, settings.tencent_key), region, profile)
    return client, models, region


def tencent_submission_failure(details, code=None, request_id=None, message=None):
    attempt = details['tencent_attempt']
    code = code.strip() if isinstance(code, str) else ''
    request_id = request_id.strip() if isinstance(request_id, str) else ''
    billing_error = 'ResourceUnavailable.NotExist'
    billing_message = '计费状态未知，请确认是否已在控制台开通服务。'
    if message == billing_message:
        code = billing_error
    if re.fullmatch(r'[A-Za-z][A-Za-z0-9.]{0,95}', code):
        attempt['error_code'] = code
    if re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', request_id):
        attempt['request_id'] = request_id
    if code in (billing_error, 'ResourceInsufficient') and 'request_id' in attempt:
        attempt['status'] = 'rejected'
        details.setdefault('tencent_prior_attempts', []).append(details.pop('tencent_attempt'))
        details.pop('paid_confirmation_required', None)
        if code == 'ResourceInsufficient':
            reason = '请在腾讯控制台核对调用额度和服务资源。'
            if isinstance(message, str) and message.startswith('资源包积分已用尽'):
                reason = '腾讯混元原接口的资源包积分已用尽。'
            return WorkflowError('腾讯混元已拒绝提交（ResourceInsufficient）。' + reason, 'tencent_resource_insufficient')
        return WorkflowError('腾讯混元已拒绝提交（{}）。请在腾讯控制台确认已开通混元生 3D 服务及计费资格。'.format(code),
                             'tencent_billing_unavailable')
    details['paid_confirmation_required'] = True
    identifiers = [attempt[name] for name in ('error_code', 'request_id') if attempt.get(name)]
    suffix = '（{}）'.format(' / '.join(identifiers)) if identifiers else ''
    return WorkflowError('腾讯提交结果未知{}。可能已经计费，重新提交前需要确认。'.format(suffix),
                         'tencent_submit_unknown')


def cloud_geometry(settings, job, directory, details, persist):
    client, models, region = tencent(settings, job)
    attempt = details.get('tencent_attempt')
    if attempt is None:
        views = job['request']['source_views']
        images = {view: image_data(directory / path) for view, path in views.items()}
        if sum(map(len, images.values())) > 8_000_000:
            raise WorkflowError('腾讯参考图编码后合计不得超过 8 MB。')
        payload = {'Model': job['models']['tencent_model'], 'GenerateType': 'Geometry',
                   'FaceCount': job['models']['face_count'], 'ImageBase64': images.pop('front')}
        if images:
            payload['MultiViewImages'] = [{'ViewType': view, 'ViewImageBase64': data} for view, data in images.items()]
        request = models.SubmitHunyuanTo3DProJobRequest()
        request.from_json_string(json.dumps(payload))
        attempt = {'started_at': timestamp(), 'region': region}
        details['tencent_attempt'] = attempt
        persist()
        try:
            reply = client.SubmitHunyuanTo3DProJob(request)
        except Exception as error:
            failure = tencent_submission_failure(details, getattr(error, 'code', None),
                                                 getattr(error, 'requestId', None), getattr(error, 'message', None))
            persist()
            raise failure from None
        attempt.update(job_id=reply.JobId, request_id=reply.RequestId)
        persist()
    job_id = attempt.get('job_id')
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(attempt['started_at'])).total_seconds()
    if not job_id or age >= 24 * 3600:
        details['paid_confirmation_required'] = True
        persist()
        raise WorkflowError('腾讯提交结果未知或任务编号已过期。重新生成可能产生费用。')
    if region != attempt['region']:
        raise WorkflowError('请使用原任务的腾讯地域 {} 续查。'.format(attempt['region']))
    request = models.QueryHunyuanTo3DProJobRequest()
    request.JobId = job_id
    for _ in range(120):
        try:
            reply = client.QueryHunyuanTo3DProJob(request)
        except Exception:
            raise WorkflowError('腾讯查询失败。恢复任务时继续查询原编号。') from None
        if reply.Status == 'DONE':
            attempt.update(credits=reply.ResultCreditConsumed, credit_details=reply.ResultCreditDetails)
            persist()
            file = next((file for file in reply.ResultFile3Ds or [] if str(file.Type).upper() == 'GLB'), None)
            if file is None or urlsplit(file.Url).scheme != 'https':
                raise WorkflowError('腾讯未提供有效的 GLB 下载地址。')
            save_glb(directory / GLB_NAME, fetch(file.Url, limit=256 * 1024 * 1024, timeout=120))
            return
        if reply.Status == 'FAIL':
            details['paid_confirmation_required'] = True
            attempt['error_code'] = reply.ErrorCode
            persist()
            raise WorkflowError('腾讯几何任务失败。重新生成可能产生费用。')
        time.sleep(5)
    raise WorkflowError('腾讯任务仍在等待或运行。恢复时继续查询原编号。')


def tokenhub_request(settings, route, payload=None, timeout=30):
    if not settings.tokenhub_key:
        raise WorkflowError('请在设置中填写 TokenHub API Key。', 'tokenhub_key_missing')
    return json_api(TOKENHUB_URL + route, payload, headers={'Authorization': 'Bearer ' + settings.tokenhub_key},
                    timeout=timeout)


def tokenhub_failure_details(reply, api_key):
    error = reply.get('error')
    if not isinstance(error, dict):
        error = {}
    fields = (('code', error.get('code'), 100), ('message', error.get('message'), 300),
              ('query_request_id', reply.get('request_id'), 100))
    diagnostics = {}
    for name, value, limit in fields:
        if isinstance(value, str) and value.strip():
            if api_key:
                value = value.replace(api_key, '[已隐藏]')
            diagnostics[name] = ' '.join(value.split())[:limit]
    code = '（{}）'.format(diagnostics['code']) if 'code' in diagnostics else ''
    reason = '腾讯返回「{}」。'.format(diagnostics['message']) if 'message' in diagnostics else ''
    return diagnostics, 'TokenHub 几何任务失败{}。{}重新生成可能产生费用。'.format(code, reason)


def tokenhub_geometry(settings, job, directory, details, persist):
    if not settings.tokenhub_key:
        raise WorkflowError('请在设置中填写 TokenHub API Key。', 'tokenhub_key_missing')
    model = job['models']['tokenhub_model']
    attempt = details.get('tokenhub_attempt')
    if attempt is None:
        image = image_data(directory / job['request']['source_views']['front'])
        payload = {'model': model, 'generate_type': 'Geometry', 'face_count': job['models']['face_count'],
                   'image_base64': image}
        if job['request'].get('cloud_model') == TOKENHUB_MULTIVIEW:
            try:
                views = parse_cloud_views(json.loads((directory / CLOUD_VIEWS_FILE).read_text(encoding='utf-8')))
                if list(views) != job['request']['cloud_views']:
                    raise ValueError
            except (OSError, KeyError, ValueError):
                raise WorkflowError('多视角图片地址无法读取，请检查输入或新建任务。', 'invalid_cloud_views') from None
            payload['multi_view_images'] = [{'view_type': view, 'view_image_url': url}
                                            for view, url in views.items()]
            event(directory, 'geometry', '向 TokenHub 提交正面图和 {} 个侧背面地址。'.format(len(views)))
        attempt = {'started_at': timestamp()}
        details['tokenhub_attempt'] = attempt
        persist()
        try:
            reply = tokenhub_request(settings, '/api/3d/submit', payload, timeout=60)
        except EndpointHTTPError as error:
            if error.status in (400, 401, 402, 403, 404, 413, 422, 429):
                attempt.update(status='rejected', http_status=error.status)
                details.setdefault('tokenhub_prior_attempts', []).append(details.pop('tokenhub_attempt'))
                persist()
                explanations = {
                    401: '请检查 TokenHub API Key 和开通地域。',
                    402: '请在 TokenHub 开通 HY‑3D 并检查可用额度。',
                    403: '请检查 API Key 的 HY‑3D 访问权限。',
                    429: '请检查 TokenHub 的限额及并发占用。',
                }
                reason = explanations.get(error.status, '请检查请求参数和模型服务状态。')
                raise WorkflowError('TokenHub 拒绝提交（HTTP {}）。{}'.format(error.status, reason),
                                    'tokenhub_submit_rejected') from None
        except WorkflowError:
            pass  # The job could have been accepted before its response was interrupted.
        else:
            job_id = reply.get('id')
            if isinstance(job_id, str) and job_id.strip():
                attempt.update(job_id=job_id, request_id=reply.get('request_id'))
    job_id = attempt.get('job_id')
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(attempt['started_at'])).total_seconds()
    if not job_id or age >= 24 * 3600:
        details['paid_confirmation_required'] = True
        persist()
        raise WorkflowError('TokenHub 提交结果未知或任务已过查询期限。重新提交可能产生费用。',
                            'tokenhub_submit_unknown')
    persist()
    for _ in range(120):
        reply = tokenhub_request(settings, '/api/3d/query', {'model': model, 'id': job_id}, timeout=15)
        status = reply.get('status')
        if status == 'completed':
            files = reply.get('data')
            path = next((file.get('url') for file in files if isinstance(file, dict)
                         and str(file.get('type')).lower() == 'glb'), None) if isinstance(files, list) else None
            if not isinstance(path, str) or urlsplit(path).scheme != 'https':
                raise WorkflowError('TokenHub 未提供有效的 GLB 下载地址。')
            save_glb(directory / GLB_NAME, fetch(path, limit=256 * 1024 * 1024, timeout=120))
            return
        if status == 'failed':
            diagnostics, message = tokenhub_failure_details(reply, settings.tokenhub_key)
            attempt['failure'] = diagnostics
            details['paid_confirmation_required'] = True
            persist()
            raise WorkflowError(message, 'tokenhub_generation_failed')
        if status not in ('queued', 'in_progress'):
            raise WorkflowError('TokenHub 返回了未知任务状态。恢复时继续查询原编号。')
        time.sleep(5)
    raise WorkflowError('TokenHub 任务仍在等待或运行。恢复时继续查询原编号。')


def meshy_request(settings, route, payload=None, timeout=30):
    if not settings.meshy_key:
        raise WorkflowError('请在设置中填写 Meshy API Key。', 'meshy_key_missing')
    return json_api(MESHY_URL + route, payload, headers={'Authorization': 'Bearer ' + settings.meshy_key},
                    timeout=timeout)


def meshy_geometry(settings, job, directory, details, persist):
    if not settings.meshy_key:
        raise WorkflowError('请在设置中填写 Meshy API Key。', 'meshy_key_missing')
    attempt = details.get('meshy_attempt')
    if attempt is None:
        sources = job['request']['source_views']
        images = []
        for view in VIEWS:  # Meshy assigns the first image to the front view.
            if view in sources:
                path = directory / sources[view]
                mime = 'png' if path.suffix == '.png' else 'jpeg'
                images.append('data:image/{};base64,{}'.format(mime, image_data(path)))
        payload = {'ai_model': job['models']['meshy_model'], 'geometry_resolution': job['models']['meshy_resolution'],
                   'image_urls': images, 'should_texture': False, 'should_remesh': False, 'target_formats': ['glb']}
        attempt = {'started_at': timestamp()}
        details['meshy_attempt'] = attempt
        persist()
        event(directory, 'geometry', '向 Meshy 提交 {} 张参考图，生成 Ultra 2K 白模。'.format(len(images)), .08)
        try:
            reply = meshy_request(settings, MESHY_MULTI_IMAGE, payload, timeout=90)
        except EndpointHTTPError as error:
            if error.status in (400, 401, 402, 403, 404, 413, 415, 422, 429):
                attempt.update(status='rejected', http_status=error.status)
                details.setdefault('meshy_prior_attempts', []).append(details.pop('meshy_attempt'))
                persist()
                reason = {401: '请检查 API Key。', 402: '请检查 Meshy API 额度和套餐。',
                          403: '请检查 API 权限和访问设置。', 429: '请等待并发释放后恢复。'}
                raise WorkflowError('Meshy 拒绝提交（HTTP {}）。{}'.format(
                    error.status, reason.get(error.status, '请检查输入图片和接口权限。')),
                    'meshy_submit_rejected') from None
        except WorkflowError:
            pass  # A transport error may arrive after Meshy accepts the paid request.
        else:
            task_id = reply.get('result')
            if (isinstance(task_id, str) and 1 <= len(task_id) <= 128 and task_id not in ('.', '..')
                    and not any(ord(character) <= 32 for character in task_id)):
                attempt['job_id'] = task_id
                persist()
    task_id = attempt.get('job_id')
    if not task_id:
        details['paid_confirmation_required'] = True
        persist()
        raise WorkflowError('Meshy 提交结果未知。重新提交可能产生费用。', 'meshy_submit_unknown')

    event(directory, 'geometry', '已取得 Meshy 任务编号，正在查询原任务。', .13)
    progress = -1
    for _ in range(180):
        try:
            reply = meshy_request(settings, MESHY_MULTI_IMAGE + '/' + quote(task_id, safe=''), timeout=20)
        except EndpointHTTPError as error:
            if error.status in (404, 410):
                raise WorkflowError('Meshy 暂时查不到原任务。请核对 API Key 所属账号及任务保留期。',
                                    'meshy_task_missing') from None
            raise
        status = reply.get('status')
        if status == 'SUCCEEDED':
            files = reply.get('model_urls')
            url = files.get('glb') if isinstance(files, dict) else None
            address = urlsplit(url) if isinstance(url, str) else None
            if not address or address.scheme != 'https' or not address.hostname or address.username is not None:
                raise WorkflowError('Meshy 尚未提供有效的 GLB 地址。恢复时继续查询原任务。', 'meshy_result_missing')
            event(directory, 'geometry', 'Meshy 网格已生成，正在下载 GLB。', .93)
            save_glb(directory / GLB_NAME, fetch(url, limit=256 * 1024 * 1024, timeout=120))
            credits = reply.get('consumed_credits')
            if type(credits) in (int, float) and 0 <= credits < 1_000_000:
                attempt['credits'] = credits
            attempt['status'] = status
            persist()
            return
        if status in ('FAILED', 'CANCELED'):
            attempt['status'] = status
            details['paid_confirmation_required'] = True
            persist()
            label = '生成失败' if status == 'FAILED' else '任务已取消'
            raise WorkflowError('Meshy {}。重新生成可能产生费用。'.format(label), 'meshy_generation_failed')
        if status not in ('PENDING', 'IN_PROGRESS'):
            raise WorkflowError('Meshy 返回未知状态。恢复时继续查询原任务。', 'meshy_status_unknown')
        percent = reply.get('progress')
        if type(percent) in (int, float) and 0 <= percent <= 100 and percent > progress:
            progress = percent
            event(directory, 'geometry', 'Meshy 生成进度 {:.0f}%。'.format(progress), .13 + .73 * progress / 100)
        time.sleep(5)
    raise WorkflowError('Meshy 原任务仍在运行。恢复时继续查询同一编号。', 'meshy_query_timeout')


def tripo_headers(settings):
    if not settings.tripo_key:
        raise WorkflowError('请在设置中填写 Tripo 中国站 API Key。', 'tripo_key_missing')
    return {'Authorization': 'Bearer ' + settings.tripo_key}


def tripo_data(reply):
    code = reply.get('code') if isinstance(reply, dict) else None
    if type(code) is int:
        if code == 0 and isinstance(reply.get('data'), dict):
            return reply['data']
        reason = {
            2: '请核对中国站 API Key。', 1002: '请核对中国站 API Key。',
            1003: '请检查请求格式。', 1004: '请检查参考图和模型参数。',
            1007: '请求过于频繁，请稍后恢复。', 2000: '并发已满，请稍后恢复。',
            2001: '请核对原任务编号和 API Key 所属账号。',
            2002: '当前模型不支持此任务类型。', 2003: '参考图为空。',
            2004: '参考图格式不受支持。', 2008: '参考图未通过服务方内容审核。',
            2010: 'API 积分不足，请在 Tripo 中国站充值。',
            2015: '当前模型版本不可用。', 4001: '接口地址不可用。',
        }.get(code)
        if reason:
            raise WorkflowError('Tripo 拒绝请求（{}）。{}'.format(code, reason), 'tripo_request_rejected')
    raise WorkflowError('Tripo 未返回可用的响应。', 'tripo_response_invalid')


def tripo_request(settings, route, payload=None, timeout=30):
    return tripo_data(json_api(TRIPO_URL + route, payload, headers=tripo_headers(settings), timeout=timeout))


def tripo_upload(settings, path):
    content, mime = file_form(path, 'file', 'image/png' if path.suffix == '.png' else 'image/jpeg')
    reply = fetch(TRIPO_URL + '/files', content, {**tripo_headers(settings), 'Content-Type': mime}, timeout=90)
    try:
        data = tripo_data(json.loads(reply))
    except (ValueError, UnicodeError):
        raise WorkflowError('Tripo 未返回有效的上传响应。', 'tripo_upload_invalid') from None
    token = data.get('file_token')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,512}', token):
        raise WorkflowError('Tripo 未返回有效的参考图编号，请恢复任务重试上传。', 'tripo_upload_invalid')
    return token


def tripo_geometry(settings, job, directory, details, persist):
    tripo_headers(settings)
    attempt = details.get('tripo_attempt')
    if attempt is None:
        sources = job['request']['source_views']
        tokens = {}
        for view in VIEWS:
            if view in sources:
                event(directory, 'geometry', '正在上传 {} 参考图至 Tripo。'.format(
                    {'front': '正面', 'left': '左侧', 'back': '背面', 'right': '右侧'}[view]),
                    .02 + .08 * len(tokens) / len(sources))
                tokens[view] = tripo_upload(settings, directory / sources[view])
        payload = {'model': job['models']['tripo_model'], 'geometry_quality': 'detailed',
                   'texture': False, 'pbr': False, 'export_uv': False}
        if len(tokens) > 1:
            route = '/generation/multiview-to-model'
            payload['inputs'] = [{view: token} for view, token in tokens.items()]
        else:
            route = '/generation/image-to-model'
            payload['input'] = tokens['front']

        attempt = {'started_at': timestamp()}
        details['tripo_attempt'] = attempt
        persist()
        event(directory, 'geometry', '已上传参考图，正在提交 Tripo 高精度白模任务。', .10)
        rejected = None
        try:
            reply = tripo_request(settings, route, payload, timeout=90)
        except EndpointHTTPError as error:
            if error.status in (400, 401, 402, 403, 404, 413, 415, 422, 429):
                reason = {401: '请核对中国站 API Key。', 402: '请检查 API 积分余额。',
                          403: '请检查 API 权限和积分余额。', 429: '请等待并发释放后恢复。'}
                rejected = 'Tripo 拒绝提交（HTTP {}）。{}'.format(
                    error.status, reason.get(error.status, '请检查输入图片和模型参数。'))
        except WorkflowError as error:
            if error.code == 'tripo_request_rejected':
                rejected = str(error)
        else:
            task_id = reply.get('task_id')
            if isinstance(task_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task_id):
                attempt['job_id'] = task_id
                persist()
        if rejected:
            attempt['status'] = 'rejected'
            details.setdefault('tripo_prior_attempts', []).append(details.pop('tripo_attempt'))
            persist()
            raise WorkflowError(rejected, 'tripo_submit_rejected')
    task_id = attempt.get('job_id')
    if not task_id:
        details['paid_confirmation_required'] = True
        persist()
        raise WorkflowError('Tripo 提交结果未知。重新提交可能产生费用。', 'tripo_submit_unknown')

    event(directory, 'geometry', '正在查询 Tripo 原任务。', .13)
    progress = -1
    for _ in range(180):
        reply = tripo_request(settings, '/tasks/' + quote(task_id, safe=''), timeout=20)
        status = reply.get('status')
        if status == 'success':
            output = reply.get('output')
            url = output.get('model_url') if isinstance(output, dict) else None
            try:
                address = urlsplit(url) if isinstance(url, str) else None
            except ValueError:
                address = None
            if not address or address.scheme != 'https' or not address.hostname or address.username is not None:
                raise WorkflowError('Tripo 尚未提供有效的 GLB 地址。恢复时继续查询原任务。', 'tripo_result_missing')
            credits = reply.get('credits_consumed')
            if type(credits) in (int, float) and 0 <= credits < 1_000_000:
                attempt['credits'] = credits
            attempt['status'] = status
            persist()
            event(directory, 'geometry', 'Tripo 白模已生成，正在下载 GLB。', .93)
            save_glb(directory / GLB_NAME, fetch(url, limit=256 * 1024 * 1024, timeout=120))
            return
        if status in ('failed', 'cancelled', 'banned', 'expired'):
            attempt['status'] = status
            details['paid_confirmation_required'] = True
            code = reply.get('error_code')
            code_note = '（错误码 {}）'.format(code) if type(code) is int else ''
            persist()
            raise WorkflowError('Tripo 生成已停止{}。重新生成可能产生费用。'.format(code_note),
                                'tripo_generation_failed')
        if status not in ('queued', 'running'):
            raise WorkflowError('Tripo 返回未知状态。恢复时继续查询原任务。', 'tripo_status_unknown')
        reported = reply.get('progress')
        if type(reported) in (int, float) and progress < reported <= 100:
            progress = max(0, reported)
            event(directory, 'geometry', 'Tripo 生成进度 {:.0f}%。'.format(progress), .13 + .73 * progress / 100)
        time.sleep(5)
    raise WorkflowError('Tripo 原任务仍在运行。恢复时继续查询同一编号。', 'tripo_query_timeout')


def tool_environment():
    return {name: value for name, value in os.environ.items() if name not in (
        'DASHSCOPE_API_KEY', 'TENCENTCLOUD_SECRET_ID', 'TENCENTCLOUD_SECRET_KEY', 'TOKENHUB_API_KEY',
        'MESHY_API_KEY', 'TRIPO_API_KEY')}


def run_tool(command, directory, timeout, source):
    env = tool_environment()
    env['FABLE_RUN_DIR'] = str(source)
    env['FABLE_OUTPUT_DIR'] = str(directory)
    try:
        subprocess.run(command, cwd=str(directory), check=True, capture_output=True, timeout=timeout,
                       env=env, stdin=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError:
        raise WorkflowError('建模软件无法启动，请检查可执行文件与运行环境。', 'tool_not_executable') from None
    except subprocess.SubprocessError:
        raise WorkflowError('建模软件未能完成导出，请确认软件版本和输入文件。', 'export_failed') from None


class GpuSample:
    def __init__(self):
        self.stop = Event()
        self.peak = None
        self.command = shutil.which('nvidia-smi')
        self.thread = Thread(target=self.sample, daemon=True)

    def sample(self):
        while not self.stop.is_set():
            try:
                result = subprocess.run([self.command, '--query-gpu=memory.used', '--format=csv,noheader,nounits'],
                                        check=True, capture_output=True, text=True, timeout=3)
                used = max(int(value) for value in result.stdout.splitlines())
                self.peak = max(self.peak or 0, used)
            except (ValueError, OSError, subprocess.SubprocessError):
                return
            self.stop.wait(1)

    def __enter__(self):
        if self.command:
            self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        if self.command:
            self.thread.join(timeout=4)


def freecad_command(executable):
    path = Path(executable)
    macro = str(WORKERS / 'dimension.FCMacro')
    python = path.with_name('python.exe')
    if not (file_size(python) and file_size(path.with_name('FreeCAD.pyd'))):
        return [executable, macro]
    bootstrap = ('import os, runpy, sys\n'
                 'binary, macro = sys.argv[1:]\n'
                 'config = os.environ["FABLE_OUTPUT_DIR"]\n'
                 'for key in ("FREECAD_USER_HOME", "FREECAD_USER_DATA", "FREECAD_USER_TEMP"):\n'
                 '    os.environ[key] = config\n'
                 'os.environ["PATH"] = binary + os.pathsep + os.environ.get("PATH", "")\n'
                 'sys.path.insert(0, binary)\n'
                 'with os.add_dll_directory(binary):\n'
                 '    runpy.run_path(macro)\n')
    return [str(python.resolve()), '-I', '-X', 'utf8', '-c', bootstrap, str(path.resolve().parent), macro]


def export_outputs(settings, job, directory):
    if job['request']['kind'] == 'dimension':
        if not settings.freecad:
            raise WorkflowError('请配置 FreeCAD 可执行文件。', 'tool_not_configured')
        command = freecad_command(settings.freecad)
        timeout = 240
    else:
        if not settings.blender:
            raise WorkflowError('已保存 GLB。请配置 Blender 4.3+ 后恢复任务。', 'tool_not_configured')
        command = [settings.blender, '--background', '--factory-startup', '--python-exit-code', '1',
                   '--python', str(WORKERS / 'blender.py'), '--', str(directory)]
        timeout = 600
    with TemporaryDirectory(prefix='.export-', dir=str(directory)) as staging:
        output = Path(staging)
        run_tool(command, output, timeout, directory)
        try:
            publish_outputs(directory, output, job)
        except ValueError as error:
            raise WorkflowError(str(error), 'export_incomplete') from None


ASSET_STAGES = STAGES[2:]
MAX_RECOVERY_ATTEMPTS = 3
RETRIABLE_FAILURES = {
    'endpoint_unreachable', 'endpoint_http_error', 'transfer_interrupted', 'invalid_asset_plan',
    'geometry_no_output', 'geometry_timeout', 'export_failed', 'export_incomplete',
    'asset_checkpoint_missing', 'invalid_geometry_file', 'workflow_error',
}
RECOVERY_ACTIONS = {'resume': '从失败步骤续跑', 'voxel_fine': '以 384 格重建曲面并重新绑定',
                    'voxel_medium': '以 256 格重建曲面并重新绑定', 'voxel_dense': '以 512 格重建曲面并重新绑定'}


def generate_cad_source(settings, directory):
    geometry = directory / '.pipeline' / 'cad'
    names = ('part.FCStd', 'part.step', 'part.stl')
    if all(file_size(geometry / name) for name in names):
        return
    if not settings.freecad:
        raise WorkflowError('请先配置 FreeCAD 可执行文件。', 'tool_not_configured')
    geometry.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.cad-', dir=str(geometry)) as staging:
        staging = Path(staging)
        run_tool(freecad_command(settings.freecad), staging, 240, directory)
        if not all(file_size(staging / name) for name in names):
            raise WorkflowError('FreeCAD 未生成完整的尺寸件几何。', 'geometry_incomplete')
        for name in names:
            (staging / name).replace(geometry / name)


def production_stage(settings, job, directory, step):
    pipeline = directory / '.pipeline'
    pipeline.mkdir(exist_ok=True)
    report = pipeline / (step + '.json')
    checkpoint = pipeline / (step + '.blend')
    precision = is_precision(job['request'])
    printing = precision and job['request'].get('delivery') == 'print'
    has_texture = step == 'texture' or (step == 'prepare' and precision and not printing)
    source = None
    if precision and step != 'output':
        source = {'geometry': directory / GLB_NAME, 'refine': pipeline / 'refinement.json',
                  'repair': pipeline / 'refine.blend', 'review': pipeline / 'repair.blend',
                  'prepare': pipeline / 'review.blend'}[step]
    source_hash = file_digest(source) if source and file_size(source) else None
    if (step != 'output' and file_size(report) and file_size(checkpoint)
            and (not has_texture or file_size(pipeline / 'texture.png'))):
        cached = json.loads(report.read_text(encoding='utf-8'))
        if not precision or (cached.get('source_sha256') == source_hash
                             and cached.get('checkpoint_sha256') == file_digest(checkpoint)
                             and (not has_texture or cached.get('texture_sha256') == file_digest(pipeline / 'texture.png'))):
            return cached
    if not settings.blender:
        raise WorkflowError('请先配置 Blender 可执行文件。', 'tool_not_configured')
    attempt_file = None
    attempt = None
    if step == 'repair':
        active = next((attempt for attempt in reversed(job['details'].get('recovery', []))
                       if attempt['action'].startswith('voxel_')), None)
        if active:
            write_json(pipeline / 'recovery.json', active)
        else:
            (pipeline / 'recovery.json').unlink(missing_ok=True)
        source = pipeline / ('refine.blend' if precision else 'rigging.blend')
        attempt = {'number': active['number'] if active else 0, 'action': active['action'] if active else 'cleanup',
                   'input_sha256': file_digest(source) if file_size(source) else None}
        attempt_file = pipeline / 'repair-attempts.json'
        attempts = json.loads(attempt_file.read_text(encoding='utf-8')) if attempt_file.is_file() else []
        previous = next((item for item in attempts if item['attempt'] == attempt and item.get('failure')), None)
        if previous:
            failure = previous['failure']
            raise WorkflowError(failure['message'], failure['code'], failure.get('metrics'))
    command = [settings.blender, '--background', '--factory-startup', '--python-exit-code', '1',
               '--python', str(WORKERS / 'asset.py'), '--', step, str(directory)]
    with TemporaryDirectory(prefix='.' + step + '-', dir=str(pipeline)) as scratch:
        staging = Path(scratch)
        try:
            run_tool(command, staging, 1200 if precision else 600, directory)
        except WorkflowError:
            reason = staging / 'error.json'
            if file_size(reason):
                report_data = json.loads(reason.read_text(encoding='utf-8'))
                message = report_data.get('message')
                if isinstance(message, str):
                    if attempt_file and report_data.get('code') in ('asset_topology', 'asset_fidelity_failed', 'asset_quality_failed'):
                        write_json(attempt_file, attempts + [{'attempt': attempt, 'failure': report_data}])
                    raise WorkflowError(message, report_data.get('code', 'asset_quality_failed'),
                                        report_data.get('metrics')) from None
            raise
        record = json.loads((staging / 'stage.json').read_text(encoding='utf-8'))
        if step == 'output':
            if not complete_glb(staging / ('preview.glb' if printing else 'asset.glb')):
                raise WorkflowError('最终资产 GLB 不完整。', 'export_incomplete')
            if job['request']['kind'] == 'dimension':
                for name in ('part.FCStd', 'part.step'):
                    shutil.copyfile(pipeline / 'cad' / name, staging / name)
            publish_outputs(directory, staging, job)
        else:
            if not file_size(staging / 'checkpoint.blend'):
                raise WorkflowError('该阶段未保存 Blender 工作文件。', 'asset_checkpoint_missing')
            if has_texture:
                (staging / 'texture.png').replace(pipeline / 'texture.png')
            (staging / 'checkpoint.blend').replace(checkpoint)
            if precision:
                record.update(source_sha256=source_hash, checkpoint_sha256=file_digest(checkpoint))
                if has_texture:
                    record['texture_sha256'] = file_digest(pipeline / 'texture.png')
                write_json(report, record)
            else:
                (staging / 'stage.json').replace(report)
            if attempt_file:
                write_json(attempt_file, attempts + [{'attempt': attempt, 'passed': True}])
            if attempt_file or precision:
                for path_for in (preview_path, preview_model_path):
                    source = path_for(staging, step)
                    target = path_for(directory, step)
                    if file_size(source):
                        target.parent.mkdir(parents=True, exist_ok=True)
                        source.replace(target)
        return record


def plan_recovery(settings, job, directory, stage, error, persist):
    details = job['details']
    if details.get('paid_confirmation_required'):
        return False
    history = details.setdefault('recovery', [])
    if len(history) >= MAX_RECOVERY_ATTEMPTS:
        details['auto_recovery_exhausted'] = True
        event(directory, stage, '已执行 3 次自动修复，停止生产并保留最后一次失败记录。', level='error')
        return False
    if (error.code in ('asset_topology', 'asset_fidelity_failed') and stage == 'repair'
            and job['request']['kind'] == 'figurine' and error.metrics.get('closed_required', True)):
        tried = {entry['action'] for entry in history}
        order = ('voxel_dense', 'voxel_fine', 'voxel_medium') if is_precision(job['request']) else (
            'voxel_fine', 'voxel_medium', 'voxel_dense')
        options = [action for action in order if action not in tried]
    else:
        options = ['resume'] if error.code in RETRIABLE_FAILURES else []
    if not options:
        return False
    number = len(history) + 1
    descriptions = dict(RECOVERY_ACTIONS)
    event(directory, stage, 'Agent 正在规划第 {}/{} 次修复。'.format(number, MAX_RECOVERY_ATTEMPTS), 0, 'warning')
    summary_metrics = {key: error.metrics[key] for key in (
        'dimensions_mm', 'deviation_mm', 'boundary_edges', 'nonmanifold_edges', 'nonmanifold_vertices',
        'degenerate_faces', 'repair_method', 'voxel_mm', 'connectivity_changed') if key in error.metrics}
    context = {'stage': dict(stage_spec(job['request']))[stage], 'failure': str(error), 'metrics': summary_metrics,
               'previous': [item['action'] for item in history],
               'allowed_actions': {action: descriptions[action] for action in options}}
    prompt = ('为 3D 资产生产失败选择一项可执行动作。用简短中文给出原因。保持任务要求、尺寸、公差与参考图，'
              '不得选择清单以外的动作。输出 JSON 对象 action 和 summary。\n' + json.dumps(context, ensure_ascii=False))
    schema = {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': options},
              'summary': {'type': 'string'}}, 'required': ['action', 'summary']}
    try:
        reply = json.loads(agent_reply(settings, job, prompt, schema, directory))
        action, summary = reply['action'], reply['summary']
        if action not in options or not isinstance(summary, str) or not summary.strip():
            raise ValueError
        source = 'agent'
    except (WorkflowError, KeyError, TypeError, ValueError):
        action, summary, source = options[0], '规划服务暂不可用，执行预设修复方案。', 'fallback'
    history.append({'number': number, 'stage': stage, 'code': error.code, 'metrics': summary_metrics,
                    'failure': str(error), 'action': action, 'summary': summary.strip()[:500], 'source': source})
    persist()
    event(directory, stage, '{} · {}'.format(descriptions[action], history[-1]['summary']), 0, 'warning')
    return True


def run_job(settings, store, job):
    job_id, task, details = job['id'], job['request'], job['details']
    directory = store.directory(job_id)
    stage = job['stage']
    asset = task.get('pipeline') == 'asset'
    stage_names = dict(stage_spec(task))
    precision = is_precision(task)
    if not compatible(task):
        store.update(job_id, 'blocked', stage, details, INCOMPATIBLE)
        return
    if task['mode'] not in SUPPORTED_MODES:
        raise ValueError('任务模式不受支持。')
    finish_status, finish_stage = ('completed', 'output') if asset else ('awaiting_slice', 'slice')
    results = details.setdefault('stage_results', {}) if asset else None

    def persist():
        store.update(job_id, 'running', stage, details)

    def enter(next_stage):
        nonlocal stage
        stage = next_stage
        persist()
        if asset and stage not in results:
            event(directory, stage, '开始' + stage_names[stage] + '。', 0)

    def complete(result):
        first = stage not in results
        results[stage] = result
        persist()
        if first:
            event(directory, stage, stage_names[stage] + '完成。', 1)

    def execute():
        nonlocal stage
        if committed_outputs(directory, job):
            store.update(job_id, finish_status, finish_stage, details)
            return
        try:
            validate_snapshot(directory, job)
        except ValueError as error:
            raise WorkflowError(str(error), 'invalid_task_snapshot') from None
        if not file_size(directory / 'plan.json'):
            enter('plan')
            plan(settings, job, directory)
        if asset and 'plan' not in results:
            stage = 'plan'
            complete({'artifact': 'plan.json'})
        if precision:
            from .precision import run_precision
            run_precision(settings, job, directory, enter, complete, persist)
            store.update(job_id, finish_status, finish_stage, details)
            return
        if asset and task['kind'] == 'dimension':
            enter('geometry')
            generate_cad_source(settings, directory)
        if task['kind'] == 'figurine' and not complete_glb(directory / GLB_NAME):
            enter('geometry')
            if task['mode'] == 'local':
                started = time.monotonic()
                with GpuSample() as sample:
                    local_model = job['models'].get('local_model')
                    if local_model == LOCAL_TRIPOSR:
                        triposr_geometry(settings, job, directory)
                    elif local_model == LOCAL_TRIPOSG:
                        triposg_geometry(settings, job, directory)
                    else:
                        local_geometry(settings, job, directory, details, persist)
                details.update(geometry_seconds=round(time.monotonic() - started, 1), peak_gpu_mib=sample.peak)
            elif 'tokenhub_model' in job['models']:
                tokenhub_geometry(settings, job, directory, details, persist)
            elif 'meshy_model' in job['models']:
                meshy_geometry(settings, job, directory, details, persist)
            elif 'tripo_model' in job['models']:
                tripo_geometry(settings, job, directory, details, persist)
            else:
                cloud_geometry(settings, job, directory, details, persist)
        if asset:
            if 'geometry' not in results:
                stage = 'geometry'
                if task['kind'] == 'dimension':
                    source = 'FreeCAD'
                else:
                    source = job['models']['geometry']
                pipeline = directory / '.pipeline'
                pipeline.mkdir(exist_ok=True)
                raw = directory / (GLB_NAME if task['kind'] == 'figurine' else '.pipeline/cad/part.stl')
                graph = directory / 'workflow-api.json'
                if task['kind'] == 'dimension':
                    views = []
                elif task['mode'] == 'local' or job['models'].keys() & FILE_MODEL_FIELDS:
                    views = list(task['source_views'])
                else:
                    views = ['front', *(task.get('cloud_views') or ())]
                provenance = {'schema_version': 1, 'source': source,
                              'model': job['models'].get('local_model'), 'mode': task['mode'], 'used_views': views,
                              'asset': {'path': raw.relative_to(directory).as_posix(), 'sha256': file_digest(raw)}
                              if file_size(raw) else None, **details.get('geometry_source', {})}
                if file_size(graph):
                    provenance['workflow'] = {'path': graph.name, 'sha256': file_digest(graph)}
                write_json(pipeline / 'geometry-source.json', provenance)
                complete({'source': source})
            for step in ASSET_STAGES:
                enter(step)
                if step in results and step != 'output':
                    production_stage(settings, job, directory, step)
                    continue
                complete(production_stage(settings, job, directory, step))
            store.update(job_id, finish_status, finish_stage, details)
            return
        stage = 'geometry' if task['kind'] == 'dimension' else 'postprocess'
        persist()
        export_outputs(settings, job, directory)
        store.update(job_id, 'awaiting_slice', 'slice', details)
    while True:
        status = 'blocked'
        try:
            execute()
            return
        except WorkflowError as failure:
            error = failure
        except Exception:
            status = 'failed'
            error = WorkflowError('此阶段未能完成。请检查配置和输入文件后重试。', 'workflow_error')
        if asset and stage in stage_names:
            event(directory, stage, str(error), level='error')
            if plan_recovery(settings, job, directory, stage, error, persist):
                continue
        details['failure_code'] = error.code
        store.update(job_id, status, stage, details, str(error))
        return
