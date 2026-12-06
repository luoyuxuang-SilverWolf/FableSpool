"""Independent desktop projects for print preparation and verified exports."""

import json
import math
import re
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from .artifacts import FINAL_STATES, available_artifacts, complete_glb, copy_verified, delivery_checks, file_digest, file_size, write_json
from .desktop import job_id
from .exports import save_files
from .jobs import timestamp
from .progress import event, recent_events
from .recipes import compatible
from .workflow import WORKERS, WorkflowError, run_tool


MODEL_FORMATS = {'.stl', '.obj', '.glb', '.3mf'}
JOB_MODELS = ('model.stl', 'part.stl', 'bust.stl', 'asset.glb', 'preview.glb', 'raw.glb')
REPAIR_PROJECT = re.compile(r'/api/repair/([a-f0-9]{32})(?:/(analyze|apply|adopt|rollback|trial|progress))?')
REPAIR_FILES = re.compile(r'/api/repair/([a-f0-9]{32})(?:/([a-f0-9]{32}))?/(model\.(?:stl|3mf)|backup|parts\.zip)')
STEPS = {'cleanup', 'normals', 'holes', 'intersections', 'fragments', 'remesh', 'union'}
MAX_INPUT = 256 * 1024 * 1024
A1_DIRECTIONS = ('Z+', 'Z-', 'Y+', 'Y-', 'X+', 'X-')


def repair_job_asset(job, files):
    if not compatible(job['request']):
        return None
    if job['status'] in FINAL_STATES:
        return next((name for name in JOB_MODELS if name in files), None)
    if (job['status'] in ('blocked', 'failed') and job['request']['kind'] == 'figurine' and
            job['stage'] not in ('plan', 'references', 'geometry') and 'raw.glb' in files):
        return 'raw.glb'
    return None


def repair_options(value):
    steps = value.get('steps', [])
    if not isinstance(steps, list) or len(steps) > len(STEPS) or any(not isinstance(step, str) or step not in STEPS for step in steps):
        raise ValueError('修复操作无效。')
    unit = value.get('unit', 'mm')
    if unit not in ('mm', 'cm', 'm', 'inch'):
        raise ValueError('请选择模型的实际单位。')
    mode = value.get('mode', 'manual')
    material = value.get('material', 'PLA')
    orientation = value.get('orientation', 'Z+')
    priority = value.get('priority', 'any')
    if (mode not in ('manual', 'auto') or material not in ('PLA', 'PETG', 'TPU', '其他') or
            orientation not in A1_DIRECTIONS or priority not in ('any', 'keep_z')):
        raise ValueError('请选择有效的修复模式、材料与摆放方向。')
    numbers = {'nozzle_mm': (.4, .2, .8), 'layer_mm': (.2, .05, .6), 'wall_mm': (.8, .1, 20),
               'overhang_deg': (45, 10, 80),
               'hole_mm': (1, .1, 20), 'fragment_mm': (.6, .05, 10), 'voxel_mm': (.4, .15, 5),
               'height_mm': (0, 0, 10000), 'tolerance_mm': (.1, .01, 10),
               'bore_mm': (0, 0, 1000), 'p95_mm': (.15, .001, 10), 'max_drift_mm': (.5, .001, 50)}
    values = {}
    for key, (default, minimum, maximum) in numbers.items():
        number = value.get(key, default)
        if (isinstance(number, bool) or not isinstance(number, (float, int)) or number < minimum or
                number > maximum or not math.isfinite(number)):
            raise ValueError('请检查修复参数是否在允许的范围内。')
        values[key] = float(number)
    target = value.get('target_mm', [None] * 3)
    if (not isinstance(target, list) or len(target) != 3 or
            any(x is not None and (type(x) not in (float, int) or not 0 < x <= 10000) for x in target)
            or values['p95_mm'] > values['max_drift_mm']):
        raise ValueError('请检查目标尺寸及保形偏差范围。')
    if values['nozzle_mm'] not in (.2, .4, .6, .8) or values['layer_mm'] > values['nozzle_mm'] * .8 + 1e-6:
        raise ValueError('请选择 A1 支持的喷嘴，层高不得超过喷嘴直径的 80%。')
    return {'steps': sorted(set(steps)), 'unit': unit, 'mode': mode, 'material': material,
            'orientation': orientation, 'priority': priority, 'target_mm': target, **values}


