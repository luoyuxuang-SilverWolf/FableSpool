"""Blender-side stages for the model production workflow."""

import json
import os
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import bmesh
import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fablespool.progress import event, preview_model_path, preview_path
from fablespool.artifacts import GLB_NAME, QUAD_FBX, file_digest, write_json
from fablespool.cloud_models import TRIPO_P2
from fablespool.part_assets import extract_parts
from fablespool.recipes import (
    REPAIR_POLICY, is_cloud_delivery, is_precision, is_print_delivery, repair_input_stage, stage_spec, uses_regional_repair,
)
from fablespool.workers import mesh_repair, quality


class AssetError(Exception):
    def __init__(self, message, code='asset_quality_failed', metrics=None):
        super().__init__(message)
        self.code = code
        self.metrics = metrics or {}


def mesh_parts():
    parts = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj.data.polygons]
    if not parts:
        raise AssetError('几何文件没有可用的网格，请重新生成几何。')
    return parts


def coordinates(obj):
    points = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get('co', points)
    return points.reshape(-1, 3)


def bounds(parts):
    arrays = [coordinates(obj) for obj in parts]
    low = np.min([array.min(axis=0) for array in arrays], axis=0)
    high = np.max([array.max(axis=0) for array in arrays], axis=0)
    if not np.isfinite([low, high]).all() or (high - low).min() <= 1e-8:
        raise AssetError('模型尺寸为空或含无效坐标。')
    return low, high


def activate(obj):
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def target_dimensions(task):
    return [task.get(key) for key in ('length_mm', 'width_mm', 'height_mm')]


def import_gltf(path):
    operator = bpy.ops.import_scene.gltf
    properties = operator.get_rna_type().properties
    options = {'disable_bone_shape': True} if 'disable_bone_shape' in properties else {}
    return operator(filepath=str(path), merge_vertices=True, **options)


def source_parts(run, task, source=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if task['kind'] == 'dimension':
        bpy.ops.wm.stl_import(filepath=str(run / '.pipeline' / 'cad' / 'part.stl'))
    elif source and source.suffix == '.fbx':
        if not source.is_file():
            raise AssetError('缺少 Tripo 原始 FBX，无法保留四边面。', 'cloud_source_missing')
        if 'FINISHED' not in bpy.ops.import_scene.fbx(filepath=str(source)):
            raise AssetError('无法读取 Tripo 原始 FBX。', 'invalid_geometry_file')
        if not any(face.loop_total == 4 for obj in mesh_parts() for face in obj.data.polygons):
            raise AssetError('Tripo 原始 FBX 中没有四边面。', 'invalid_geometry_file')
    else:
        import_gltf(source or run / 'raw.glb')
    return flatten_parts()


def flatten_parts():
    parts = mesh_parts()
    for obj in parts:
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = Matrix.Identity(4)
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        obj.data.transform(world)
        obj.modifiers.clear()
        obj.vertex_groups.clear()
    for obj in list(bpy.context.scene.objects):
        if obj not in parts:
            bpy.data.objects.remove(obj, do_unlink=True)
    return parts


def weld_seams(obj):
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        before = len(mesh.verts)
        bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=quality.SEAM_WELD_M)
        if before != len(mesh.verts):
            mesh.to_mesh(obj.data)
            obj.data.update()
        return before - len(mesh.verts)
    finally:
        mesh.free()


def assembly(run, task, source=None, stage='assembly'):
    parts = source_parts(run, task, source)
    part_report = None
    bundle = run / '.pipeline' / 'parts.zip'
    if task['kind'] == 'figurine' and bundle.is_file():
        reference = quality.combined(quality.capture(parts))
        try:
            parts, part_report = assembly_from_parts(bundle, reference)
        except (AssetError, RuntimeError, ValueError) as error:
            parts = source_parts(run, task)
            part_report = {'used': False, 'reason': str(error)[:280]}
            event(run, 'assembly', '部件包校验失败，已用主网格继续组装。', .20, 'warning')
    if stage == 'assembly' and not preview_path(run, 'geometry').is_file():
        snapshot(run, 'geometry', parts)
    event(run, stage, '已读入网格，正在对齐坐标和模型尺寸。', .35)
    low, high = bounds(parts)
    span = high - low
    uniform = task['height_mm'] / (1000 * span[2])
    factors = ([0.001] * 3 if task['kind'] == 'dimension' else
               [float(target / (1000 * size) if target is not None else uniform)
                for target, size in zip(target_dimensions(task), span)])
    origin = ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2])
    transform = Matrix.Diagonal((*factors, 1)) @ Matrix.Translation(-Vector(origin))
    for obj in parts:
        obj.data.transform(transform)

    # glTF may duplicate position vertices along UV/material/normal seams.
    # Join sub-micron duplicates before deciding what constitutes a loose part.
    seams = sum(weld_seams(obj) for obj in parts)
    if task['kind'] == 'figurine' and len(parts) == 1:
        activate(parts[0])
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.separate(type='LOOSE')
        bpy.ops.object.mode_set(mode='OBJECT')
    parts = mesh_parts()
    for index, obj in enumerate(parts, 1):
        if is_cloud_delivery(task) and task.get('material_mode') != 'original':
            obj.data.materials.clear()
        obj.name = 'Component {:02d}'.format(index)
        colors = ((.60, .74, .97, 1), (.76, .91, .47, 1), (.91, .65, .43, 1), (.41, .79, .73, 1))
        obj.color = colors[(index - 1) % len(colors)]
    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.unit_settings.length_unit = 'MILLIMETERS'
    return {'components': len(parts), 'source_to_meters': factors, 'origin': [float(value) for value in origin],
            'merged_seam_vertices': seams,
            **({'experimental_parts': part_report} if part_report else {})}


