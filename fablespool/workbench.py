"""Shared JSON operations for the browser and the Windows workbench."""

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .api_errors import ApiError
from .artifacts import FINAL_STATES, available_artifacts, complete_glb, required_outputs, validate_snapshot
from .diagnostics import diagnose
from .jobs import FILE_CLOUD_MODELS, FILE_MODEL_FIELDS, LOCAL_TRIPOSR, TOKENHUB_MULTIVIEW, parse_request
from .local_models import LocalModels
from .model_catalog import LOCAL_STANDARD, LOCAL_TURBO
from .progress import live_state, preview_model_path, preview_path
from .recipes import INCOMPATIBLE, PRECISION, STANDARD, compatible, is_precision, stage_list, stage_spec


JOB_PATH = re.compile(r'/api/jobs/([a-f0-9]{32})(?:/(retry|mark|clone|print|live|bundle|preview(?:-model)?/[a-z]+|artifacts/[^/]+))?')
JOB_OPERATION_PATH = re.compile(r'/api/job-operations/([a-f0-9]{32})')
CLOUD_SETTINGS_PATH = '/api/cloud-settings'
CLOUD_HISTORY_PATH = CLOUD_SETTINGS_PATH + '/history'
LOCAL_MODELS_PATH = '/api/local-models'
LOCAL_MODEL_ACTION = re.compile(LOCAL_MODELS_PATH + r'/([a-z0-9-]{1,32})/(download|pause|delete|probe|smoke)')


class RouteError(ApiError):
    def __init__(self, message, status, code='not_found'):
        super().__init__(message, code, status)


CLOUD_PROVIDERS = {
    'dashscope': {'label': '阿里云百炼'},
    'tokenhub': {'label': '腾讯 TokenHub', 'endpoint': 'https://tokenhub.tencentmaas.com/v1'},
    'tripo': {'label': 'Tripo', 'endpoint': 'https://openapi.tripo3d.com/v3'},
    'meshy': {'label': 'Meshy', 'endpoint': 'https://api.meshy.ai/openapi/v1'},
    'tencent': {'label': '腾讯混元', 'endpoint': 'ai3d.tencentcloudapi.com'},
}
CLOUD_OPTIONS = (
    {'id': 'hy-3d-3.0', 'provider': 'tokenhub', 'label': 'HY-3D 3.0 单图', 'max_views': 1},
    {'id': 'hy-3d-3.1', 'provider': 'tokenhub', 'label': 'HY-3D 3.1 单图', 'max_views': 1},
    {'id': TOKENHUB_MULTIVIEW, 'provider': 'tokenhub', 'label': 'HY-3D 3.1 原生多视角',
     'max_views': 4, 'side_urls': True},
    *({'id': model, 'provider': provider, 'label': 'Tripo H3.1 高精度白模' if provider == 'tripo' else 'Meshy 7.1 Ultra 2K',
       'max_views': 4, 'local_planning': True,
       'cost': '预计 40 Tripo 积分（约 ¥2.80）' if provider == 'tripo' else '预计 25 Meshy 积分'}
      for model, provider in FILE_CLOUD_MODELS.items()),
)


def mutation_operation(body, route):
    identifier = body.get('operation_id')
    if identifier is None:
        return None
    if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{32}', identifier):
        raise ApiError('任务操作编号无效。', 'invalid_operation_id')
    digest = hashlib.sha256()
    for part in json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(',', ':')).iterencode(body):
        digest.update(part.encode('utf-8'))
    return identifier, route, digest.hexdigest()


def summary_parameters(query):
    try:
        limit = int(query.get('limit', ['50'])[0])
        filter_name = query.get('filter', ['all'])[0]
        term = query.get('q', [''])[0].strip()
        raw_cursor = query.get('cursor', [''])[0]
        if not 1 <= limit <= 100 or len(term) > 120 or filter_name not in ('all', 'active', 'attention', 'done', 'printable'):
            raise ValueError
        cursor = None
        if raw_cursor:
            created, rowid = raw_cursor.rsplit('|', 1)
            rowid = int(rowid)
            if len(created) > 40 or not 0 < rowid < 2 ** 63:
                raise ValueError
            datetime.fromisoformat(created)
            cursor = created, rowid
        return limit, cursor, term, filter_name
    except (ValueError, OverflowError):
        raise ApiError('无效的任务列表查询条件。', 'invalid_query') from None