class RepairWorkspace:
    def __init__(self, workspace, store, exports):
        self.root = workspace / 'repair'
        self.store = store
        self.exports = exports
        self.lock = Lock()
        self.record_lock = Lock()
        self.session = uuid4().hex

    def directory(self, identifier):
        directory = self.root / job_id(identifier)
        if directory.resolve().parent != self.root.resolve():
            raise ValueError('修复项目路径无效。')
        return directory

    def record(self, identifier):
        path = self.directory(identifier) / 'project.json'
        with self.record_lock:
            if not path.is_file():
                raise ValueError('修复项目不存在。')
            return json.loads(path.read_text(encoding='utf-8'))

    def write_record(self, folder, item):
        # Windows may reject an atomic replace while a progress request has the file open.
        with self.record_lock:
            write_json(folder / 'project.json', item)

    def projects(self):
        rows = []
        for path in self.root.glob('*/project.json'):
            if not re.fullmatch(r'[a-f0-9]{32}', path.parent.name):
                continue
            try:
                item = self.record(path.parent.name)
                row = {key: item.get(key) for key in ('id', 'name', 'format', 'updated', 'latest', 'candidate', 'result')}
                row['operation'] = self.operation_view(item)
                rows.append(row)
            except (OSError, ValueError, KeyError):
                continue
        return sorted(rows, key=lambda row: (row['updated'], row['id']), reverse=True)

    def add(self, source, name=None, source_job=None, expected=None, additional=(), design=None):
        inputs = [(Path(source), expected), *additional]
        sizes = [file_size(file) for file, _ in inputs]
        if any(file.suffix.lower() not in MODEL_FORMATS for file, _ in inputs) or not all(sizes) or sum(sizes) > MAX_INPUT:
            raise ValueError('请选择 256 MiB 内的 STL、OBJ、GLB 或 3MF 模型。')
        self.root.mkdir(parents=True, exist_ok=True)
        identifier = uuid4().hex
        with TemporaryDirectory(prefix='.import-', dir=self.root) as temporary:
            staging = Path(temporary) / 'project'
            staging.mkdir()
            records = []
            for index, ((file, check), size) in enumerate(zip(inputs, sizes)):
                suffix = file.suffix.lower()
                stored = ('original' if index == 0 else 'part-{}'.format(index + 1)) + suffix
                original = staging / stored
                with file.open('rb') as incoming, original.open('xb') as outgoing:
                    copy_verified(incoming, outgoing, check, file.name)
                if file_size(original) != size or (suffix == '.glb' and not complete_glb(original)):
                    raise ValueError('模型文件不完整，或在导入期间发生变化。')
                records.append({'file': stored, 'name': file.name, 'bytes': size, 'sha256': file_digest(original)})
            first = inputs[0][0]
            item = {'id': identifier, 'name': (name or first.stem)[:120], 'format': first.suffix.lower()[1:],
                    'source_job': source_job, 'source_name': ' + '.join(row['name'] for row in records),
                    'source_bytes': sum(sizes), 'source_sha256': records[0]['sha256'], 'sources': records,
                    'design': design, 'updated': timestamp(), 'latest': None, 'candidate': None, 'result': None}
            write_json(staging / 'project.json', item)
            staging.rename(self.directory(identifier))
        return {'id': identifier}

    def from_job(self, identifier):
        job = self.store.get(job_id(identifier))
        directory = self.store.directory(identifier).resolve()
        if directory.parent != self.store.runs.resolve():
            raise ValueError('任务模型路径无效。')
        files = available_artifacts(directory, job)
        name = repair_job_asset(job, files)
        if not name:
            raise ValueError('这个生成任务没有可送修的模型。')
        names = (name, 'base.stl') if name == 'bust.stl' and 'base.stl' in files else (name,)
        sources = [(directory / file).resolve() for file in names]
        if any(source.parent != directory for source in sources):
            raise ValueError('任务模型路径无效。')
        checks = delivery_checks(directory, job)
        request = job['request']
        design = {'parameters': {key: request[key] for key in ('kind', 'length_mm', 'width_mm', 'height_mm',
                  'height_mm_including_base', 'hole_mm', 'base_mm', 'parts', 'joint_diametral_clearance_mm',
                  'tolerance_mm') if key in request}, 'asset': name, 'status': job['status'],
                  'finished_mesh': name.endswith('.stl')}
        return self.add(sources[0], request['title'], identifier, checks.get(name),
                        list(zip(sources[1:], (checks.get(file) for file in names[1:]))), design)

    def original_files(self, folder, item):
        originals = item.get('sources') or [{'file': 'original.' + item['format'],
                     'bytes': item['source_bytes'], 'sha256': item['source_sha256']}]
        sources = []
        for record in originals:
            name = record['file']
            source = (folder / name).resolve()
            if source.parent != folder.resolve() or source.name != name or Path(name).suffix not in MODEL_FORMATS:
                raise ValueError('项目原件路径无效。')
            sources.append((source, (record['bytes'], record['sha256'])))
        return sources

    def revision(self, folder, identifier):
        path = (folder / job_id(identifier)).resolve()
        if path.parent != folder.resolve():
            raise ValueError('修复结果路径无效。')
        return path

    def operation_view(self, item):
        operation = item.get('operation')
        if operation and operation['state'] == 'running' and operation.get('session') != self.session:
            operation = {**operation, 'state': 'failed', 'message': '上次处理被中断，可以重新运行。'}
        if operation:
            return {key: value for key, value in operation.items() if key not in ('events', 'journal', 'session')}
        return None

    def progress(self, identifier):
        item = self.record(identifier)
        operation = item.get('operation')
        if not operation:
            return None
        entries = operation.get('events', [])
        journal = operation.get('journal', '')
        if operation['state'] == 'running' and re.fullmatch(r'\.repair-[a-z0-9_]+', journal):
            folder = self.directory(identifier).resolve()
            path = (folder / journal).resolve()
            if path.parent == folder:
                entries = recent_events(path) or entries
        state = self.operation_view(item)
        if entries:
            state['stage'] = entries[-1]['stage']
            state.setdefault('message', entries[-1]['message'])
        if state['state'] == 'completed':
            state['percentage'] = 100
        return {**state, 'events': entries}

    def view(self, identifier):
        item = self.record(identifier)
        folder = self.directory(identifier)
        assets = {}
        item['operation'] = self.operation_view(item)
        item['preview'] = {}
        item['versions'] = {}
        for role, version, name in (('original', item['latest'], 'original'),
                                    ('candidate', item.get('candidate'), 'repaired'),
                                    ('adopted', item['result'], 'repaired')):
            if version:
                revision = self.revision(folder, version)
                report = json.loads((revision / 'report.json').read_text(encoding='utf-8'))
                file = revision / (name + '.glb')
                files = []
                if role == 'adopted':
                    try:
                        checks = json.loads((revision / 'checks.json').read_text(encoding='utf-8'))
                        files = [name for name in ('model.stl', 'model.3mf', 'assembly.json')
                                 if name in checks and file_size(revision / name)]
                    except (OSError, ValueError, TypeError):
                        pass
                item['versions'][role] = {'id': version, 'report': report, 'files': files}
                if complete_glb(file):
                    route = f'/api/repair/{identifier}/{version}/{name}.glb'
                    item['preview'][role] = route
                    assets[route] = str(file)
        if 'original' not in item['preview']:
            for source, _ in self.original_files(folder, item):
                valid = complete_glb(source) if source.suffix == '.glb' else file_size(source) > 0
                if valid:
                    route = f'/api/repair/{identifier}/{source.name}'
                    item['preview']['original'] = route
                    assets[route] = str(source)
                    break
        if item['latest']:
            item['report'] = item['versions']['original']['report']
        return {'value': item, 'assets': assets}

    def run(self, identifier, options, apply, blender):
        if not blender:
            raise ValueError('请在「设置 → 运行环境」选择包含 Blender 的工具目录。')
        options = repair_options(options)
        if not self.lock.acquire(blocking=False):
            raise ValueError('另一个修复正在处理。请等它完成后再试。')
        operation = None
        stack = ExitStack()
        try:
            folder = self.directory(identifier)
            item = self.record(identifier)
            design = (item.get('design') or {}).get('parameters', {})
            if design:
                targets = [design.get(key) for key in ('length_mm', 'width_mm', 'height_mm')]
                if len(item.get('sources', [])) == 1 and not targets[2]:
                    targets[2] = design.get('height_mm_including_base')
                options['target_mm'] = [original if original is not None else custom
                                        for original, custom in zip(targets, options['target_mm'])]
                if design.get('tolerance_mm'):
                    options['tolerance_mm'] = design['tolerance_mm']
                options['bore_mm'] = design.get('hole_mm') or options['bore_mm']
            if item.get('source_job') or item['format'] not in ('stl', 'obj'):
                options['unit'] = 'mm'
            scratch = Path(stack.enter_context(TemporaryDirectory(prefix='.repair-', dir=folder)))
            operation = {'id': uuid4().hex, 'session': self.session, 'state': 'running',
                         'action': 'apply' if apply else 'analyze', 'started': timestamp(), 'journal': scratch.name}
            item.update(operation=operation, updated=timestamp())
            self.write_record(folder, item)
            event(scratch, 'prepare', '正在校验原件文件和模型来源。')
            sources = self.original_files(folder, item)
            if any(file_size(source) != size or file_digest(source) != digest for source, (size, digest) in sources):
                raise ValueError('项目原件的校验值与导入时不一致，请重新导入。')
            output = scratch / 'result'
            output.mkdir()
            write_json(scratch / 'options.json', {**options, 'apply': apply,
                       'source_names': [entry.get('name', entry['file']) for entry in item.get('sources', [])]})
            command = [blender, '--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
                       '--python', str(WORKERS / 'print_repair.py'), '--', str(sources[0][0]), str(output),
                       *(str(source) for source, _ in sources[1:])]
            try:
                run_tool(command, scratch, 600, scratch)
            except WorkflowError as error:
                reason = output / 'error.json'
                message = json.loads(reason.read_text(encoding='utf-8'))['message'] if reason.is_file() else str(error)
                raise ValueError(message) from None
            event(scratch, 'output', '正在校验预览、报告和输出文件。')
            if not complete_glb(output / 'original.glb') or not file_size(output / 'report.json'):
                raise ValueError('检测结果不完整，请重试。')
            files = ['report.json', 'original.glb']
            report = json.loads((output / 'report.json').read_text(encoding='utf-8'))
            if apply:
                if not complete_glb(output / 'repaired.glb') or not file_size(output / 'model.stl'):
                    raise ValueError('修复模型导出不完整，请重试。')
                files += ['model.stl', 'repaired.glb']
                if file_size(output / 'model.3mf'):
                    files.append('model.3mf')
                if (output / 'assembly.json').is_file():
                    files += ['assembly.json', *(file.name for file in sorted(output.glob('part-*.stl')))]
            report['operation_id'] = operation['id']
            report['created'] = timestamp()
            report['sources'] = item.get('sources', [])
            write_json(output / 'report.json', report)
            write_json(output / 'checks.json', {name: (file_size(output / name), file_digest(output / name)) for name in files})
            revision = uuid4().hex
            output.rename(self.revision(folder, revision))
            published = {**item, 'latest': revision, 'options': options}
            message = '检测完成，可以开始修复。'
            if apply:
                published['candidate'] = revision
                message = '修复与复测完成，候选版等待复核。'
                gate = report['adoption']
                if gate['blocking']:
                    message = '复测仍有阻断项，请检查报告并调整修复参数。'
                elif options['mode'] == 'auto' and gate['automatic']:
                    self.publish(published, revision)
                    message = '修复与复测完成，已自动采用。'
            event(scratch, 'output', message)
            finished = timestamp()
            published.update(updated=finished, operation={**operation, 'state': 'completed', 'finished': finished,
                             'message': message, 'events': recent_events(scratch)})
            self.write_record(folder, published)
            return {'id': identifier}
        except (ValueError, OSError, WorkflowError, KeyError, TypeError) as error:
            if operation:
                failure = str(error) if isinstance(error, ValueError) else '处理未完成，请重试。'
                entries = recent_events(scratch)
                event(scratch, entries[-1]['stage'] if entries else 'prepare', failure, level='error')
                finished = timestamp()
                item.update(updated=finished, operation={**operation, 'state': 'failed', 'finished': finished,
                            'message': failure, 'events': recent_events(scratch)})
                self.write_record(folder, item)
            raise
        finally:
            try:
                stack.close()
            finally:
                self.lock.release()

    @staticmethod
    def publish(item, revision):
        if item['result'] and item['result'] != revision:
            item['previous'] = [*item.get('previous', []), item['result']]
        item.update(result=revision, candidate=None)

    def verify(self, folder, version):
        path = self.revision(folder, version)
        checks = json.loads((path / 'checks.json').read_text(encoding='utf-8'))
        for name, (size, digest) in checks.items():
            file = (path / name).resolve()
            if file.parent != path or file_size(file) != size or file_digest(file) != digest:
                raise ValueError('修复版本校验失败，请重新运行修复。')
        return path, checks

    def change(self, identifier, action, body):
        if not self.lock.acquire(blocking=False):
            raise ValueError('正在处理修复，请等它完成后再试。')
        try:
            item = self.record(identifier)
            folder = self.directory(identifier)
            version = body.get('version')
            if action == 'adopt':
                if not version or version != item.get('candidate'):
                    raise ValueError('候选版本已变化，请刷新后重新选择。')
                path, _ = self.verify(folder, version)
                gate = json.loads((path / 'report.json').read_text(encoding='utf-8'))['adoption']
                if gate['blocking']:
                    raise ValueError('候选仍有阻断项，处理后再采用。')
                if gate['review'] and body.get('confirmed') is not True:
                    raise ValueError('请先确认候选的复核项。')
                self.publish(item, version)
            elif action == 'rollback':
                if not version or version != item['result'] or not item.get('previous'):
                    raise ValueError('没有可恢复的上一版。')
                self.verify(folder, item['previous'][-1])
                item['result'] = item['previous'].pop()
            else:
                if not version or version != item['result']:
                    raise ValueError('请先采用要登记的修复版本。')
                stage = body.get('stage')
                result = body.get('result')
                note = body.get('note', '')
                if (stage not in ('slicer', 'a1') or result not in ('pass', 'fail') or
                        not isinstance(note, str) or len(note) > 2000):
                    raise ValueError('请填写有效的验收结果，备注最多 2000 字。')
                item.setdefault('trials', []).append({'version': version, 'stage': stage, 'result': result,
                                                      'note': note.strip(), 'time': timestamp()})
            item['updated'] = timestamp()
            self.write_record(folder, item)
            return {'id': identifier}
        finally:
            self.lock.release()

    def save(self, identifier, version, kind, destination):
        model = kind.startswith('model.')
        if model and Path(destination).suffix.lower() != Path(kind).suffix:
            raise ValueError(f'请选择 {Path(kind).suffix} 文件名。')
        item = self.record(identifier)
        folder = self.directory(identifier)
        version = version or item['result']
        if kind != 'backup' and (not version or version != item['result']):
            raise ValueError('请导出当前已采用的修复版本。')
        if version and version != item['result']:
            raise ValueError('保存期间采用版已变化，请重新选择文件名。')
        originals = self.original_files(folder, item)
        with TemporaryDirectory(prefix='.export-', dir=folder) as scratch:
            files, checks = [], {}

            def include(name, file, check):
                files.append((name, file))
                checks[name] = check

            if kind == 'backup':
                for source, check in originals:
                    include('originals/' + source.name, source, check)
                for role, revision in (('analysis', item['latest']), ('candidate', item.get('candidate')), ('adopted', version)):
                    if revision:
                        path, manifest = self.verify(folder, revision)
                        for name, check in manifest.items():
                            include(f'{role}/{name}', path / name, check)
                project_file = Path(scratch) / 'project.json'
                write_json(project_file, item)
                include('project.json', project_file, (file_size(project_file), file_digest(project_file)))
                index = Path(scratch) / 'checks.json'
                write_json(index, {name: {'bytes': size, 'sha256': digest} for name, (size, digest) in checks.items()})
                include('checks.json', index, (file_size(index), file_digest(index)))
            else:
                if any(file_size(source) != size or file_digest(source) != digest for source, (size, digest) in originals):
                    raise ValueError('项目原件的校验值已变化，请重新导入。')
                path, manifest = self.verify(folder, version)
                if kind == 'parts.zip' and 'assembly.json' not in manifest:
                    raise ValueError('当前版本没有多部件交付文件。')
                if model and kind not in manifest:
                    raise ValueError('当前采用版没有该格式，请重新处理后再导出。')
                names = (kind,) if model else tuple(
                    name for name in manifest if name == 'assembly.json' or name.startswith('part-'))
                for name in names:
                    include(name, path / name, manifest[name])
            return {**save_files(destination, files, bundle=not model,
                                protected=self.exports.protected, checks=checks),
                    'path': str(Path(destination))}