def assembly_from_parts(bundle, reference):
    with TemporaryDirectory(prefix='parts-', dir=os.environ['FABLE_OUTPUT_DIR']) as scratch:
        scratch = Path(scratch)
        manifest = extract_parts(bundle, scratch)
        rows = {row['id']: row for row in manifest['parts']}
        poses = {}

        def pose(identifier):
            if identifier not in poses:
                row = rows[identifier]
                relative = Matrix(row['transform'])
                poses[identifier] = pose(row['parent']) @ relative if row.get('parent') else relative
            return poses[identifier]

        bpy.ops.wm.read_factory_settings(use_empty=True)
        scale = Matrix.Scale(.001 if manifest['units'] == 'mm' else 1, 4)
        for identifier, row in sorted(rows.items()):
            existing = set(bpy.context.scene.objects)
            import_gltf(scratch / row['path'])
            meshes = [obj for obj in bpy.context.scene.objects if obj not in existing and obj.type == 'MESH'
                      and obj.data.polygons]
            if not meshes:
                raise ValueError('部件 {} 为空。'.format(identifier))
            for index, obj in enumerate(meshes, 1):
                transform = scale @ pose(identifier) @ obj.matrix_world
                obj.parent = None
                obj.matrix_world = transform
                obj.name = '{}.{:02d}'.format(identifier, index)
                obj['source_part'] = identifier
        parts = flatten_parts()
        combined = quality.combined(quality.capture(parts))
        comparison = quality.compare({'main': reference}, {'main': combined}, exact=True)
        if not comparison['passed']:
            raise ValueError('部件组合的姿态与主网格不一致。')
        return parts, {'used': True, 'part_ids': sorted(rows), 'comparison': comparison}


def rig_layout(profile, low, high):
    width, _, height = high - low
    center_y = float((low[1] + high[1]) / 2)
    def point(x, z):
        return (float(width * x), center_y, float(low[2] + height * z))

    if profile == 'rigid':
        return [('Root', point(0, 0), point(0, 0.4), None)]
    if profile == 'bust':
        return [('Torso', point(0, 0.05), point(0, 0.58), None),
                ('Neck', point(0, 0.58), point(0, 0.72), 'Torso'),
                ('Head', point(0, 0.72), point(0, 0.99), 'Neck')]

    bones = [('Hips', point(0, .46), point(0, .56), None),
             ('Spine', point(0, .56), point(0, .76), 'Hips'),
             ('Neck', point(0, .76), point(0, .85), 'Spine'),
             ('Head', point(0, .85), point(0, .99), 'Neck')]
    for side, sign in (('L', 1), ('R', -1)):
        bones.extend([
            ('UpperArm.' + side, point(sign * .16, .74), point(sign * .32, .70), 'Spine'),
            ('Forearm.' + side, point(sign * .32, .70), point(sign * .49, .67), 'UpperArm.' + side),
            ('Thigh.' + side, point(sign * .09, .48), point(sign * .11, .25), 'Hips'),
            ('Shin.' + side, point(sign * .11, .25), point(sign * .12, .05), 'Thigh.' + side),
        ])
    return bones


def skin_mesh(obj, armature, bones, height):
    groups = [obj.vertex_groups.new(name=name) for name, *_ in bones]
    if len(bones) == 1:
        groups[0].add(list(range(len(obj.data.vertices))), 1.0, 'REPLACE')
    else:
        points = coordinates(obj)
        start = np.array([head for _, head, _, _ in bones])
        lines = np.array([tail for _, _, tail, _ in bones]) - start
        line_norm = (lines * lines).sum(axis=1)
        for offset in range(0, len(points), 16000):
            delta = points[offset:offset + 16000, None, :] - start[None, :, :]
            projection = ((delta * lines).sum(axis=2) / line_norm).clip(0, 1)
            distances = ((delta - projection[:, :, None] * lines) ** 2).sum(axis=2)
            nearest = np.argsort(distances, axis=1)[:, :2]
            weights = 1 / (np.take_along_axis(distances, nearest, axis=1) + (height * .025) ** 2)
            share = np.rint(weights[:, 0] / weights.sum(axis=1) * 100).astype(int)
            amounts = np.stack((share, 100 - share), axis=1)
            for index, group in enumerate(groups):
                rows, cols = np.where(nearest == index)
                values = amounts[rows, cols]
                for weight in np.unique(values):
                    if weight:
                        group.add((rows[values == weight] + offset).tolist(), float(weight) / 100, 'REPLACE')
    obj.parent = armature
    modifier = obj.modifiers.new('Armature', 'ARMATURE')
    modifier.object = armature


def rigging(run, task, stage='rigging'):
    parts = mesh_parts()
    low, high = bounds(parts)
    plan = json.loads((run / 'plan.json').read_text(encoding='utf-8'))['plan']
    profile = plan['rig_profile']
    if profile not in ('rigid', 'bust', 'humanoid'):
        raise AssetError('Agent 计划中的绑定类型不可用。')
    bones = rig_layout(profile, low, high)
    armature = bpy.data.objects.new('Asset rig', bpy.data.armatures.new('Asset rig'))
    bpy.context.collection.objects.link(armature)
    activate(armature)
    bpy.ops.object.mode_set(mode='EDIT')
    for name, head, tail, parent in bones:
        bone = armature.data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
        if parent:
            bone.parent = armature.data.edit_bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    event(run, stage, '已定位 {} 根骨骼，正在为网格分配权重。'.format(len(bones)), .30)
    for obj in parts:
        skin_mesh(obj, armature, bones, float(high[2] - low[2]))
    armature.show_in_front = True
    return {'profile': profile, 'bones': [name for name, *_ in bones], 'bound_components': len(parts)}


