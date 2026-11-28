import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .api_errors import ApiError
from .artifacts import CLOUD_VIEWS_FILE, SCHEMA_VERSION, file_digest, write_json
from .model_catalog import LOCAL_CAPABILITIES, LOCAL_CUSTOM, LOCAL_STANDARD, LOCAL_TRIPOSR, LOCAL_TURBO, PRECISION_MODELS, VIEWS
from .recipes import INCOMPATIBLE, WORKFLOW_VERSION, compatible

LOCAL_MODELS = tuple(LOCAL_CAPABILITIES)
SUPPORTED_MODES = ('local', 'cloud_api')
SUPPORTED_JOB = 'supported_mode(request)'
TOKENHUB_MULTIVIEW = 'hy-3d-3.1-multiview'
MESHY_MODEL = 'meshy-7.1'
TRIPO_MODEL = 'tripo-h3.1'
FILE_CLOUD_MODELS = {TRIPO_MODEL: 'tripo', MESHY_MODEL: 'meshy'}
FILE_MODEL_FIELDS = tuple(provider + '_model' for provider in FILE_CLOUD_MODELS.values())
CLOUD_MODELS = (*FILE_CLOUD_MODELS, 'hy-3d-3.0', 'hy-3d-3.1', TOKENHUB_MULTIVIEW)
PRINT_STATES = {'awaiting_slice': 'sliced', 'sliced': 'printed'}
ACTIVE_STATES = ('queued', 'running')
STATE_LABELS = {
    'queued': '排队中', 'running': '运行中', 'blocked': '需处理', 'failed': '失败',
    'import_held': '导入后待恢复', 'incompatible': '版本不兼容',
    'completed': '资产已输出 已完成', 'awaiting_slice': '待切片', 'sliced': '切片通过', 'printed': '试装通过',
}


def display_status(request, status, held):
    return 'incompatible' if not compatible(request) else 'import_held' if held else status


def search_job(request, models, status, held, term):
    request, models = json.loads(request), json.loads(models)
    state = display_status(request, status, held)
    words = (request.get('title'), request.get('mode'), '本地模式' if request.get('mode') == 'local' else 'API 模式',
             models.get('geometry'), models.get('planning'), models.get('local_model'), state, STATE_LABELS.get(state))
    return term in ' '.join(str(word) for word in words if word).casefold()


def source_of(details):
    try:
        return json.loads(details).get('source_job')
    except (TypeError, ValueError, AttributeError):
        return None



def register_job_filter(db):
    def supported_mode(request):
        try:
            value = json.loads(request)
        except (TypeError, ValueError):
            return False
        return isinstance(value, dict) and value.get('mode') in SUPPORTED_MODES

    db.create_function('job_matches', 5, search_job)
    db.create_function('job_source', 1, source_of)
    db.create_function('supported_mode', 1, supported_mode)
    db.create_function('current_workflow', 1, lambda request: supported_mode(request) and compatible(json.loads(request)))


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def close_run_clock(details, end):
    timing = details.get('timing', {})
    started = timing.pop('running_since', None)
    if started:
        elapsed = (datetime.fromisoformat(end) - datetime.fromisoformat(started)).total_seconds()
        timing['elapsed_seconds'] = timing.get('elapsed_seconds', 0) + max(0, elapsed)


def number(source, key, minimum, maximum):
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
        raise ValueError('{} 必须在 {} 至 {} 之间。'.format(key, minimum, maximum))
    return float(value)


def decode_image(content):
    try:
        binary = base64.b64decode(content, validate=True)
    except (TypeError, ValueError, binascii.Error):
        raise ValueError('参考图编码不正确。') from None
    if len(binary) > 5 * 1024 * 1024:
        raise ValueError('每张参考图最多 5 MiB。')
    if binary.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png', binary
    if binary.startswith(b'\xff\xd8\xff'):
        return 'jpg', binary
    raise ValueError('参考图须为 PNG 或 JPEG。')