def job_actions(job, settings):
    actions = []
    request, models, details = job['request'], job['models'], job['details']
    migration = job.get('migration', {})
    held = migration.get('held')
    warnings = migration.get('warnings')
    failed = job['status'] in ('blocked', 'failed')
    if held and not warnings or failed and not held:
        paid = bool(details.get('paid_confirmation_required'))
        actions.append({'id': 'retry', 'confirmation': 'paid' if paid else 'import' if held else None})
    if warnings:
        return actions
    if failed and not held and request.get('pipeline') == 'asset' and request['mode'] == 'local' and (
            models.get('local_model') in (LOCAL_STANDARD, LOCAL_TURBO)):
        actions.append({'id': 'clone_local'})
    sources = request.get('source_views', {})
    views = request.get('cloud_views') or ()
    if failed and job['stage'] == 'geometry' and request['mode'] == 'cloud_api' and request['kind'] == 'figurine' and (
            settings.tokenhub_key and not models.get('tokenhub_model') and not models.keys() & FILE_MODEL_FIELDS
            and set(sources) == {'front'}):
        actions.append({'id': 'clone_tokenhub'})
    if request.get('pipeline') == 'asset' and request['kind'] == 'figurine' and 'front' in sources and set(views) <= sources.keys():
        for model, provider in FILE_CLOUD_MODELS.items():
            if getattr(settings, provider + '_key') and not models.get(provider + '_model'):
                actions.append({'id': 'clone_compare', 'model': model})
    actions.append({'id': 'clone_other'})
    return actions


def quality_report(job, directory):
    results = job['details'].get('stage_results', {})
    geometry = results.get('geometry', {})
    references = results.get('references', {})
    refine = results.get('refine', {})
    repair = results.get('repair', {})
    candidates = {name: {key: item.get(key) for key in ('score', 'mean_iou', 'silhouette_iou', 'components', 'error')}
                  for name, item in geometry.get('candidate_scores', {}).items()}
    files = {}
    if 'quality.json' in job['artifacts']:
        try:
            report = directory / 'quality.json'
            if report.stat().st_size <= 4 * 1024 * 1024:
                value = json.loads(report.read_text(encoding='utf-8'))
                files = value.get('delivery', {}).get('files', {})
                repair = value.get('repair', repair)
                refine = value.get('refine', refine)
        except (OSError, AttributeError, ValueError, TypeError):
            pass
    return {
        'candidates': candidates, 'selected': geometry.get('selected'),
        'border_views': [view for view, info in references.get('views', {}).items() if info.get('touches_border')],
        'refinement': {key: refine.get(key) for key in ('applied', 'reason')} if refine else None,
        'repair': {key: repair.get(key) for key in ('dimensions_mm', 'target_mm', 'deviation_mm', 'tolerance_mm',
                                                    'nonmanifold_edges', 'passed', 'bore')} if repair else None,
        'readback': {name: {key: item.get(key) for key in ('passed', 'dimensions_mm', 'deviation_mm', 'bore')}
                     for name, item in files.items()},
    }


def can_bundle(job, files):
    return (compatible(job['request']) and job['status'] in FINAL_STATES
            and all(name in files for name in required_outputs(job['request'])))


def job_asset(directory, job, action):
    if not compatible(job['request']):
        return None
    stages = dict(stage_spec(job['request'])[1:-1])
    if action.startswith('preview/') and action[8:] in stages:
        path = preview_path(directory, action[8:])
        return path if path.is_file() else None
    if action.startswith('preview-model/') and action[14:] in stages:
        path = preview_model_path(directory, action[14:])
        return path if complete_glb(path) else None
    if action.startswith('artifacts/'):
        name = action.split('/', 1)[1]
        if name in available_artifacts(directory, job):
            return directory / name
    return None


def cloud_geometry_provider(models):
    for provider in (*FILE_CLOUD_MODELS.values(), 'tokenhub', 'tencent'):
        if provider + '_model' in models:
            return provider
    return None


def check_confirmed_provider(body, provider):
    if 'confirmed_provider' in body and body['confirmed_provider'] != provider:
        raise ApiError('云端模型设置已更新，请核对发送内容和费用后重新确认。', 'settings_mismatch')