def rebuild_surface(parts, resolution, affected):
    low, high = bounds(parts)
    voxel = float((high - low).max()) / resolution
    skipped = []
    for obj in parts:
        if obj.name not in affected:
            continue
        if float(np.ptp(coordinates(obj), axis=0).min()) < 3 * voxel:
            skipped.append(obj.name)
            continue
        armature = obj.parent
        activate(obj)
        if armature and armature.type == 'ARMATURE':
            obj.modifiers.clear()
            obj.vertex_groups.clear()
        obj.data.remesh_voxel_size = voxel
        obj.data.remesh_voxel_adaptivity = 0
        if 'FINISHED' not in bpy.ops.object.voxel_remesh() or not obj.data.polygons:
            raise AssetError('体素重建未生成可用的曲面。', 'asset_topology')
        if armature and armature.type == 'ARMATURE':
            bones = [(bone.name, tuple(bone.head_local), tuple(bone.tail_local), None) for bone in armature.data.bones]
            skin_mesh(obj, armature, bones, float(high[2] - low[2]))
    return round(voxel * 1000, 5), skipped


def fill_small_holes(mesh, height_m, *, max_sides=6):
    unseen = {edge for edge in mesh.edges if edge.is_boundary}
    openings = []
    while unseen:
        first = unseen.pop()
        edges, ring = [first], {first}
        while edges:
            current = edges.pop()
            for vertex in current.verts:
                for adjacent in vertex.link_edges:
                    if adjacent in unseen:
                        unseen.remove(adjacent)
                        ring.add(adjacent)
                        edges.append(adjacent)
        vertices = {vertex for edge in ring for vertex in edge.verts}
        if (not 3 <= len(ring) <= max_sides or len(vertices) != len(ring)
                or any(sum(edge in ring for edge in vertex.link_edges) != 2 for vertex in vertices)):
            continue
        points = np.array([tuple(vertex.co) for vertex in vertices])
        low, high = points.min(axis=0), points.max(axis=0)
        if float(np.linalg.norm(high - low)) > min(height_m * .025, .003):
            continue
        result = bmesh.ops.holes_fill(mesh, edges=list(ring), sides=max_sides)
        if result['faces']:
            openings.append({'edge_count': len(ring), 'bounds_m': [low.tolist(), high.tolist()]})
    return openings


def close_required(task):
    return (task['kind'] == 'dimension' or is_print_delivery(task)
            or any(word in task['description'] for word in ('闭合', '水密', '无非流形')))


def measure_parts(parts, surfaces):
    records = {obj.name: quality.topology(obj) for obj in parts}
    intersection = quality.inspect_intersections(surfaces)
    for name, row in records.items():
        row['self_intersections'] = (intersection['by_part'][name]
                                     if intersection['status'] != 'incomplete' else None)
    return records, intersection


def repair_resume(pipeline, input_hash):
    try:
        record = json.loads((pipeline / 'repair-progress.json').read_text(encoding='utf-8'))
        digest = record['checkpoint_sha256']
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            return None
        checkpoint = pipeline / ('repair-progress-' + digest + '.blend')
        if (record['policy'] == REPAIR_POLICY and record['input_sha256'] == input_hash
                and digest == file_digest(checkpoint)):
            return record, checkpoint
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return None


def repair_counts(topology, intersections):
    keys = ('boundary_edges', 'nonmanifold_edges', 'nonmanifold_vertices', 'degenerate_faces', 'inconsistent_normals')
    return {'intersections': intersections['found_pairs'],
            **{key: sum(row[key] for row in topology.values()) for key in keys}}


def regional_repair(run, parts, baseline, original, original_intersections, target, tolerance,
                    height_m, progress, expanded):
    pipeline = run / '.pipeline'
    filled = progress['filled_openings']
    topology, intersections = measure_parts(parts, quality.capture(parts))
    counts = repair_counts(topology, intersections)

    def accept(label):
        nonlocal counts
        candidate = quality.capture(parts)
        revised, scan = measure_parts(parts, candidate)
        measured = repair_counts(revised, scan)
        if (scan['status'] == 'incomplete' or measured == counts
                or any(measured[key] > value for key, value in counts.items())):
            return False
        if (any(original[name]['components'] != revised[name]['components'] for name in original)
                or any(pair not in original_intersections['contacts'] for pair in scan['contacts'])
                or not quality.measured_dimensions(candidate, target, tolerance)['dimensions_passed']
                or not quality.compare(baseline, candidate, filled)['passed']):
            return False
        rounds = [*progress['rounds'], {'action': label, 'before': counts, 'after': measured}]
        with TemporaryDirectory(prefix='.repair-progress-', dir=pipeline) as temporary:
            checkpoint = Path(temporary) / 'progress.blend'
            bpy.ops.wm.save_as_mainfile(filepath=str(checkpoint), copy=True)
            digest = file_digest(checkpoint)
            previous = progress.get('checkpoint_sha256')
            checkpoint.replace(pipeline / ('repair-progress-' + digest + '.blend'))
            progress.update(rounds=rounds, checkpoint_sha256=digest)
            write_json(pipeline / 'repair-progress.json', progress)
            if previous and previous != digest:
                try:
                    (pipeline / ('repair-progress-' + previous + '.blend')).unlink(missing_ok=True)
                except OSError:
                    pass
        event(run, 'repair', '{}通过保形复测 · 自交 {} → {}，边界边 {} → {}，非流形边 {} → {}。'.format(
            label, counts['intersections'], measured['intersections'], counts['boundary_edges'], measured['boundary_edges'],
            counts['nonmanifold_edges'], measured['nonmanifold_edges']), min(.80, .52 + len(rounds) * .05))
        counts = measured
        return True

    for obj in parts:
        issues = topology[obj.name]
        if any(issues[key] for key in ('self_intersections', 'nonmanifold_edges', 'nonmanifold_vertices')):
            close_boundary = None
            if expanded and issues['boundary_edges']:
                close_boundary = lambda mesh: fill_small_holes(mesh, height_m, max_sides=12)
            mesh_repair.refine_print_mesh(obj, accept, height_m, expanded=expanded, close_boundary=close_boundary)