def parse_print_settings(printing):
    if not isinstance(printing, dict):
        raise ValueError('缺少打印配置。')
    material = printing.get('material')
    if material not in ('PLA', 'PETG', 'ABS', 'ASA', 'TPU'):
        raise ValueError('请选择支持的耗材。')
    nozzle = number(printing, 'nozzle_mm', 0.2, 0.8)
    layer = number(printing, 'layer_height_mm', 0.05, 0.6)
    if layer > nozzle * 0.8:
        raise ValueError('层高应不超过喷嘴直径的 80%。')
    return {'printer': 'Bambu Lab P2S', 'material': material, 'nozzle_mm': nozzle, 'layer_height_mm': layer}


def parse_cloud_views(value):
    if not isinstance(value, dict) or not value or set(value) - (set(VIEWS) - {'front'}):
        raise ValueError('原生多视角需要至少一个左侧、右侧或背面图片地址。')
    for url in value.values():
        try:
            if not isinstance(url, str) or not 1 <= len(url) <= 4096 or re.search(r'[\x00-\x20\x7f\\]', url):
                raise ValueError
            parts = urlsplit(url)
            host = parts.hostname or ''
            if (parts.scheme != 'https' or parts.username is not None or parts.fragment or parts.port not in (None, 443)
                    or not parts.path or host.endswith(('.local', '.localhost', '.internal', '.test'))):
                raise ValueError
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*', host, re.I):
                    raise ValueError
            else:
                if not address.is_global:
                    raise ValueError
        except ValueError:
            raise ValueError('侧背参考图须使用腾讯服务可读取的公网 HTTPS 图片地址。') from None
    return {view: value[view] for view in VIEWS if view in value}


def parse_request(body):
    if not isinstance(body, dict):
        raise ValueError('任务应为一个 JSON 对象。')
    mode, kind = body.get('mode'), body.get('kind')
    if mode not in SUPPORTED_MODES or kind not in ('figurine', 'dimension'):
        raise ValueError('请选择有效的模式和任务类型。')
    title, description = body.get('title'), body.get('description', '')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError('任务名称须为 1 至 100 字。')
    if not isinstance(description, str) or len(description) > 3000:
        raise ValueError('任务要求最多 3000 字。')
    raw_images = body.get('images', {})
    if not isinstance(raw_images, dict) or set(raw_images) - set(VIEWS):
        raise ValueError('参考图支持正、左、背、右四个方向。')
    images = {view: decode_image(content) for view, content in raw_images.items()}
    if kind == 'figurine' and 'front' not in images:
        raise ValueError('手办任务需要一张正面参考图。')
    asset = body.get('pipeline') == 'asset'
    if kind == 'dimension' and images and not asset:
        raise ValueError('尺寸件使用尺寸参数。')
    if mode == 'cloud_api' and body.get('cloud_confirmed') is not True:
        raise ValueError('开始云端任务前请确认发送内容和可能产生的费用。')
    request = {
        'title': title.strip(), 'mode': mode, 'kind': kind, 'description': description.strip(),
        'source_views': {view: 'refs/{}.{}'.format(view, ext) for view, (ext, _) in images.items()},
    }
    preset = body.get('quality_preset', 'standard')
    if preset not in ('standard', 'precision'):
        raise ValueError('请选择有效的本地生成精度。')
    if preset == 'precision':
        if not asset or mode != 'local' or kind != 'figurine':
            raise ValueError('高精度预设适用于本地手办任务。')
        if body.get('local_model') not in PRECISION_MODELS:
            raise ValueError('高精度预设需要支持多视角的混元 Turbo 或标准版。')
        delivery = body.get('delivery', 'print')
        if delivery not in ('print', 'digital'):
            raise ValueError('请选择交付用途。')
        request.update(quality_preset=preset, delivery=delivery)
    local_model = body.get('local_model')
    if local_model is not None:
        if mode != 'local' or kind != 'figurine' or local_model not in LOCAL_MODELS:
            raise ValueError('请选择有效的本地几何模型。')
        model = LOCAL_CAPABILITIES[local_model]
        if set(images) - set(model.views):
            raise ValueError('{} 每次仅使用一张正面参考图。'.format(model.label))
        request['local_model'] = local_model
    cloud_model = body.get('cloud_model')
    if cloud_model:
        if cloud_model not in CLOUD_MODELS or mode != 'cloud_api' or kind != 'figurine':
            raise ValueError('请选择有效的云端手办模型。')
        request['cloud_model'] = cloud_model
    if asset:
        if not description.strip():
            raise ValueError('请填写模型的质量要求和需要保留的细节。')
        request.update(pipeline='asset', tolerance_mm=number(body, 'tolerance_mm', 0.01, 10))
    else:
        request['print'] = parse_print_settings(body.get('print'))
    maximum = 10000 if asset else 256
    height = number(body, 'height_mm', 2, maximum)
    if kind == 'figurine' and asset:
        request['height_mm'] = height
        for axis in ('length_mm', 'width_mm'):
            if body.get(axis) is not None:
                request[axis] = number(body, axis, 1, maximum)
    elif kind == 'figurine':
        base = number(body, 'base_mm', 0, 100)
        if base >= height:
            raise ValueError('底座高度必须小于装配总高。')
        request.update(height_mm_including_base=height, base_mm=base, pose='fixed',
                       parts=['bust', 'base'] if base else ['bust'], joint_diametral_clearance_mm=None)
    else:
        length = number(body, 'length_mm', 1, maximum)
        width = number(body, 'width_mm', 1, maximum)
        hole = number(body, 'hole_mm', 0, min(length, width))
        if hole and hole >= min(length, width):
            raise ValueError('孔径必须小于尺寸件的长和宽。')
        request.update(height_mm=height, length_mm=length, width_mm=width, hole_mm=hole)
    return request, images


