"""Orchestration for the local multi-candidate workflow."""

import json
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .artifacts import GLB_NAME, complete_glb, file_digest, file_size, write_json
from .progress import event
from .model_catalog import VIEWS
from .workflow import (WORKERS, GpuSample, WorkflowError, hunyuan_references, local_geometry,
                       production_stage, run_tool)


SEEDS = (721825829293201, 194167861810097, 93844576782213)
VIEW_NAMES = {'front': '正面', 'left': '左侧', 'back': '背面', 'right': '右侧'}


def prepare_views(settings, job, directory):
    task = job['request']
    folder = directory / '.pipeline'
    folder.mkdir(exist_ok=True)
    report = folder / 'references.json'
    if report.is_file():
        record = json.loads(report.read_text(encoding='utf-8'))
        if all(file_size(directory / row[key]) and file_digest(directory / row[key]) == row[key + '_sha256']
               for row in record['views'].values() for key in ('mask', 'image')):
            return record
    views, seen, duplicates = {}, {}, {}
    for view in VIEWS:
        if view not in task['source_views']:
            continue
        relative = task['source_views'][view]
        digest = file_digest(directory / relative)
        if digest in seen:
            duplicates[view] = seen[digest]
        else:
            views[view] = relative
            seen[digest] = view
    for view, original in duplicates.items():
        event(directory, 'references', '{}与{}参考图完全相同，本次使用{}图。'.format(
            VIEW_NAMES[view], VIEW_NAMES[original], VIEW_NAMES[original]), level='warning')
    event(directory, 'references', '正在分离主体、统一参考图尺度和中心。', .22)
    images = hunyuan_references(settings, directory, views, True, stage='references')
    records = {}
    for view, image in images.items():
        mask = image.with_name(view + '.png')
        metadata = mask.with_suffix('.json')
        context = json.loads(metadata.read_text(encoding='utf-8')) if metadata.is_file() else {}
        records[view] = {'image': image.relative_to(directory).as_posix(), 'image_sha256': file_digest(image),
                         'mask': mask.relative_to(directory).as_posix(), 'mask_sha256': file_digest(mask), **context}
        if context.get('touches_border'):
            event(directory, 'references', '{}图主体贴近边缘，可能存在裁切。'.format(VIEW_NAMES[view]), level='warning')
    for first, second in (('front', 'back'), ('left', 'right')):
        a, b = (records.get(view, {}).get('subject_aspect') for view in (first, second))
        if a and b and max(a, b) / min(a, b) > 1.4:
            event(directory, 'references', '{}与{}图的主体构图差异较大，请核对姿态和裁切。'.format(
                VIEW_NAMES[first], VIEW_NAMES[second]), level='warning')
    record = {'views': records, 'duplicate_views': duplicates}
    write_json(report, record)
    return record


def evaluate(settings, directory, path, previous=None):
    with TemporaryDirectory(prefix='.evaluate-', dir=directory / '.pipeline') as scratch:
        command = [settings.blender, '--background', '--factory-startup', '--python-exit-code', '1',
                   '--python', str(WORKERS / 'asset.py'), '--', 'evaluate', str(directory), str(path)]
        if previous:
            command.append(str(previous))
        output = Path(scratch)
        try:
            run_tool(command, output, 600, directory)
        except WorkflowError:
            reason = output / 'error.json'
            if reason.is_file():
                error = json.loads(reason.read_text(encoding='utf-8'))
                raise WorkflowError(error['message'], error['code']) from None
            raise
        return json.loads((output / 'stage.json').read_text(encoding='utf-8'))