def repair(run, task, *, expanded=False):
    parts = mesh_parts()
    method, voxel_mm, protected = 'cleanup', None, []
    closed = close_required(task)
    precision = is_precision(task)
    regional = uses_regional_repair(task)
    pipeline = run / '.pipeline'
    input_hash = file_digest(pipeline / (repair_input_stage(task) + '.blend'))
    event(run, 'repair', '正在测量源网格的曲面、连通结构和拓扑。', .12)
    baseline = quality.capture(parts)
    original, intersections_before = measure_parts(parts, baseline)
    contacts_before = intersections_before['contacts']
    target, tolerance = target_dimensions(task), task['tolerance_mm']
    height_m = quality.measured_dimensions(baseline, target, tolerance)['dimensions_mm'][2] / 1000
    actions = {'voxel_fine': 384, 'voxel_medium': 256, 'voxel_dense': 512}
    recovery = pipeline / 'recovery.json'
    if not regional and recovery.is_file() and task['kind'] == 'figurine' and closed:
        decision = json.loads(recovery.read_text(encoding='utf-8'))
        selected, affected = decision.get('action'), decision.get('metrics', {}).get('nonmanifold_parts', [])
        if selected in actions and affected:
            method = selected
            event(run, 'repair', '以 {} 格重建有缺陷的部件。'.format(actions[method]), .30)
            voxel_mm, protected = rebuild_surface(parts, actions[method], affected)
    progress_resume = repair_resume(pipeline, input_hash) if regional else None
    resumed = None
    if progress_resume:
        resumed, checkpoint = progress_resume
        bpy.ops.wm.open_mainfile(filepath=str(checkpoint))
        parts = mesh_parts()
        event(run, 'repair', '已载入通过保护检查的定尺网格，处理剩余缺陷。', .46)
    else:
        event(run, 'repair', '正在清理局部拓扑，保护独立部件和原有孔位。', .46)
    removed, filled = (resumed['removed_vertices'], resumed['filled_openings']) if resumed else (0, {})
    for obj in () if resumed else parts:
        mesh = bmesh.new()
        try:
            mesh.from_mesh(obj.data)
            count = len(mesh.verts)
            if method == 'cleanup':
                bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=quality.SEAM_WELD_M)
                if precision and original[obj.name]['degenerate_faces']:
                    bmesh.ops.dissolve_degenerate(mesh, edges=list(mesh.edges), dist=.00000025)
            degenerate = [face for face in mesh.faces if face.calc_area() <= 1e-15]
            if degenerate:
                bmesh.ops.delete(mesh, geom=degenerate, context='FACES_ONLY')
            loose = [vertex for vertex in mesh.verts if not vertex.link_faces]
            if loose:
                bmesh.ops.delete(mesh, geom=loose, context='VERTS')
            removed += count - len(mesh.verts)
            if closed and task['kind'] == 'figurine':
                filled[obj.name] = fill_small_holes(mesh, height_m)
            bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
            mesh.to_mesh(obj.data)
            obj.data.update()
        finally:
            mesh.free()
    progress = None
    if regional:
        progress = resumed or {'policy': REPAIR_POLICY, 'input_sha256': input_hash, 'filled_openings': filled,
                               'removed_vertices': removed, 'rounds': []}
        event(run, 'repair', '正在定位剩余自交和非流形区域。', .51)
        regional_repair(run, parts, baseline, original, intersections_before, target, tolerance, height_m, progress, expanded)
        if progress['rounds']:
            method = 'regional_repair'
    event(run, 'repair', '正在独立复核候选曲面、尺寸与部件。', .84 if regional else .62)
    try:
        candidate = quality.capture(parts)
        fidelity = quality.compare(baseline, candidate, filled, exact=task['kind'] == 'dimension')
    except ValueError as error:
        raise AssetError(str(error), 'asset_fidelity_failed', {'repair_method': method,
                         'repair_issue': 'surface_drift'}) from None
    revised, intersections_after = measure_parts(parts, candidate)
    contacts_after = intersections_after['contacts']
    dimension = quality.measured_dimensions(candidate, target, tolerance)
    totals = {key: sum(item[key] for item in revised.values())
              for key in ('nonmanifold_edges', 'nonmanifold_vertices', 'boundary_edges', 'degenerate_faces')}
    nonmanifold_parts = [name for name, row in revised.items() if row['nonmanifold_edges'] or row['nonmanifold_vertices']]
    connectivity = [name for name in revised if original[name]['components'] != revised[name]['components']]
    report = {'quality_schema': 1, 'input_sha256': input_hash,
              'passed': False, **totals, **dimension, 'closed_required': closed, 'repair_method': method,
              'voxel_mm': voxel_mm, 'thin_components_preserved': protected, 'filled_openings': filled,
              'removed_vertices': removed, 'faces': sum(len(obj.data.polygons) for obj in parts),
              'topology_before': original, 'topology_after': revised, 'fidelity': fidelity,
              'contacts_before': contacts_before, 'contacts_after': contacts_after,
              'connectivity_changed': connectivity,
              'nonmanifold_parts': nonmanifold_parts,
              'intersections_before': intersections_before, 'intersection_check': intersections_after,
              **({'repair_rounds': progress['rounds']} if progress else {})}

    def repair_failure(message, code, issue):
        if regional:
            affected = {name for pair in intersections_after['contacts'] for name in pair}
            affected.update(name for name, row in revised.items() if row['self_intersections'] or row['nonmanifold_edges']
                            or row['nonmanifold_vertices'])
            report['repair_feedback'] = {
                'policy': REPAIR_POLICY, 'expanded': expanded, 'can_continue': not expanded
                and issue in ('self_intersections', 'open_boundaries', 'nonmanifold'),
                'has_checkpoint': bool(progress['rounds']),
                'before': repair_counts(original, intersections_before),
                'remaining': repair_counts(revised, intersections_after),
                'markers': mesh_repair.defect_markers([part for part in parts if part.name in affected], candidate),
            }
        return AssetError(message, code, {**report, 'repair_issue': issue})

    if task['kind'] == 'dimension' and task.get('hole_mm'):
        report['bore'] = quality.measure_bore(quality.combined(candidate), task['hole_mm'], tolerance)
        if not report['bore']['passed']:
            raise AssetError('尺寸件的中心通孔超出公差。', 'asset_fidelity_failed', {**report, 'repair_issue': 'bore'})
    if connectivity or any(pair not in contacts_before for pair in contacts_after):
        raise repair_failure('候选改变了部件的连接或接触关系。', 'asset_fidelity_failed', 'connectivity')
    if not dimension['dimensions_passed']:
        raise repair_failure('模型尺寸超出任务指定公差，请检查来源几何。', 'asset_fidelity_failed', 'dimensions')
    if not fidelity['passed']:
        raise repair_failure('候选网格偏离原曲面，超过保形阈值。', 'asset_fidelity_failed', 'surface_drift')
    if totals['degenerate_faces']:
        raise repair_failure('仍有 {} 个退化面。'.format(totals['degenerate_faces']), 'asset_topology', 'degenerate_faces')
    if closed:
        pairs = (intersections_after['found_pairs'] if is_print_delivery(task) or task['kind'] == 'dimension'
                 else sum(intersections_after['by_part'].values()))
        checks = (
            (pairs, 'self_intersections', '局部修复后仍发现 {} 对相交的三角面。'.format(pairs)),
            (intersections_after['status'] == 'incomplete', 'inspection_incomplete', '自交检测达到时限，请分件后复核。'),
            (totals['boundary_edges'], 'open_boundaries', '局部补洞后仍有 {} 条边界边。'.format(totals['boundary_edges'])),
            (totals['nonmanifold_edges'] or totals['nonmanifold_vertices'], 'nonmanifold',
             '仍有 {} 条非流形边、{} 个非流形顶点。'.format(totals['nonmanifold_edges'], totals['nonmanifold_vertices'])),
            (any(item['inconsistent_normals'] for item in revised.values()), 'normals', '仍有法线不一致的面。'),
        )
        for present, issue, message in checks:
            if present:
                raise repair_failure(message, 'asset_topology', issue)
    if precision or is_cloud_delivery(task):
        return {**report, 'passed': True}
    event(run, 'repair', '几何复核通过，正在展开 UV 并检查骨骼权重。', .78)
    for obj in parts:
        activate(obj)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.smart_project(island_margin=.015)
        bpy.ops.object.mode_set(mode='OBJECT')
        if not quality.valid_uv(obj) or not quality.valid_weights(obj):
            raise AssetError('几何修复后出现无效 UV 或绑定权重。', 'asset_quality_failed', report)
    return {**report, 'passed': True, 'uv_components': len(parts), 'binding_passed': True}