class JobStore:
    def __init__(self, root):
        self.root = Path(os.path.abspath(root))
        self.runs = self.root / 'runs'
        self.runs.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'jobs.sqlite3'
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                request TEXT NOT NULL, models TEXT NOT NULL, status TEXT NOT NULL,
                stage TEXT NOT NULL, details TEXT NOT NULL, error TEXT
            )''')
            db.execute('CREATE INDEX IF NOT EXISTS jobs_created_idx ON jobs(created_at DESC)')
            db.execute('CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs(status)')
            db.execute('''CREATE TABLE IF NOT EXISTS migrated_jobs (
                job_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, original_hash TEXT NOT NULL,
                held INTEGER NOT NULL, warnings TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS job_operations (
                id TEXT PRIMARY KEY, route TEXT NOT NULL, fingerprint TEXT NOT NULL, job_id TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS migration_batches (
                id TEXT PRIMARY KEY, rolled_back INTEGER NOT NULL DEFAULT 0
            )''')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(str(self.db), timeout=10)
        db.row_factory = sqlite3.Row
        register_job_filter(db)
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def record(row):
        if row is None:
            raise KeyError('任务不存在。')
        job = dict(row)
        for key in ('request', 'models', 'details'):
            job[key] = json.loads(job[key])
        if job.pop('import_held', None) is not None:
            job['migration'] = {'held': bool(row['import_held']), 'warnings': json.loads(row['import_warnings'])}
        job.pop('import_warnings', None)
        return job

    def get(self, job_id):
        with self.connection() as db:
            return self.record(db.execute('''SELECT jobs.*, held AS import_held, warnings AS import_warnings
                FROM jobs LEFT JOIN migrated_jobs ON id=job_id WHERE id=? AND ''' + SUPPORTED_JOB, (job_id,)).fetchone())

    def list(self, limit=100):
        with self.connection() as db:
            return [self.record(row) for row in db.execute('''SELECT jobs.*, held AS import_held, warnings AS import_warnings
                FROM jobs LEFT JOIN migrated_jobs ON id=job_id WHERE '''
                + SUPPORTED_JOB + ' ORDER BY created_at DESC, jobs.rowid DESC LIMIT ?',
                (-1 if limit is None else limit,))]

    def page(self, limit, cursor=None, term='', filter_name='all'):
        base = (' FROM jobs LEFT JOIN migrated_jobs ON id=job_id WHERE ' + SUPPORTED_JOB)
        active = " AND status IN ('queued','running') AND COALESCE(held, 0)=0 AND current_workflow(request)"
        filters = {
            'all': '',
            'active': active,
            'attention': " AND (COALESCE(held,0)=1 OR status IN ('blocked','failed'))",
            'done': " AND status IN ('completed','awaiting_slice','sliced','printed')",
            'printable': " AND status IN ('completed','awaiting_slice','sliced','printed') AND current_workflow(request)",
        }
        where = filters[filter_name]
        params = []
        if term:
            where += ' AND job_matches(request, models, status, held, ?)'
            params.append(term.casefold())
        if cursor:
            created, rowid = cursor
            where += ' AND (created_at < ? OR (created_at = ? AND jobs.rowid < ?))'
            params.extend((created, created, rowid))
        with self.connection() as db:
            db.execute('BEGIN')
            active_count = db.execute('SELECT count(*)' + base + active).fetchone()[0]
            rows = db.execute(
                'SELECT id, created_at, updated_at, status, stage, request, models, held, jobs.rowid AS ordering'
                + base + where + ' ORDER BY created_at DESC, jobs.rowid DESC LIMIT ?', (*params, limit + 1)
            ).fetchall()
        items = []
        for row in rows[:limit]:
            request, models = json.loads(row['request']), json.loads(row['models'])
            state = display_status(request, row['status'], row['held'])
            items.append({
                'id': row['id'], 'status': row['status'], 'display_status': state,
                'stage': row['stage'], 'updated_at': row['updated_at'],
                'request': {key: request.get(key) for key in ('title', 'mode', 'kind', 'pipeline')},
                'models': {key: models.get(key) for key in ('geometry', 'planning', 'local_model')},
                'migration': {'held': True} if row['held'] else None,
                **({'compatibility_error': INCOMPATIBLE} if state == 'incompatible' else {}),
            })
        last = rows[limit - 1] if len(rows) > limit else None
        cursor = (last['created_at'], last['ordering']) if last else None
        return items, cursor, active_count

    def related(self, job):
        if job['details'].get('source_job'):
            try:
                return self.get(job['details']['source_job'])
            except KeyError:
                return None
        with self.connection() as db:
            row = db.execute('SELECT * FROM jobs WHERE ' + SUPPORTED_JOB
                             + ' AND instr(details, ?) > 0 AND job_source(details)=?'
                               ' ORDER BY created_at DESC, rowid DESC LIMIT 1',
                             (job['id'], job['id'])).fetchone()
        return self.record(row) if row else None

    def operation(self, identifier):
        with self.connection() as db:
            row = db.execute('SELECT job_id FROM job_operations WHERE id=?', (identifier,)).fetchone()
        if not row:
            raise KeyError('没有已完成的操作记录。')
        return row['job_id']

    @staticmethod
    def prior_operation(db, operation):
        if operation is None:
            return None
        identifier, route, fingerprint = operation
        row = db.execute('SELECT route, fingerprint, job_id FROM job_operations WHERE id=?', (identifier,)).fetchone()
        if row and (row['route'], row['fingerprint']) != (route, fingerprint):
            raise ApiError('此操作编号已用于其他任务参数，请先核对运行记录。', 'operation_conflict', 409)
        return row['job_id'] if row else None

    def operation_result(self, operation):
        if operation:
            with self.connection() as db:
                return self.prior_operation(db, operation)
        return None

    @staticmethod
    def record_operation(db, operation, job_id):
        if operation:
            db.execute('INSERT INTO job_operations VALUES (?, ?, ?, ?)', (*operation, job_id))

    def create(self, request, models, images, workflow=None, source_job=None, cloud_views=None, *, operation=None):
        if request['mode'] not in SUPPORTED_MODES:
            raise ValueError('请选择本地模式或 API 模式。')
        request = {**request, 'workflow_version': WORKFLOW_VERSION}
        native = request.get('cloud_model') == TOKENHUB_MULTIVIEW
        if native:
            if request['mode'] != 'cloud_api' or models.get('tokenhub_model') != 'hy-3d-3.1':
                raise ValueError('原生多视角须使用 TokenHub HY‑3D 3.1。')
            cloud_views = parse_cloud_views(cloud_views)
            if set(images) - {'front', *cloud_views}:
                raise ValueError('请为选中的侧背文件填写对应图片地址。')
            request = {**request, 'cloud_views': list(cloud_views)}
        elif cloud_views:
            raise ValueError('请选择原生多视角模型后再填写侧背图片地址。')
        if models.get('tokenhub_model'):
            if 'front' not in images or (not native and set(images) != {'front'}):
                raise ValueError('TokenHub 图生 3D 当前接入支持上传一张正面图。请移除侧面和背面图后重试。')
            image_size = len(images['front'][1])
            if 4 * ((image_size + 2) // 3) > 6_000_000:
                raise ValueError('TokenHub 正面参考图编码后不得超过 6 MB。请压缩图片后重试。')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            job_id = self.prior_operation(db, operation)
            if job_id is None:
                job_id, now = self.create_snapshot(request, models, images, workflow, source_job, native, cloud_views)
                db.execute('INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)', (
                    job_id, now, now, json.dumps(request), json.dumps(models), 'queued', 'plan',
                    json.dumps({'source_job': source_job} if source_job else {})))
                self.record_operation(db, operation, job_id)
        return self.get(job_id)

    def create_snapshot(self, request, models, images, workflow, source_job, native, cloud_views):
        job_id = uuid.uuid4().hex
        directory = self.directory(job_id)
        (directory / 'refs').mkdir(parents=True)
        inputs = {}
        for view, (_, image) in images.items():
            relative = request['source_views'][view]
            (directory / relative).write_bytes(image)
            inputs[view] = {'path': relative, 'bytes': len(image), 'sha256': hashlib.sha256(image).hexdigest()}
        now = timestamp()
        snapshot = {'schema_version': SCHEMA_VERSION, 'job_id': job_id, 'created_at': now,
                    'request': request, 'models': models, 'input_files': inputs}
        if source_job:
            snapshot['source_job'] = source_job
        if native:
            private = directory / CLOUD_VIEWS_FILE
            private.parent.mkdir(exist_ok=True)
            write_json(private, cloud_views)
            snapshot['cloud_views_sha256'] = file_digest(private)
        write_json(directory / 'task.json', snapshot)
        if workflow is not None:
            write_json(directory / 'workflow-api.json', workflow)
        return job_id, now

    def directory(self, job_id):
        if not re.fullmatch('[a-f0-9]{32}', job_id):
            raise KeyError('任务不存在。')
        return self.runs / job_id

    def recover(self):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for row in db.execute("""SELECT * FROM jobs WHERE status='running'
                AND id NOT IN (SELECT job_id FROM migrated_jobs WHERE held=1) AND current_workflow(request)""").fetchall():
                details = self.record(row)['details']
                close_run_clock(details, row['updated_at'])
                db.execute("UPDATE jobs SET status='queued', details=?, updated_at=? WHERE id=?",
                           (json.dumps(details), timestamp(), row['id']))

    def claim(self):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("""SELECT * FROM jobs WHERE status='queued'
                AND id NOT IN (SELECT job_id FROM migrated_jobs WHERE held=1) AND current_workflow(request)
                ORDER BY created_at, rowid LIMIT 1""").fetchone()
            if row is None:
                return None
            now = timestamp()
            job = self.record(row)
            job['details'].setdefault('timing', {})['running_since'] = now
            db.execute("UPDATE jobs SET status='running', details=?, updated_at=? WHERE id=?",
                       (json.dumps(job['details']), now, row['id']))
            return dict(job, status='running', updated_at=now)

    def update(self, job_id, status, stage, details, error=None):
        now = timestamp()
        if status != 'running':
            close_run_clock(details, now)
        with self.connection() as db:
            db.execute('UPDATE jobs SET status=?, stage=?, details=?, error=?, updated_at=? WHERE id=?', (
                status, stage, json.dumps(details), error, now, job_id))

    def retry(self, job_id, allow_paid=False, *, activate_import=False, cloud_confirmed=False, operation=None):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = self.prior_operation(db, operation)
            if existing:
                row = db.execute('SELECT jobs.*, held AS import_held, warnings AS import_warnings '
                                 'FROM jobs LEFT JOIN migrated_jobs ON id=job_id WHERE id=?', (existing,)).fetchone()
                return self.record(row)
            job = self.record(db.execute('SELECT * FROM jobs WHERE id=? AND ' + SUPPORTED_JOB, (job_id,)).fetchone())
            if not compatible(job['request']):
                raise ValueError(INCOMPATIBLE)
            migration = db.execute('SELECT held, warnings FROM migrated_jobs WHERE job_id=?', (job_id,)).fetchone()
            held = bool(migration and migration['held'])
            if held != activate_import:
                raise ValueError('请在任务详情中确认恢复导入任务。')
            if held:
                if json.loads(migration['warnings']):
                    raise ApiError('此记录缺少恢复所需文件，可继续查看已有资产。', 'missing_recovery_files')
                if job['request']['mode'] != 'local' and not cloud_confirmed:
                    raise ValueError('恢复 API 任务前请确认原任务配置及可能产生的费用。')
            elif job['status'] not in ('blocked', 'failed'):
                raise ValueError('只有暂停或失败的任务可以恢复。')
            details = job['details']
            if details.get('paid_confirmation_required'):
                if not allow_paid:
                    raise ApiError('重新提交可能产生费用，需明确确认。', 'paid_confirmation_required')
                provider = next((name for name in (*FILE_CLOUD_MODELS.values(), 'tokenhub')
                                 if name + '_attempt' in details), 'tencent')
                attempt = details.pop(provider + '_attempt', {})
                details.setdefault(provider + '_prior_attempts', []).append(attempt)
                details.pop('paid_confirmation_required')
            details.pop('failure_code', None)
            if held:
                close_run_clock(details, job['updated_at'])
                db.execute('UPDATE migrated_jobs SET held=0 WHERE job_id=?', (job_id,))
            db.execute("UPDATE jobs SET status='queued', details=?, error=NULL, updated_at=? WHERE id=?", (
                json.dumps(details), timestamp(), job_id))
            self.record_operation(db, operation, job_id)
        return self.get(job_id)

    def mark(self, job_id, next_state, note):
        if not isinstance(note, str) or not note.strip() or len(note) > 1000:
            raise ValueError('请填写验收记录（最多 1000 字）。')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            job = self.record(db.execute('SELECT * FROM jobs WHERE id=? AND ' + SUPPORTED_JOB, (job_id,)).fetchone())
            if job['request'].get('pipeline') == 'asset' or job['details'].get('printing'):
                printing = job['details'].get('printing')
                if not printing or PRINT_STATES.get(printing['status']) != next_state or next_state not in PRINT_STATES.values():
                    raise ValueError('请先保存打印配置，并按切片、试装的顺序记录。')
                printing['checks'][next_state] = {'note': note.strip(), 'at': timestamp()}
                printing['status'] = next_state
                db.execute('UPDATE jobs SET details=?, updated_at=? WHERE id=?', (json.dumps(job['details']), timestamp(), job_id))
            else:
                if PRINT_STATES.get(job['status']) != next_state or next_state not in PRINT_STATES.values():
                    raise ValueError('请按切片、实物验收的顺序记录。')
                job['details'].setdefault('checks', {})[next_state] = {'note': note.strip(), 'at': timestamp()}
                db.execute('UPDATE jobs SET status=?, stage=?, details=?, updated_at=? WHERE id=?', (
                    next_state, next_state, json.dumps(job['details']), timestamp(), job_id))
        return self.get(job_id)

    def configure_print(self, job_id, settings):
        parameters = parse_print_settings(settings)
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            job = self.record(db.execute('SELECT * FROM jobs WHERE id=? AND ' + SUPPORTED_JOB, (job_id,)).fetchone())
            if job['status'] not in ('completed', 'awaiting_slice', 'sliced', 'printed'):
                raise ValueError('资产导出完成后可配置打印。')
            previous = job['details'].get('printing')
            if not previous or previous['settings'] != parameters:
                job['details']['printing'] = {'settings': parameters, 'status': 'awaiting_slice', 'checks': {}}
                db.execute('UPDATE jobs SET details=?, updated_at=? WHERE id=?', (json.dumps(job['details']), timestamp(), job_id))
        return self.get(job_id)
