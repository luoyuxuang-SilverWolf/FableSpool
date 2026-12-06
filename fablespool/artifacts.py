import hashlib
import json
import shutil

from .recipes import is_cloud_delivery, is_precision, is_print_delivery


SCHEMA_VERSION = 1
GLB_NAME = 'raw.glb'
QUAD_FBX = 'raw.fbx'
CLOUD_VIEWS_FILE = '.pipeline/tokenhub-views.json'
MANIFEST = 'artifacts.json'
EXPORT_ROLES = {
    'model.blend': 'editable_model', 'part.FCStd': 'editable_model', 'part.step': 'cad_exchange',
    'bust.stl': 'mesh', 'base.stl': 'mesh', 'part.stl': 'mesh', 'geometry.json': 'geometry_diagnostics',
    'front.png': 'front_preview', 'left.png': 'left_preview', 'back.png': 'back_preview',
    'asset.glb': 'delivery_model', 'model.stl': 'mesh', 'texture.png': 'color_texture', 'quality.json': 'quality_report',
    'preview.glb': 'preview_model',
}
FINAL_STATES = ('completed', 'awaiting_slice', 'sliced', 'printed')


def write_json(path, value):
    staging = path.with_suffix(path.suffix + '.tmp')
    staging.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    staging.replace(path)


def file_size(path):
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def valid_glb(header, size):
    return (size >= 20 and len(header) >= 12 and header[:8] == b'glTF\x02\x00\x00\x00'
            and int.from_bytes(header[8:12], 'little') == size)


def complete_glb(path):
    try:
        with path.open('rb') as model:
            return valid_glb(model.read(12), file_size(path))
    except OSError:
        return False


def file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def validate_snapshot(directory, job):
    try:
        snapshot = json.loads((directory / 'task.json').read_text(encoding='utf-8'))
        version = snapshot.get('schema_version')
        if version is None:
            return  # Legacy snapshots predate reference digests.
        if (version != SCHEMA_VERSION or snapshot['job_id'] != job['id'] or
                snapshot['request'] != job['request'] or snapshot['models'] != job['models']):
            raise ValueError
        for view, relative in job['request']['source_views'].items():
            metadata = snapshot['input_files'][view]
            source = directory / relative
            if (metadata['path'] != relative or metadata['bytes'] != file_size(source) or
                    metadata['sha256'] != file_digest(source)):
                raise ValueError
        if job['request'].get('cloud_views') and snapshot.get('cloud_views_sha256') != file_digest(
                directory / CLOUD_VIEWS_FILE):
            raise ValueError
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        raise ValueError('任务快照或参考图已变更或无法读取。请恢复原文件，或新建任务。') from None


def required_outputs(request):
    if request.get('pipeline') == 'asset':
        if is_print_delivery(request):
            return ('preview.glb', 'model.stl', 'quality.json', 'front.png', 'left.png', 'back.png')
        if is_cloud_delivery(request):
            names = ('asset.glb', 'model.blend', 'quality.json', 'front.png', 'left.png', 'back.png')
            return names + ('texture.png',) if request.get('material_mode') == 'reference' else names
        names = ('asset.glb', 'model.blend', 'model.stl', 'texture.png', 'quality.json', 'front.png', 'left.png', 'back.png')
        return names + ('part.FCStd', 'part.step') if request['kind'] == 'dimension' else names
    if request['kind'] == 'dimension':
        return ('part.FCStd', 'part.step', 'part.stl')
    names = ('model.blend', 'bust.stl', 'geometry.json', 'front.png', 'left.png', 'back.png')
    return names + ('base.stl',) if request['base_mm'] else names


def committed_outputs(directory, job):
    names = required_outputs(job['request'])
    path = directory / MANIFEST
    try:
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if manifest['schema_version'] != SCHEMA_VERSION or manifest['job_id'] != job['id']:
            return ()
        outputs = {entry['name']: entry['bytes'] for entry in manifest['outputs']}
        return names if all(outputs[name] > 0 and file_size(directory / name) == outputs[name] for name in names) else ()
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def delivery_checks(directory, job):
    manifest = directory / MANIFEST
    if not manifest.is_file():
        return {}
    value = json.loads(manifest.read_text(encoding='utf-8'))
    if value.get('schema_version') != SCHEMA_VERSION or value.get('job_id') != job['id']:
        raise ValueError('资产清单与当前任务不一致。')
    checks = {entry['name']: (entry['bytes'], entry.get('sha256')) for entry in value['outputs']}
    for name in (GLB_NAME, QUAD_FBX):
        digest = value.get('input_sha256', {}).get(name)
        if digest:
            checks[name] = (file_size(directory / name), digest)
    return checks


def copy_verified(source, destination, expected, name):
    if expected is None:
        shutil.copyfileobj(source, destination)
        return
    size, wanted = expected
    digest = hashlib.sha256()
    total = 0
    for chunk in iter(lambda: source.read(1024 * 1024), b''):
        total += len(chunk)
        digest.update(chunk)
        destination.write(chunk)
    if total != size or not wanted or digest.hexdigest() != wanted:
        raise ValueError('资产校验失败：{}。请检查原文件后重试。'.format(name))


def available_artifacts(directory, job):
    files = [name for name in ('task.json', 'plan.json') if file_size(directory / name)]
    if complete_glb(directory / GLB_NAME):
        files.append(GLB_NAME)
    if file_size(directory / QUAD_FBX):
        files.append(QUAD_FBX)
    if (directory / MANIFEST).exists():
        outputs = committed_outputs(directory, job)
        if outputs:
            files.extend((MANIFEST, *outputs))
    elif job['status'] in FINAL_STATES:
        # Completed runs from before the manifest was introduced use the same filenames.
        outputs = required_outputs(job['request'])
        if all(file_size(directory / name) for name in outputs):
            files.extend(outputs)
    return files


def publish_outputs(directory, staging, job):
    names = required_outputs(job['request'])
    outputs = []
    for name in names:
        path = staging / name
        size = file_size(path)
        if size == 0:
            raise ValueError('建模工具缺少完整产物 {}。'.format(name))
        stage = ('prepare' if is_precision(job['request']) else 'texture') if name == 'texture.png' else (
            'geometry' if name in ('part.FCStd', 'part.step') else 'output')
        outputs.append({'name': name, 'role': EXPORT_ROLES[name], 'bytes': size,
                        'sha256': file_digest(path), 'source_stage': stage})
    # The manifest is the commit marker. Invalidate it before replacing any published files.
    (directory / MANIFEST).unlink(missing_ok=True)
    for name in names:
        (staging / name).replace(directory / name)
    provenance = {}
    for name in (GLB_NAME, QUAD_FBX, '.pipeline/cad/part.stl', '.pipeline/repair.blend'):
        path = directory / name
        if file_size(path):
            provenance[name] = file_digest(path)
    write_json(directory / MANIFEST, {'schema_version': SCHEMA_VERSION, 'job_id': job['id'], 'outputs': outputs,
                                      **({'input_sha256': provenance} if provenance else {})})