TILES = ('front', 'back', 'left', 'right', 'top', 'bottom')


def uv_projection(index, points):
    x, y, z = points[:, 0], points[:, 1], points[:, 2]
    return ((x, z), (1 - x, z), (1 - y, z), (y, z), (x, y), (1 - x, y))[index]


def texture(run, task, output, stage='texture'):
    parts = mesh_parts()
    low, high = bounds(parts)
    tile, padding = 512, 4
    atlas = np.ones((tile * 3, tile * 2, 4), dtype=np.float32)
    atlas[:, :, :3] = (.44, .47, .51)
    event(run, stage, '正在把参考图投影到纹理图集。', .46)
    for index, view in enumerate(TILES):
        reference = task['source_views'].get(view)
        if not reference:
            continue
        foreground = run / '.pipeline' / 'geometry-refs' / (view + '.png')
        source = bpy.data.images.load(str(foreground if foreground.is_file() else run / reference), check_existing=False)
        source.scale(tile, tile)
        pixels = np.empty(tile * tile * 4, dtype=np.float32)
        source.pixels.foreach_get(pixels)
        pixels = pixels.reshape(tile, tile, 4)
        row, col = divmod(index, 2)
        area = atlas[row * tile:(row + 1) * tile, col * tile:(col + 1) * tile]
        alpha = pixels[:, :, 3:4]
        area[:, :, :3] = pixels[:, :, :3] * alpha + area[:, :, :3] * (1 - alpha)
        bpy.data.images.remove(source)

    image = bpy.data.images.new('Reference texture atlas', width=tile * 2, height=tile * 3, alpha=True)
    image.pixels.foreach_set(atlas.ravel())
    image.filepath_raw = str(output / 'texture.png')
    image.file_format = 'PNG'
    image.save()
    image.pack()
    material = bpy.data.materials.new('Asset color'); material.use_nodes = True
    nodes = material.node_tree.nodes
    shader = nodes.get('Principled BSDF')
    map_node = nodes.new('ShaderNodeUVMap'); map_node.uv_map = 'Reference atlas'
    texture_node = nodes.new('ShaderNodeTexImage'); texture_node.image = image
    material.node_tree.links.new(map_node.outputs['UV'], texture_node.inputs['Vector'])
    material.node_tree.links.new(texture_node.outputs['Color'], shader.inputs['Base Color'])
    nodes.active = texture_node
    event(run, stage, '贴图已生成，正在映射各个面的 UV。', .62)

    for obj in parts:
        mesh = obj.data
        uv = mesh.uv_layers.new(name='Reference atlas')
        mesh.uv_layers.active = uv
        points = ((coordinates(obj) - low) / (high - low)).clip(0, 1)
        loop_verts = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get('vertex_index', loop_verts)
        normals = np.empty(len(mesh.polygons) * 3, dtype=np.float32).reshape(-1, 3)
        mesh.polygons.foreach_get('normal', normals.ravel())
        axis = np.abs(normals).argmax(axis=1)
        positive = normals[np.arange(len(normals)), axis] >= 0
        face_tiles = np.array([2, 0, 5])[axis] + positive * np.array([1, 1, -1])[axis]
        totals = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get('loop_total', totals)
        loop_tiles = np.repeat(face_tiles, totals)
        mapped = np.empty((len(loop_verts), 2), dtype=np.float32)
        for index in range(len(TILES)):
            mask = loop_tiles == index
            u, v = uv_projection(index, points[loop_verts[mask]])
            row, col = divmod(index, 2)
            span = tile - 2 * padding - 1
            mapped[mask, 0] = (col * tile + padding + u * span) / (tile * 2)
            mapped[mask, 1] = (row * tile + padding + v * span) / (tile * 3)
        uv.data.foreach_set('uv', mapped.ravel())
        mesh.materials.clear()
        mesh.materials.append(material)
    return {'method': 'reference_projection', 'size': [tile * 2, tile * 3],
            'reference_views': list(task['source_views']), 'neutral_views': [view for view in TILES if view not in task['source_views']]}