class Workbench:
    def __init__(self, store, settings, cloud=None):
        self.store = store
        self.settings = settings
        self.cloud = cloud
        self.local_models = LocalModels(store)

    def current_settings(self):
        return self.cloud.effective() if self.cloud else self.settings

    def view(self, job, *, related=False):
        directory = self.store.directory(job['id'])
        if not compatible(job['request']):
            return {**job, 'compatibility_error': INCOMPATIBLE, 'artifacts': [], 'bundle_available': False, 'workflow': [], 'actions': []}
        job['workflow'] = stage_list(stage_spec(job['request']))
        job['artifacts'] = available_artifacts(directory, job)
        job['bundle_available'] = can_bundle(job, job['artifacts'])
        if related:
            job['actions'] = job_actions(job, self.current_settings())
            job['precision_report'] = quality_report(job, directory)
            paired = self.store.related(job)
            if paired and compatible(paired['request']):
                job['paired'] = {key: paired[key] for key in ('id', 'request', 'models')}
                job['paired']['artifacts'] = available_artifacts(self.store.directory(paired['id']), paired)
        return job

    def request(self, path, body=None):
        if body is None:
            return self._request(path, body)
        with self.local_models.lock:
            return self._request(path, body)

    def _request(self, path, body):
        target = urlsplit(path)
        route = target.path
        match = JOB_PATH.fullmatch(route)
        store, cloud = self.store, self.cloud
        if body is None:
            operation = JOB_OPERATION_PATH.fullmatch(route)
            if operation:
                return {'job_id': store.operation(operation[1])}, 200
            if route == '/api/config':
                settings = self.current_settings()
                return {**settings.public(), 'cloud_catalog': {
                    'providers': CLOUD_PROVIDERS, 'models': CLOUD_OPTIONS,
                    'default_provider': 'tokenhub' if settings.tokenhub_key else 'tencent',
                    'default_model': settings.tokenhub_model if settings.tokenhub_key else settings.tencent_model,
                }, 'workflows': {'standard': stage_list(STANDARD), 'precision': stage_list(PRECISION)}}, 200
            if route == LOCAL_MODELS_PATH:
                return self.local_models.status(self.current_settings()), 200
            if route == CLOUD_SETTINGS_PATH and cloud:
                return cloud.public(), 200
            if route == CLOUD_HISTORY_PATH and cloud:
                return cloud.records(), 200
            if route == '/api/diagnostics':
                query = parse_qs(target.query, max_num_fields=8)
                return diagnose(self.current_settings(), query.get('mode', ['local'])[0],
                                query.get('kind', ['figurine'])[0], query.get('cloud_model', [None])[0],
                                query.get('local_model', [None])[0]), 200
            if route == '/api/jobs':
                query = parse_qs(target.query, max_num_fields=8)
                if query.get('view') == ['summary']:
                    items, cursor, active_count = store.page(*summary_parameters(query))
                    return {'items': items, 'next_cursor': '|'.join(map(str, cursor)) if cursor else None,
                            'active_count': active_count}, 200
                return [self.view(job) for job in store.list()], 200
            if match:
                job = store.get(match[1])
                if match[2] is None:
                    return self.view(job, related=True), 200
                if match[2] == 'live':
                    return live_state(store.directory(job['id']), job), 200
            raise RouteError('页面不存在。', 404)

        if not isinstance(body, dict):
            raise ValueError('请求应为一个 JSON 对象。')
        operation = mutation_operation(body, route) if route == '/api/jobs' or match and match[2] in ('retry', 'clone') else None
        previous = store.operation_result(operation)
        if previous:
            return self.view(store.get(previous)), 200 if match and match[2] == 'retry' else 201
        model_action = LOCAL_MODEL_ACTION.fullmatch(route)
        if model_action:
            identifier, action = model_action.groups()
            return self.local_models.request(self.current_settings(), identifier, action, body), 200
        detail_route = route == CLOUD_HISTORY_PATH + '/detail'
        cloud_route = detail_route or route in (CLOUD_SETTINGS_PATH, CLOUD_SETTINGS_PATH + '/test')
        if detail_route and cloud:
            record_id = body.get('id')
            if not isinstance(record_id, str) or not record_id or len(record_id) > 64:
                raise ValueError('请选择有效的保存记录。')
            record = cloud.record_detail(record_id)
            if record is None:
                raise RouteError('配置记录不存在。', 404)
            return record, 200
        if cloud_route and cloud:
            action = cloud.save if route == CLOUD_SETTINGS_PATH else cloud.probe
            return action(body.get('provider'), body.get('values')), 200
        if route == '/api/jobs':
            request, images = parse_request(body)
            current = self.current_settings()
            models = current.models(request['mode'], request['kind'], request.get('cloud_model'),
                                    local_model=request.get('local_model'))
            check_confirmed_provider(body, cloud_geometry_provider(models))
            local_model = models.get('local_model')
            if local_model:
                self.local_models.check_queue(current, local_model)
                request['local_model'] = local_model
            workflow = current.workflow(request['source_views'], local_model) if local_model and not is_precision(request) else None
            return self.view(store.create(request, models, images, workflow,
                                                   cloud_views=body.get('cloud_views'), operation=operation)), 201
        if match and match[2] in ('retry', 'mark', 'print', 'clone') and not compatible(store.get(match[1])['request']):
            raise RouteError(INCOMPATIBLE, 409, 'incompatible_task')
        if match and match[2] == 'retry':
            job = store.get(match[1])
            self.local_models.check_queue(self.current_settings(), job['models'].get('local_model'))
            return self.view(store.retry(match[1], body.get('confirm_paid') is True,
                                         activate_import=body.get('activate_import') is True,
                                         cloud_confirmed=body.get('cloud_confirmed') is True, operation=operation)), 200
        if match and match[2] == 'mark':
            return self.view(store.mark(match[1], body.get('status'), body.get('note'))), 200
        if match and match[2] == 'print':
            return self.view(store.configure_print(match[1], body)), 200
        if match and match[2] == 'clone':
            original = store.get(match[1])
            if original.get('migration', {}).get('warnings'):
                raise ValueError('此导入记录有缺失或校验失败的文件，请先查看迁移报告。')
            original_mode = original['request']['mode']
            current = self.current_settings()
            tokenhub = body.get('use_tokenhub') is True
            same_local = body.get('same_local') is True
            cloud_model = body.get('cloud_model')
            local_model = original['models'].get('local_model') if same_local else None
            if same_local and (original_mode != 'local' or original['request'].get('pipeline') != 'asset'
                               or local_model not in (LOCAL_STANDARD, LOCAL_TURBO) or cloud_model or tokenhub):
                raise ValueError('本地重新生成需要一条混元手办任务。')
            if cloud_model is not None and (not isinstance(cloud_model, str)
                                            or cloud_model not in FILE_CLOUD_MODELS or tokenhub):
                raise ValueError('请选择有效的对照模型。')
            if cloud_model:
                provider = FILE_CLOUD_MODELS[cloud_model]
                task = original['request']
                sources = task['source_views']
                if (task.get('pipeline') != 'asset' or task['kind'] != 'figurine'
                        or provider + '_model' in original['models'] or 'front' not in sources
                        or set(task.get('cloud_views', ())) - sources.keys()):
                    raise ValueError('{} 对照任务需要保存完整本地参考图的手办案例。'.format(provider.title()))
            if tokenhub and (not current.tokenhub_key or original_mode != 'cloud_api'
                             or original['request']['kind'] != 'figurine'
                             or original['models'].keys() & (*FILE_MODEL_FIELDS, 'tokenhub_model')):
                raise ValueError('请先保存 TokenHub API Key，并选择一条腾讯原接口的云端手办任务。')
            mode = 'cloud_api' if cloud_model or tokenhub or original_mode == 'local' and not same_local else 'local'
            request = dict(original['request'], mode=mode)
            request.pop('cloud_model', None)
            request.pop('cloud_views', None)
            request.pop('local_model', None)
            if not same_local:
                request.pop('quality_preset', None)
                request.pop('delivery', None)
            if cloud_model:
                request['cloud_model'] = cloud_model
            if request['mode'] == 'cloud_api' and body.get('cloud_confirmed') is not True:
                raise ValueError('开始云端任务前请确认发送内容和可能产生的费用。')
            models = current.models(request['mode'], request['kind'], cloud_model, local_model=local_model)
            provider = cloud_geometry_provider(models)
            check_confirmed_provider(body, provider)
            directory = store.directory(match[1])
            validate_snapshot(directory, original)
            if provider == 'tokenhub':
                request['source_views'] = {'front': request['source_views']['front']}
            local_model = models.get('local_model')
            if local_model:
                self.local_models.check_queue(current, local_model)
                request['local_model'] = local_model
            if local_model == LOCAL_TRIPOSR:
                request['source_views'] = {'front': request['source_views']['front']}
            workflow = current.workflow(request['source_views'], local_model) if local_model and not is_precision(request) else None
            images = {}
            for view, path in request['source_views'].items():
                image = (directory / path).resolve()
                if directory.resolve() not in image.parents:
                    raise ValueError('参考图路径超出任务目录。')
                images[view] = (image.suffix[1:], image.read_bytes())
            return self.view(store.create(request, models, images, workflow, source_job=match[1], operation=operation)), 201
        raise RouteError('页面不存在。', 404)