def candidate(settings, job, directory, prepared, persist, key, seed, resolution, stage, progress):
    models = directory / '.pipeline' / 'candidates'
    models.mkdir(exist_ok=True)
    path = models / (key + '.glb')
    checkpoint = job['details'].setdefault('precision_candidates', {}).setdefault(key, {})
    if checkpoint.get('evaluation') and complete_glb(path) and file_digest(path) == checkpoint.get('sha256'):
        return path, checkpoint['evaluation']
    if not complete_glb(path) or (checkpoint.get('sha256') and file_digest(path) != checkpoint['sha256']):
        if checkpoint.get('evaluation'):
            checkpoint.clear()
            persist()
        graph_path = models / (key + '.json')
        uploaded = {view: directory / row['image'] for view, row in prepared['views'].items()}
        if not graph_path.is_file():
            graph = settings.workflow(uploaded, job['models']['local_model'])
            graph['shape']['inputs']['seed'] = seed
            graph['volume']['inputs']['octree_resolution'] = resolution
            graph['mesh']['inputs']['subject_only'] = True
            graph['save']['inputs']['filename_prefix'] = 'fablespool/' + job['id'] + '/' + key
            write_json(graph_path, graph)
        started = time.monotonic()
        with GpuSample() as gpu:
            local_geometry(settings, job, directory, checkpoint, persist, destination=path, prepared=uploaded,
                           graph_path=graph_path, log_stage=stage, progress_range=progress)
        checkpoint.update(seconds=round(time.monotonic() - started, 1), peak_gpu_mib=gpu.peak)
    result = evaluate(settings, directory, path, directory / GLB_NAME if stage == 'refine' else None)
    checkpoint.update(evaluation=result, sha256=file_digest(path), seed=seed, resolution=resolution)
    persist()
    return path, result


def discard_comfy_copies(directory, identifier):
    # Managed ComfyUI uses this job-specific output subfolder. External servers own their own files.
    root = directory.parent.parent / 'comfy-runtime' / 'output' / 'fablespool'
    folder = root / identifier
    try:
        if root.is_dir() and folder.is_dir() and folder.resolve().parent == root.resolve():
            for path in folder.glob('*.glb'):
                if path.is_file() and not path.is_symlink():
                    path.unlink(missing_ok=True)
    except OSError:
        # The committed job copies are independent of the local provider's cache.
        return


def generate(settings, job, directory, prepared, persist):
    pipeline = directory / '.pipeline'
    report = pipeline / 'geometry-source.json'
    raw = directory / GLB_NAME
    if report.is_file() and complete_glb(raw):
        record = json.loads(report.read_text(encoding='utf-8'))
        if record.get('asset', {}).get('sha256') == file_digest(raw):
            return record
    best, winner, summaries = None, None, {}
    for index, seed in enumerate(SEEDS, 1):
        key = 'base-{}'.format(index)
        states = job['details'].get('precision_candidates', {})
        saved = states.get(key, {})
        if saved.get('discarded'):
            summaries[key] = saved.get('evaluation') or {'failure': saved['failure']}
            continue
        event(directory, 'geometry', '正在生成候选 {}/{}。'.format(index, len(SEEDS)), (index - 1) / len(SEEDS))
        try:
            path, result = candidate(settings, job, directory, prepared, persist, key, seed, 256, 'geometry',
                                     ((index - 1) / len(SEEDS), index / len(SEEDS)))
        except WorkflowError as error:
            if error.code != 'candidate_invalid':
                raise
            states = job['details']['precision_candidates']
            states[key].update(discarded=True, failure=str(error))
            summaries[key] = {'failure': str(error)}
            persist()
            (pipeline / 'candidates' / (key + '.glb')).unlink(missing_ok=True)
            event(directory, 'geometry', '候选 {} 校验失败。{}'.format(index, error), index / len(SEEDS), 'warning')
            continue
        summaries[key] = result
        score = result['score']
        event(directory, 'geometry', '候选 {} · 轮廓匹配 {:.0%}，{} 个连通部件。'.format(
            index, result['mean_iou'], result['components']), index / len(SEEDS))
        if best is None or score > best:
            losing = winner
            best, winner = score, key
            scratch = raw.with_suffix('.pending')
            shutil.copyfile(path, scratch)
            scratch.replace(raw)
            production_stage(settings, job, directory, 'geometry')
        else:
            losing = key
        if losing:
            states = job['details']['precision_candidates']
            states[losing]['discarded'] = True
            persist()
            (path.parent / (losing + '.glb')).unlink(missing_ok=True)
    if winner is None:
        raise WorkflowError('三个候选均未通过几何检查，请检查参考图后新建任务。', 'no_usable_candidates')
    path = pipeline / 'candidates' / (winner + '.glb')
    if not complete_glb(raw) or file_digest(raw) != file_digest(path):
        scratch = raw.with_suffix('.pending')
        shutil.copyfile(path, scratch)
        scratch.replace(raw)
    record = {'selected': winner, 'seed': job['details']['precision_candidates'][winner]['seed'],
              'candidate_scores': summaries, 'source': job['models']['geometry'], 'used_views': list(prepared['views']),
              'asset': {'path': GLB_NAME, 'sha256': file_digest(raw)}}
    graph = path.with_suffix('.json')
    if graph.is_file():
        record['workflow'] = {'path': graph.relative_to(directory).as_posix(), 'sha256': file_digest(graph)}
    write_json(report, record)
    event(directory, 'geometry', '选中 {}，依据多视角轮廓和初步拓扑检查。'.format(winner))
    path.unlink(missing_ok=True)
    discard_comfy_copies(directory, job['id'])
    return record