def render_views(directory, parts, views, resolution, color, rig=False):
    low, high = bounds(parts)
    target = Vector((low + high) / 2)
    span = float((high - low).max())
    scene = bpy.data.scenes.new('FableSpool render')
    for part in parts:
        scene.collection.objects.link(part)
    parents = {part.parent for part in parts if part.parent}
    for parent in parents:
        scene.collection.objects.link(parent)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = color
    scene.render.resolution_x = scene.render.resolution_y = resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    camera = bpy.data.objects.new('Asset preview camera', bpy.data.cameras.new('Asset preview camera'))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = span * 1.22
    camera.data.clip_start = .0001
    camera.data.clip_end = max(10, span * 8)
    try:
        for name, direction in views:
            camera.location = target + Vector(direction) * span * 3
            camera.rotation_euler = (target - camera.location).to_track_quat('-Z', 'Y').to_euler()
            path = directory / (name + '.png')
            scene.render.filepath = str(path)
            bpy.ops.render.render(scene=scene.name, write_still=True)
            if rig:
                draw_bones(path, scene, camera, parents)
    finally:
        camera_data = camera.data
        bpy.data.objects.remove(camera, do_unlink=True)
        bpy.data.cameras.remove(camera_data)
        bpy.data.scenes.remove(scene)


def draw_bones(path, scene, camera, parents):
    image = bpy.data.images.load(str(path), check_existing=False)
    width, height = image.size[:]
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(height, width, 4)
    for parent in parents:
        for bone in parent.data.bones:
            head, tail = (world_to_camera_view(scene, camera, parent.matrix_world @ point)
                          for point in (bone.head_local, bone.tail_local))
            length = max(2, round(max(abs(tail.x - head.x) * width, abs(tail.y - head.y) * height)))
            x = np.rint(np.linspace(head.x, tail.x, length) * (width - 1)).astype(int).clip(2, width - 3)
            y = np.rint(np.linspace(head.y, tail.y, length) * (height - 1)).astype(int).clip(2, height - 3)
            for dx, dy in ((0, 0), (0, 1), (1, 0), (0, -1), (-1, 0)):
                pixels[y + dy, x + dx, :3] = (.65, .95, .28)
    image.pixels.foreach_set(pixels.ravel())
    image.save()
    bpy.data.images.remove(image)


def snapshot(run, step, parts):
    path = preview_path(run, step)
    pending = '.' + step
    color = {'assembly': 'OBJECT', 'texture': 'TEXTURE'}.get(step, 'MATERIAL')
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        render_views(path.parent, parts, [(pending, (0, -1, 0))], 448, color, rig=step == 'rigging')
        (path.parent / (pending + '.png')).replace(path)
        event(run, step, '模型视窗已更新。')
    except (OSError, RuntimeError, ValueError) as error:
        event(run, step, '阶段预览暂不可用（{}）。'.format(type(error).__name__), level='warning')
    snapshot_model(run, step)


def snapshot_model(run, step):
    path = preview_model_path(run, step)
    pending = path.with_name('.' + path.name)
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        textured = step == 'texture'
        exported = bpy.ops.export_scene.gltf(
            filepath=str(pending), export_format='GLB', export_animations=False,
            export_skins=step == 'rigging', export_texcoords=textured,
            export_materials='EXPORT' if textured else 'NONE',
        )
        if 'FINISHED' not in exported or not pending.stat().st_size:
            raise ValueError('empty preview mesh')
        pending.replace(path)
    except (OSError, RuntimeError, ValueError, TypeError) as error:
        event(run, step, '阶段 3D 预览暂不可用（{}）。'.format(type(error).__name__), level='warning')


def image_textured_parts(parts):
    return [obj for obj in parts if any(material and material.use_nodes and any(
        node.type == 'TEX_IMAGE' and node.image for node in material.node_tree.nodes) for material in obj.data.materials)]


def digital_checks(parts, task):
    material = task.get('material_mode')
    textured = image_textured_parts(parts)
    uv = all(quality.valid_uv(obj, unit_bounds=material != 'original') for obj in textured)
    bound = bool(task.get('bind_rig'))
    binding = all(quality.valid_weights(obj) for obj in parts) if bound else not any(
        modifier.type == 'ARMATURE' for obj in parts for modifier in obj.modifiers)
    textures_ok = {'geometry': not textured, 'original': bool(textured),
                   'reference': len(textured) == len(parts)}[material]
    return {'mesh_count': len(parts), 'material_mode': material, 'textured_meshes': len(textured),
            'uv_passed': uv, 'binding_requested': bound, 'binding_passed': binding,
            'material_passed': textures_ok, 'passed': uv and binding and textures_ok}


def verify_export(output, original, task, expected_components, model):
    path = output / model
    is_stl = model.endswith('.stl')
    try:
        if is_stl:
            surface, report = quality.verify_stl(
                path, original, expected_components,
                check_intersections=is_print_delivery(task) or is_precision(task) or task['kind'] == 'dimension')
        else:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            if 'FINISHED' not in import_gltf(str(path)):
                raise ValueError('文件无法重新载入。')
            parts = mesh_parts()
            surface = quality.combined(quality.capture(parts))
            report = {'fidelity': quality.compare({'delivery': original}, {'delivery': surface}, exact=True)}
        dimension = quality.measured_dimensions({'delivery': surface}, target_dimensions(task), task['tolerance_mm'])
        report.update(**dimension, units='mm' if is_stl else 'm', passed=False)
        if not dimension['dimensions_passed'] or not report['fidelity']['passed']:
            raise AssetError(model + ' 回读尺寸、姿态或曲面不一致。', 'export_quality_failed', report)
        if task['kind'] == 'dimension' and task.get('hole_mm'):
            report['bore'] = quality.measure_bore(surface, task['hole_mm'], task['tolerance_mm'])
            if not report['bore']['passed']:
                raise AssetError(model + ' 回读中心通孔超出公差。', 'export_quality_failed', report)
        if is_stl:
            if not report['matched'] or report['degenerate_faces'] or (close_required(task) and not report['closed']):
                raise AssetError('STL 回读拓扑或部件数量与通过的母版不一致。', 'export_quality_failed', report)
            inspection = report['intersection_check']
            if close_required(task) and inspection and inspection['status'] != 'clear':
                message = ('STL 回读发现相交的三角面。' if inspection['found_pairs'] else
                           'STL 回读的自交检测达到时限，无法确认通过。')
                raise AssetError(message, 'export_quality_failed', report)
        elif model == 'asset.glb':
            if is_cloud_delivery(task):
                checks = digital_checks(parts, task)
                report['digital'] = checks
                if not checks['passed']:
                    raise AssetError('GLB 回读的材质、UV 或绑定与交付选项不一致。', 'export_quality_failed', report)
            else:
                report.update(meshes=len(parts), texture=len(image_textured_parts(parts)) == len(parts),
                              binding=all(quality.valid_weights(obj) for obj in parts),
                              uv=all(quality.valid_uv(obj) for obj in parts))
                if not all(report[key] for key in ('texture', 'binding', 'uv')):
                    raise AssetError('GLB 回读缺少有效纹理、UV 或绑定。', 'export_quality_failed', report)
        return {**report, 'passed': True}
    except (RuntimeError, ValueError, OSError) as error:
        raise AssetError(model + ' 回读失败。', 'export_quality_failed',
                         {'reason': str(error)[:350]}) from None