def refine(settings, job, directory, prepared, geometry, persist):
    pipeline = directory / '.pipeline'
    decision = pipeline / 'refinement.json'
    accepted = pipeline / 'refined.glb'
    if decision.is_file():
        record = json.loads(decision.read_text(encoding='utf-8'))
        if record.get('input_sha256') == geometry['asset']['sha256'] and (
                not record['applied'] or (complete_glb(accepted) and file_digest(accepted) == record['sha256'])):
            return record
    base = geometry['candidate_scores'][geometry['selected']]
    record = {'applied': False, 'method': 'keep_selected', 'base': base, 'input_sha256': geometry['asset']['sha256'],
              'reason': '轴向阶梯指标未达到重解码条件，保留已选网格。'}
    path = None
    if base['axial_surface_fraction'] >= .32:
        event(directory, 'refine', '检测到较多轴向面片，用相同种子试验 384 格重解码。', .08)
        try:
            path, revised = candidate(settings, job, directory, prepared, persist, 'dense', geometry['seed'],
                                      384, 'refine', (.08, .74))
        except WorkflowError as error:
            if error.code not in ('geometry_no_output', 'geometry_timeout', 'export_failed', 'candidate_invalid'):
                raise
            record['reason'] = '{} 保留已选网格。'.format(error)
        else:
            record['candidate'] = revised
            record['reason'] = '重解码候选的阶梯改善、参考轮廓或保形检查未达接纳条件，保留已选网格。'
            if (revised['axial_surface_fraction'] <= base['axial_surface_fraction'] - .025
                    and revised['components'] == base['components'] and revised['score'] >= base['score'] - .01
                    and all(iou >= base['silhouette_iou'][view] - .02 for view, iou in revised['silhouette_iou'].items())
                    and revised['surface_change']['passed']):
                scratch = accepted.with_suffix('.pending')
                shutil.copyfile(path, scratch)
                scratch.replace(accepted)
                record.update(applied=True, method='decode_384', sha256=file_digest(accepted),
                              reason='384 格重解码改善了轴向阶梯指标，经参考轮廓与双向曲面复核后采用。')
    write_json(decision, record)
    if path:
        path.unlink(missing_ok=True)
    discard_comfy_copies(directory, job['id'])
    event(directory, 'refine', record['reason'], .82)
    return record


def run_precision(settings, job, directory, enter, complete, persist):
    if not settings.blender:
        raise WorkflowError('请先配置 Blender 可执行文件。', 'tool_not_configured')
    enter('references')
    prepared = prepare_views(settings, job, directory)
    complete(prepared)
    enter('geometry')
    geometry = generate(settings, job, directory, prepared, persist)
    complete(geometry)
    enter('refine')
    refine(settings, job, directory, prepared, geometry, persist)
    complete(production_stage(settings, job, directory, 'refine'))
    for step in ('repair', 'review', 'prepare', 'output'):
        enter(step)
        complete(production_stage(settings, job, directory, step))