def export_asset(run, output, task):
    parts = mesh_parts()
    precision = is_precision(task)
    cloud_delivery = is_cloud_delivery(task)
    printing = is_print_delivery(task)
    digital = cloud_delivery and not printing
    material = task.get('material_mode')
    textured = not printing and (not digital or material != 'geometry')
    binding = not printing and (not digital or task.get('bind_rig', False))
    copies_texture = not printing and (not digital or material == 'reference')
    if digital:
        checks = digital_checks(parts, task)
        if not checks['passed']:
            raise AssetError('模型的原贴图、UV 或骨骼绑定未达到所选交付要求。', 'export_quality_failed', checks)
    elif not printing and any(not quality.valid_uv(obj) for obj in parts):
        raise AssetError('最终纹理 UV 缺失或越界。', 'export_quality_failed')
    original = quality.combined(quality.capture(parts))
    components = sum(quality.topology(obj)['components'] for obj in parts)
    glb = 'preview.glb' if printing else 'asset.glb'
    result = bpy.ops.export_scene.gltf(filepath=str(output / glb), export_format='GLB',
                                        export_skins=binding, export_texcoords=textured,
                                        export_materials='EXPORT' if textured else 'NONE')
    if 'FINISHED' not in result:
        raise AssetError('Blender 未完成 GLB 资产导出。')
    event(run, 'output', 'GLB 已导出，正在写入三向模型预览。' if digital else 'GLB 已导出，正在写入 STL 和三向模型预览。', .42)
    files = [glb, 'quality.json']
    if not digital:
        bpy.ops.object.select_all(action='DESELECT')
        for obj in parts:
            obj.select_set(True)
        stl = bpy.ops.wm.stl_export(filepath=str(output / 'model.stl'), export_selected_objects=True,
                                   global_scale=1000, ascii_format=False)
        if 'FINISHED' not in stl:
            raise AssetError('Blender 未完成 STL 导出。', 'export_quality_failed')
        files.append('model.stl')
    render_views(output, parts, [('front', (0, -1, 0)), ('left', (-1, 0, 0)), ('back', (0, 1, 0))],
                 512, 'TEXTURE' if textured else 'MATERIAL')
    if not printing:
        if copies_texture:
            shutil.copyfile(run / '.pipeline' / 'texture.png', output / 'texture.png')
            files.append('texture.png')
        if digital and material == 'original':
            bpy.ops.file.pack_all()
        bpy.ops.wm.save_as_mainfile(filepath=str(output / 'model.blend'))
        files.append('model.blend')
    if cloud_delivery:
        report_stages = [name for name, _ in stage_spec(task)[2:-1]]
    else:
        report_stages = ('references', 'refine', 'repair', 'review', 'prepare') if precision else (
            'assembly', 'rigging', 'repair', 'texture')
    reports = {stage: json.loads((run / '.pipeline' / (stage + '.json')).read_text(encoding='utf-8'))
               for stage in report_stages}
    event(run, 'output', '正在回读输出的 GLB。' if digital else '正在回读输出的 GLB 和 STL。', .76)
    mesh_files = (glb,) if digital else ('model.stl', glb)
    readback = {name: verify_export(output, original, task, components, name) for name in mesh_files}
    attempts = run / '.pipeline' / 'repair-attempts.json'
    if attempts.is_file():
        reports['repair_attempts'] = json.loads(attempts.read_text(encoding='utf-8'))
    provenance = run / '.pipeline' / 'geometry-source.json'
    if provenance.is_file():
        reports['geometry_source'] = json.loads(provenance.read_text(encoding='utf-8'))
    reports['delivery'] = {'passed': True, 'files': readback}
    save_json(output / 'quality.json', reports)
    event(run, 'output', '最终 GLB 已通过回读检查。' if digital else '最终 GLB 与 STL 已通过回读检查。', .96)
    return {'files': files, 'quality_passed': True}


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    step, directory, *args = sys.argv[sys.argv.index('--') + 1:]
    run = Path(directory)
    output = Path(os.environ['FABLE_OUTPUT_DIR'])
    if step == 'quad_preview':
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.fbx(filepath=str(run / QUAD_FBX))
        parts = mesh_parts()
        if not any(face.loop_total == 4 for obj in parts for face in obj.data.polygons):
            raise AssetError('Tripo 返回的 FBX 中没有四边面。', 'invalid_geometry_file')
        bpy.ops.export_scene.gltf(filepath=str(output / GLB_NAME), export_format='GLB')
        return
    task = json.loads((run / 'task.json').read_text(encoding='utf-8'))['request']
    precision = is_precision(task)
    cloud_delivery = is_cloud_delivery(task)
    if step == 'evaluate':
        from fablespool.workers.precision_checks import assess, compare_refinement
        try:
            objects = source_parts(run, task, Path(args[0]))
            for obj in objects:
                weld_seams(obj)
            proposed = quality.combined(quality.capture(objects))
            report = assess(run, proposed, [quality.topology(obj) for obj in objects])
            if len(args) == 2:
                baseline = quality.combined(quality.capture(source_parts(run, task, Path(args[1]))))
                report['surface_change'] = compare_refinement(baseline, proposed, task['height_mm'])
        except (AssetError, ValueError) as error:
            save_json(output / 'error.json', {'message': str(error), 'code': 'candidate_invalid'})
            raise
        save_json(output / 'stage.json', report)
        return
    previous = {'rigging': 'assembly', 'repair': 'rigging', 'texture': 'repair', 'output': 'texture'}
    if precision:
        previous = {'repair': 'refine', 'review': 'repair', 'prepare': 'review', 'output': 'prepare'}
    elif cloud_delivery:
        stages = [name for name, _ in stage_spec(task)[2:]]
        previous = dict(zip(stages[1:], stages))
    if step == 'repair' and not precision:
        source = run / ('raw.glb' if task['kind'] == 'figurine' else '.pipeline/cad/part.stl')
        if source.is_file() and not preview_path(run, 'geometry').is_file():
            snapshot(run, 'geometry', source_parts(run, task))
        for older in (('assembly',) if cloud_delivery else ('assembly', 'rigging')):
            checkpoint = run / '.pipeline' / (older + '.blend')
            if checkpoint.is_file() and not preview_path(run, older).is_file():
                bpy.ops.wm.open_mainfile(filepath=str(checkpoint))
                snapshot(run, older, mesh_parts())
    if step in previous:
        bpy.ops.wm.open_mainfile(filepath=str(run / '.pipeline' / (previous[step] + '.blend')))
    quad_source = run / QUAD_FBX if cloud_delivery and not is_print_delivery(task) and task.get('cloud_model') == TRIPO_P2 else None
    steps = {'assembly': lambda: assembly(run, task, quad_source), 'rigging': lambda: rigging(run, task),
             'repair': lambda: repair(run, task, expanded='expanded' in args), 'texture': lambda: texture(run, task, output),
             'output': lambda: export_asset(run, output, task)}
    if precision:
        def show_candidate():
            source_parts(run, task)
            return {'raw_glb': 'raw.glb'}

        def load_refinement():
            decision = json.loads((run / '.pipeline' / 'refinement.json').read_text(encoding='utf-8'))
            source = run / '.pipeline' / 'refined.glb' if decision['applied'] else None
            return {**decision, 'assembly': assembly(run, task, source, 'refine')}

        def review():
            from fablespool.workers.precision_checks import silhouette_scores
            event(run, 'review', '正在复核参考轮廓与尺寸，并整理需要目视确认的细节。', .28)
            surfaces = quality.capture(mesh_parts())
            dimensions = quality.measured_dimensions(surfaces, target_dimensions(task), task['tolerance_mm'])
            overlap = silhouette_scores(run, quality.combined(surfaces))
            checks = json.loads((run / 'plan.json').read_text(encoding='utf-8'))['plan']['checks']
            if not dimensions['dimensions_passed']:
                raise AssetError('复核尺寸超出任务公差。', 'asset_fidelity_failed', dimensions)
            return {**dimensions, 'silhouette_iou': overlap, 'requested_checks': checks,
                    'detail_verification': 'reference_silhouettes_and_surface_preservation'}

        def prepare():
            if task['delivery'] == 'print':
                event(run, 'prepare', '已准备无纹理打印网格和灰模预览。', .75)
                return {'delivery': 'print', 'components': len(mesh_parts()), 'digital_assets': False}
            bindings = rigging(run, task, 'prepare')
            refs = json.loads((run / '.pipeline' / 'references.json').read_text(encoding='utf-8'))['views']
            material = texture(run, {**task, 'source_views': {view: task['source_views'][view] for view in refs}},
                               output, 'prepare')
            if any(not quality.valid_uv(obj) or not quality.valid_weights(obj) for obj in mesh_parts()):
                raise AssetError('数字资产的 UV 或骨骼权重检查失败。')
            return {'delivery': 'digital', 'rigging': bindings, 'texture': material}

        steps.update(geometry=show_candidate, refine=load_refinement, review=review, prepare=prepare)
    try:
        record = steps[step]()
        if step != 'output':
            bpy.ops.wm.save_as_mainfile(filepath=str(output / 'checkpoint.blend'))
            snapshot(output if precision or step == 'repair' else run, step, mesh_parts())
        save_json(output / 'stage.json', record)
    except (AssetError, ValueError) as error:
        if step == 'repair' and getattr(error, 'metrics', {}).get('repair_feedback'):
            snapshot_model(run, step)
        save_json(output / 'error.json', {'message': str(error), 'code': getattr(error, 'code', 'asset_quality_failed'),
                                          'metrics': getattr(error, 'metrics', {})})
        raise


if __name__ == '__main__':
    main()
