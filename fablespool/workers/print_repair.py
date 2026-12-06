"""Analyze and repair print meshes in Blender, using metres internally."""

import json
import math
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from xml.etree import ElementTree
from xml.sax.saxutils import quoteattr
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fablespool.progress import event
from fablespool.workers import quality


LIMIT = 500_000
BUILD_MM = 256
UNIT_MM = {'micron': .001, 'millimeter': 1, 'centimeter': 10, 'meter': 1000, 'inch': 25.4, 'foot': 304.8}
SCALE = {'mm': .001, 'cm': .01, 'm': 1, 'inch': .0254}
DIRECTIONS = tuple((axis, sign) for axis in (2, 1, 0) for sign in (1, -1))


def transform_3mf(value):
    if value is None:
        return Matrix.Identity(4)
    values = np.asarray([float(part) for part in value.split()])
    if values.size != 12 or not np.isfinite(values).all():
        raise ValueError('3MF 的零件变换无效。')
    affine = np.column_stack((values.reshape(4, 3), [0, 0, 0, 1]))
    return Matrix(affine.T.tolist())


def read_3mf(source):
    """Read the build and its mesh instances, including production component references."""
    with ZipFile(source) as archive:
        parsed = {}
        remaining = 96 * 1024 * 1024

        def read_xml(name):
            nonlocal remaining
            info = archive.getinfo(name)
            if info.file_size > remaining:
                raise ValueError('3MF 的几何描述过大。')
            remaining -= info.file_size
            xml = archive.read(info).decode('utf-8-sig')
            if '<!DOCTYPE' in xml.upper():
                raise ValueError('此 3MF 包含不支持的文档声明。')
            return ElementTree.fromstring(xml)

        def member(value, current=''):
            value = unquote(value)
            path = PurePosixPath(value.lstrip('/')) if value.startswith('/') or not current else PurePosixPath(current).parent / value
            if '..' in path.parts or ':' in str(path) or '\\' in str(path):
                raise ValueError('3MF 的内部模型路径无效。')
            return path.as_posix()

        def model(name):
            if name not in parsed:
                root = read_xml(name)
                unit = UNIT_MM.get(root.get('unit', 'millimeter'))
                if unit is None:
                    raise ValueError('3MF 使用了未知的模型单位。')
                objects = {obj.attrib['id']: obj for obj in root.findall('./{*}resources/{*}object')}
                parsed[name] = (root, unit, objects)
            return parsed[name]

        relationships = read_xml('_rels/.rels')
        link = next((rel for rel in relationships if rel.get('Type', '').endswith('/3dmodel')), None)
        if link is None or link.get('TargetMode', '').lower() == 'external':
            raise ValueError('3MF 未包含可读取的构建模型。')
        entry = member(link.attrib['Target'])
        root, unit, _ = model(entry)
        parts = []
        vertex_count = face_count = visits = 0
        mesh_cache = {}

        def append_geometry(part, node, matrix, trail):
            nonlocal vertex_count, face_count, visits
            visits += 1
            if visits > LIMIT:
                raise ValueError('3MF 的构建对象引用过多。')
            target = next((value for key, value in node.attrib.items() if key.endswith('}path')), '')
            part = member(target, part) if target else part
            object_id = node.attrib['objectid']
            key = (part, object_id)
            if key in trail or len(trail) >= 32:
                raise ValueError('3MF 的零件引用存在循环或层级过深。')
            _, part_unit, objects = model(part)
            if part_unit != unit:
                raise ValueError('此 3MF 的子文件使用了不同单位，请先转换为统一单位。')
            matrix = matrix @ transform_3mf(node.get('transform'))
            obj = objects[object_id]
            mesh = obj.find('{*}mesh')
            if mesh is not None:
                if key not in mesh_cache:
                    points = [Vector([float(point.attrib[axis]) for axis in 'xyz'])
                              for point in mesh.findall('./{*}vertices/{*}vertex')]
                    triangles = [tuple(int(face.attrib['v' + str(index)]) for index in (1, 2, 3))
                                 for face in mesh.findall('./{*}triangles/{*}triangle')]
                    if not points or not triangles or any(i < 0 or i >= len(points) for face in triangles for i in face):
                        raise ValueError('3MF 网格的顶点或三角形索引无效。')
                    mesh_cache[key] = points, triangles
                points, triangles = mesh_cache[key]
                face_count += len(triangles)
                vertex_count += len(points)
                if face_count > LIMIT or vertex_count > LIMIT * 3:
                    raise ValueError('模型超过 50 万面，请先分件或简化。')
                if len(parts) >= 256:
                    raise ValueError('3MF 超过 256 个网格零件，请先分件。')
                reverse = matrix.to_3x3().determinant() < 0
                parts.append((obj.get('name') or node.get('partnumber') or f'对象 {object_id}',
                              [matrix @ point * (unit / 1000) for point in points],
                              [face[::-1] if reverse else face for face in triangles]))
                return
            components = obj.findall('./{*}components/{*}component')
            if not components:
                raise ValueError('3MF 包含打印修复台无法读取的非网格对象。')
            for component in components:
                append_geometry(part, component, matrix, (*trail, key))

        for item in root.findall('./{*}build/{*}item'):
            if item.get('printable', 'true').lower() not in ('false', '0'):
                append_geometry(entry, item, Matrix.Identity(4), ())
        return parts


def read_obj(source, scale):
    # Only the geometry is needed. Material references can point outside the selected file.
    vertices, faces = [], []
    with source.open(encoding='utf-8-sig', errors='replace') as stream:
        for line in stream:
            fields = line.partition('#')[0].split()
            if fields and fields[0] == 'v':
                vertices.append(tuple(float(n) * scale for n in fields[1:4]))
                if len(vertices) > LIMIT * 3 or len(vertices[-1]) != 3:
                    raise ValueError('OBJ 的顶点数或坐标无效。')
            if fields and fields[0] == 'f':
                indices = [int(token.split('/')[0]) for token in fields[1:]]
                face = tuple(i - 1 if i > 0 else len(vertices) + i for i in indices)
                if len(face) < 3 or not all(i != 0 for i in indices) or any(i < 0 or i >= len(vertices) for i in face):
                    raise ValueError('OBJ 的面索引无效。')
                faces.append(face)
                if len(faces) > LIMIT:
                    raise ValueError('模型超过 50 万面，请先分件或简化。')
    return vertices, faces


def import_mesh(source, unit):
    suffix = source.suffix.lower()
    if suffix == '.3mf':
        return read_3mf(source)
    if suffix == '.obj':
        return [(source.stem, *read_obj(source, SCALE[unit]))]
    existing = set(bpy.context.scene.objects)
    if suffix == '.glb':
        with source.open('rb') as stream:
            header = stream.read(20)
            size = int.from_bytes(header[12:16], 'little')
            if header[:4] != b'glTF' or header[16:20] != b'JSON' or size > 32 * 1024 * 1024:
                raise ValueError('GLB 的模型描述无效。')
            manifest = json.loads(stream.read(size))
            if any('uri' in entry and not entry['uri'].startswith('data:') for key in ('buffers', 'images')
                   for entry in manifest.get(key, [])):
                raise ValueError('请选择完整自包含的 GLB 文件。')
        bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=False)
    else:
        bpy.ops.wm.stl_import(filepath=str(source), use_mesh_validate=True)
    parts = []
    scale = 1 if suffix == '.glb' else SCALE[unit]
    for obj in [obj for obj in bpy.context.scene.objects if obj not in existing]:
        if obj.type == 'MESH' and obj.data.polygons:
            if len(obj.data.polygons) > LIMIT or len(obj.data.vertices) > LIMIT * 3:
                raise ValueError('模型超过 50 万面，请先分件或简化。')
            vertices, faces = [], []
            indices = []
            positions = {}
            for vertex in obj.data.vertices:
                position = tuple(vertex.co)
                # GLB stores sharp normals and other per-corner attributes as separate vertices.
                if suffix == '.glb' and position in positions:
                    indices.append(positions[position])
                    continue
                index = len(vertices)
                if suffix == '.glb':
                    positions[position] = index
                indices.append(index)
                vertices.append(position)
            reflected = obj.matrix_world.to_3x3().determinant() < 0
            for poly in obj.data.polygons:
                face = tuple(poly.vertices)
                faces.append(tuple(indices[i] for i in (face[::-1] if reflected else face)))
            # Normalize STL units in float64 before storing the meter coordinates in Blender.
            # Scaling a mathutils.Vector rounds the factor to float32 as well as the result.
            world = np.asarray(obj.matrix_world, dtype=np.float64)
            points = (np.asarray(vertices) @ world[:3, :3].T + world[:3, 3]) * scale
            parts.append((obj.name, points.tolist(), faces))
        bpy.data.objects.remove(obj, do_unlink=True)
    return parts


def select_objects(objects):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def export_preview(objects, file):
    select_objects(objects)
    result = bpy.ops.export_scene.gltf(filepath=str(file), export_format='GLB', use_selection=True,
                                       export_animations=False, export_materials='NONE')
    if 'FINISHED' not in result:
        raise ValueError('无法生成模型预览。')


def inspect(objects, options, *, placed=False):
    parts = quality.capture(objects)
    surface = quality.combined(parts)
    triangles = surface.triangles
    if len(triangles) > LIMIT:
        raise ValueError('模型超过 50 万三角面，请先分件或简化。')
    points = surface.vertices[triangles]
    cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    length = np.linalg.norm(cross, axis=1)
    valid = length > 1e-15
    if not valid.any():
        raise ValueError('模型没有可打印的曲面。')
    length, points, cross, triangles = length[valid], points[valid], cross[valid], triangles[valid]
    normals = cross / length[:, None]
    centers = points.mean(axis=1)
    dimensions = np.ptp(surface.bounds, axis=0) * 1000
    findings = []
    markers = []
    for obj in objects:
        part = parts[obj.name]
        row = quality.topology(obj)
        _, positions = np.unique(part.vertices, axis=0, return_inverse=True)
        distinct = {tuple(sorted(positions[list(face.vertices)])) for face in obj.data.polygons}
        faces = part.vertices[part.triangles]
        volume = float(np.einsum('ij,ij->', faces[:, 0], np.cross(faces[:, 1], faces[:, 2])) / 6)
        row.update(duplicates=len(obj.data.polygons) - len(distinct),
                   flipped_shell=int(not row['nonmanifold_edges'] and volume < 0))
        mesh = bmesh.new()
        try:
            mesh.from_mesh(obj.data)
            rings = list(boundary_loops(mesh))
            for _, bounds in rings[:max(0, 16 - len(markers))]:
                markers.append(marker('boundary', obj.name, bounds.mean(axis=0),
                                      round(float(np.linalg.norm(bounds[1] - bounds[0])) * 1000, 3)))
            row['openings'] = len(rings)
        finally:
            mesh.free()
        findings.append({'name': obj.name, **row, 'dimensions_mm': mm(np.ptp(part.bounds, axis=0)),
                         'min_mm': mm(part.bounds[0]), 'max_mm': mm(part.bounds[1]),
                         'triangles': len(part.triangles)})
    keys = ('boundary_edges', 'nonmanifold_edges', 'nonmanifold_vertices', 'inconsistent_normals', 'degenerate_faces',
            'loose_vertices', 'components', 'duplicates', 'flipped_shell', 'openings')
    topology = {key: sum(row[key] for row in findings) for key in keys}
    intersection_check = quality.inspect_intersections(parts)
    intersections = intersection_check['pairs']
    closed = not (topology['nonmanifold_edges'] or topology['nonmanifold_vertices'])
    wall = {'reason': '壁厚采样需要闭合、方向一致且已检查自相交的网格。', 'samples': 0}
    if closed and not topology['flipped_shell'] and intersections == 0 and not topology['inconsistent_normals']:
        tree = surface.index()
        samples = np.linspace(0, len(points) - 1, min(1800, len(points)), dtype=int)
        hits = []
        offsets = np.cumsum([len(part.triangles) for part in parts.values()])
        part_names = list(parts)
        valid_indices = np.flatnonzero(valid)
        for index in samples:
            start = centers[index] - normals[index] * .000001
            _, normal, _, distance = tree.ray_cast(start, -normals[index], options['wall_mm'] / 1000)
            if distance is not None and float(np.dot(normal, normals[index])) < -.5:
                hits.append((distance + .000001) * 1000)
                if len(hits) <= 12:
                    name = part_names[int(np.searchsorted(offsets, valid_indices[index], side='right'))]
                    markers.append(marker('wall', name, centers[index], round(hits[-1], 3)))
        wall = {'samples': len(samples), 'thin_samples': len(hits), 'min_mm': round(min(hits), 3) if hits else None}
    choices = []
    threshold = -math.sin(math.radians(options['overhang_deg']))
    for axis, sign in DIRECTIONS:
        bottom = float((surface.vertices[:, axis] * sign).min())
        face_top = (points[:, :, axis] * sign).max(axis=1)
        down = normals[:, axis] * sign
        on_bed = face_top <= bottom + options['layer_mm'] / 1000
        risky = (down < threshold) & ~on_bed
        support = float(length[risky].sum() / length.sum())
        contact = float(length[(down < -.999) & on_bed].sum() * .5e6)
        if axis == 2 and sign == 1:
            for index in np.flatnonzero(risky)[::max(1, math.ceil(np.count_nonzero(risky) / 8))]:
                markers.append(marker('overhang', None, centers[index], None))
        order = [index for index in range(3) if index != axis] + [axis]
        choices.append({'axis': 'XYZ'[axis], 'sign': sign, 'overhang_pct': round(100 * support, 2),
                        'contact_mm2': round(contact, 2), 'fits_a1': bool((dimensions <= BUILD_MM).all()),
                        'dimensions_mm': [round(float(dimensions[i]), 3) for i in order]})
    eligible = choices[:1] if options['priority'] == 'keep_z' else choices
    best = min(eligible, key=lambda option: (not option['fits_a1'], option['overhang_pct'], -option['contact_mm2']))
    measurements = quality.measured_dimensions(parts, options['target_mm'], options['tolerance_mm']) if not placed else None
    bore = check_bore(surface, options) if options['bore_mm'] and not placed else None
    return {'dimensions_mm': [round(float(d), 3) for d in dimensions],
            'fits_a1': bool((dimensions <= BUILD_MM).all()), 'triangles': len(surface.triangles),
            **topology, 'self_intersections': intersections, 'intersection_check': intersection_check,
            'parts': findings, 'markers': markers,
            'wall': wall, 'orientation': {'current': choices[0], 'suggested': best, 'choices': choices},
            'measurements': measurements, 'bore': bore}, parts


def mm(point):
    return [round(float(value) * 1000, 4) for value in point]


def marker(kind, part, point, value):
    return {'kind': kind, 'part': part, 'position_m': [float(n) for n in point], 'value_mm': value}


def check_bore(surface, options):
    target = options['bore_mm']
    low, high = surface.bounds
    tolerance = options['tolerance_mm']
    bore = quality.measure_bore(surface, target, tolerance)
    center = (low + high) / 2
    tree = surface.index()
    step = target / 4000
    offsets = [(0, 0), (step, 0), (-step, 0), (0, step), (0, -step)]
    bore['open'] = all(tree.ray_cast((center[0] + x, center[1] + y, low[2] - .001), (0, 0, 1),
                       high[2] - low[2] + .002)[3] is None for x, y in offsets)
    bore['passed'] = bore['passed'] and bore['open']
    bore['tolerance_mm'] = tolerance
    return bore


def components(mesh):
    unseen = set(mesh.verts)
    while unseen:
        stack = [unseen.pop()]
        group = []
        while stack:
            vertex = stack.pop()
            group.append(vertex)
            for edge in vertex.link_edges:
                other = edge.other_vert(vertex)
                if other in unseen:
                    unseen.remove(other)
                    stack.append(other)
        yield group


def boundary_loops(mesh):
    remaining = {edge for edge in mesh.edges if edge.is_boundary}
    while remaining:
        ring = [remaining.pop()]
        for edge in ring:
            for vertex in edge.verts:
                for adjacent in vertex.link_edges:
                    if adjacent in remaining:
                        remaining.remove(adjacent)
                        ring.append(adjacent)
        vertices = {vertex for edge in ring for vertex in edge.verts}
        bounds = np.stack((np.min([v.co[:] for v in vertices], axis=0), np.max([v.co[:] for v in vertices], axis=0)))
        ring_edges = set(ring)
        simple = len(vertices) == len(ring) and all(sum(edge in ring_edges for edge in v.link_edges) == 2 for v in vertices)
        yield ring if simple else [], bounds


def fill_holes(mesh, limit_mm):
    filled = []
    for ring, bounds in boundary_loops(mesh):
        if 3 <= len(ring) <= 24 and float(np.linalg.norm(bounds[1] - bounds[0])) * 1000 <= limit_mm:
            if bmesh.ops.holes_fill(mesh, edges=ring, sides=24)['faces']:
                filled.append({'bounds_m': bounds.tolist()})
    return filled


def repair(obj, options, original):
    steps = options['steps']
    outcome = {'part': obj.name, 'merged_vertices': 0, 'removed_faces': 0, 'removed_vertices': 0,
               'filled_holes': 0, 'removed_fragments': 0, 'remeshed': False}
    openings = []
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        if 'cleanup' in steps:
            count = len(mesh.verts)
            bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=quality.SEAM_WELD_M)
            outcome['merged_vertices'] = count - len(mesh.verts)
            unique = set()
            duplicates = []
            for face in mesh.faces:
                key = tuple(sorted(tuple(vertex.co) for vertex in face.verts))
                if key in unique or face.calc_area() <= 1e-15:
                    duplicates.append(face)
                unique.add(key)
            if duplicates:
                bmesh.ops.delete(mesh, geom=duplicates, context='FACES_ONLY')
            outcome['removed_faces'] = len(duplicates)
            loose = [vertex for vertex in mesh.verts if not vertex.link_faces]
            if loose:
                bmesh.ops.delete(mesh, geom=loose, context='VERTS')
                outcome['removed_vertices'] = len(loose)
        if 'fragments' in steps:
            groups = list(components(mesh))
            main = max(groups, key=len) if groups else []
            for group in groups:
                if group is main:
                    continue
                extent = np.ptp([vertex.co[:] for vertex in group], axis=0)
                if float(np.linalg.norm(extent)) * 1000 <= options['fragment_mm']:
                    bmesh.ops.delete(mesh, geom=group, context='VERTS')
                    outcome['removed_fragments'] += 1
        if 'holes' in steps and not options['bore_mm']:
            openings = fill_holes(mesh, options['hole_mm'])
            outcome['filled_holes'] = len(openings)
        if ('normals' in steps or outcome['filled_holes']) and mesh.faces:
            bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
        if not mesh.faces:
            raise ValueError('所选操作移除了全部可用曲面。请调整修复参数。')
        mesh.to_mesh(obj.data)
        obj.data.update()
    finally:
        mesh.free()
    local = None
    found = original['intersection_check']['by_part'][obj.name]
    if found and 'intersections' in steps and not options['bore_mm']:
        height_mm = options['height_mm'] or original['dimensions_mm'][2]
        max_shift = min(.00015, height_mm * .0000015, options['max_drift_mm'] / 1000)
        local = quality.separate_local_intersections(obj, quality.capture([obj])[obj.name], max_shift)
        if local:
            outcome['local_intersections'] = local
    if 'remesh' in steps and not options['bore_mm']:
        topology = quality.topology(obj)
        scan_complete = original['intersection_check']['status'] != 'incomplete'
        structural = (not topology['boundary_edges'] and
                      (topology['nonmanifold_edges'] or topology['nonmanifold_vertices']))
        remaining = found and not local
        if scan_complete and ((structural and not remaining) or (remaining and options['mode'] == 'manual')):
            remesh(obj, options)
            outcome['remeshed'] = True
    return outcome, openings


def remesh(obj, options):
    voxel = options['voxel_mm'] / 1000
    dimensions = np.array([*obj.dimensions])
    if float(np.max(dimensions) / voxel) > 600 or float(np.prod(np.maximum(dimensions / voxel, 1))) > 60_000_000:
        raise ValueError('体素重建范围过大，请增大体素尺寸或先分件。')
    select_objects([obj])
    obj.data.remesh_voxel_size = voxel
    if 'FINISHED' not in bpy.ops.object.voxel_remesh() or not obj.data.polygons:
        raise ValueError('体素重建未生成有效网格。请减小体素尺寸。')


def union_parts(objects):
    if len(objects) < 2:
        raise ValueError('布尔并集需要至少两个独立网格部件。')
    for obj in objects:
        row = quality.topology(obj)
        if row['nonmanifold_edges'] or row['nonmanifold_vertices'] or row['inconsistent_normals']:
            raise ValueError('布尔并集要求所有部件闭合且法线一致。')
        part = quality.capture([obj])[obj.name]
        volume = np.einsum('ij,ij->', part.vertices[part.triangles[:, 0]],
                           np.cross(part.vertices[part.triangles[:, 1]], part.vertices[part.triangles[:, 2]]))
        if volume <= 0 or quality.inspect_intersections({obj.name: part})['status'] != 'clear':
            raise ValueError('布尔并集要求部件朝外，且各自通过自相交检查。')
    target, *tools = objects
    select_objects([target])
    for tool in tools:
        modifier = target.modifiers.new('Print preparation union', 'BOOLEAN')
        modifier.operation = 'UNION'
        modifier.solver = 'MANIFOLD'
        modifier.object = tool
        if 'FINISHED' not in bpy.ops.object.modifier_apply(modifier=modifier.name):
            raise ValueError('Manifold 未能完成布尔并集。')
        bpy.data.objects.remove(tool, do_unlink=True)
    return [target]


def adoption(report, part_readbacks):
    before, after = report['before'], report['after']
    blocking, review = [], []
    if any(after[key] for key in ('boundary_edges', 'nonmanifold_edges', 'nonmanifold_vertices',
                                  'inconsistent_normals', 'degenerate_faces', 'duplicates', 'flipped_shell')):
        blocking.append('网格还有开口、非流形、法线或重复面缺陷。')
    inspection = after['intersection_check']
    if inspection['found_pairs']:
        blocking.append('仍有自相交或重叠壳体。')
    if inspection['status'] == 'incomplete':
        review.append('自相交检测达到时限，请分件后复检或在切片软件复核。')
    if not after['measurements']['dimensions_passed']:
        blocking.append('超出已声明的尺寸公差。尺寸件可回到生成任务，调整源参数后重做。')
    if after['bore'] and not after['bore']['passed']:
        blocking.append('声明的中心通孔未贯通或孔径超差，请检查源参数。')
    if report['options']['height_mm'] and abs(after['dimensions_mm'][2] - report['options']['height_mm']) > report['options']['tolerance_mm']:
        blocking.append('等比缩放后的高度未达到所选目标。')
    if not report['surface']['passed']:
        review.append('修复前后曲面采样或外形边界超过保形阈值。')
    removed = sum(row['removed_fragments'] for row in report['operations'])
    if before['components'] != after['components'] + removed and not report['union']:
        review.append('连通部件数量发生变化，请确认各部件完整。')
    if report['union']:
        review.append('布尔并集合并了独立部件，请确认所有装配关系。')
    if not after['fits_a1']:
        review.append('模型超出 A1 标称成型空间。')
    readbacks = [report['readback'], *part_readbacks]
    if any(not record['matched'] for record in readbacks):
        blocking.append('STL 回读的曲面、位置或部件数量与候选版不一致。')
    if any(record['degenerate_faces'] or not record['closed'] or record['intersection_check']['found_pairs']
           for record in readbacks):
        blocking.append('STL 回读发现拓扑缺陷，处理后才能采用。')
    if any(record['intersection_check']['status'] == 'incomplete' for record in readbacks):
        review.append('STL 回读的自交检测达到时限，请复核。')
    return {'blocking': blocking, 'review': review, 'automatic': not blocking and not review}


def export_stl(objects, path, parts):
    select_objects(objects)
    result = bpy.ops.wm.stl_export(filepath=str(path), export_selected_objects=True, global_scale=1000, ascii_format=False)
    surface = quality.combined({obj.name: parts[obj.name] for obj in objects})
    if 'FINISHED' not in result:
        raise ValueError('打印用 STL 导出失败。')
    components = sum(quality.topology(obj)['components'] for obj in objects)
    _, report = quality.verify_stl(path, surface, components)
    return report


def export_3mf(parts, path):
    # Translate the complete assembly to positive build coordinates without changing part spacing.
    origin = np.min([part.bounds[0] for part in parts.values()], axis=0)
    with ZipFile(path, 'w', compression=ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr('[Content_Types].xml',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        archive.writestr('_rels/.rels',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        with archive.open('3D/3dmodel.model', 'w') as model:
            model.write(b'<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter"><resources>')
            for index, (name, part) in enumerate(parts.items(), 1):
                safe_name = quoteattr(''.join(char for char in name if char.isprintable()))
                model.write(f'<object id="{index}" type="model" name={safe_name}><mesh><vertices>'.encode('utf-8'))
                points = (part.vertices - origin) * 1000
                model.write(''.join(f'<vertex x="{x:.7f}" y="{y:.7f}" z="{z:.7f}"/>' for x, y, z in points).encode('ascii'))
                model.write(b'</vertices><triangles>')
                model.write(''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in part.triangles).encode('ascii'))
                model.write(b'</triangles></mesh></object>')
            model.write(b'</resources><build>')
            model.write(''.join(f'<item objectid="{index}"/>' for index in range(1, len(parts) + 1)).encode('ascii'))
            model.write(b'</build></model>')
    readback = read_3mf(path)
    if len(readback) != len(parts) or any(len(faces) != len(part.triangles) or
            not np.allclose(points, part.vertices - origin, rtol=1e-6, atol=1e-6)
            for (_, points, faces), part in zip(readback, parts.values())):
        raise ValueError('3MF 的回读校验失败。')
    return {'parts': len(readback), 'translation_mm': mm(-origin)}


def main(source, output, additional=()):
    journal = output.parent
    event(journal, 'prepare', '正在载入模型并读取网格。')
    options = json.loads((output.parent / 'options.json').read_text(encoding='utf-8'))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = []
    origins = {}
    import_rejected = {}
    vertices = faces = 0
    for index, file in enumerate((source, *additional)):
        imported = import_mesh(file, options['unit'])
        names = options['source_names']
        name = names[index] if index < len(names) else file.name
        if not imported:
            raise ValueError('模型没有可读取的网格。')
        for label, points, polygons in imported:
            vertices += len(points)
            faces += len(polygons)
            if vertices > LIMIT * 3 or faces > LIMIT or len(objects) >= 256:
                raise ValueError('模型超过 50 万面或 256 个网格零件，请先分件。')
            if not points or not polygons or not np.isfinite(np.asarray(points)).all():
                raise ValueError('模型缺少有效顶点或面。')
            # Welding GLB seams can collapse a face to repeated vertex indices.
            # These loops cannot be inspected safely by Blender's mesh topology tools.
            usable = [polygon for polygon in polygons if len(set(polygon)) == len(polygon)]
            if not usable:
                raise ValueError('一个网格部件没有可用的多边形。')
            mesh = bpy.data.meshes.new('Print mesh')
            mesh.from_pydata(points, [], usable)
            mesh.update()
            obj = bpy.data.objects.new(Path(name).stem if len(imported) == 1 else label, mesh)
            bpy.context.collection.objects.link(obj)
            objects.append(obj)
            origins[obj.name] = name
            if len(usable) != len(polygons):
                import_rejected[obj.name] = len(polygons) - len(usable)
    bpy.context.view_layer.update()
    event(journal, 'inspect', '正在检测原件的拓扑、尺寸与打印风险。')
    before, original = inspect(objects, options)
    if import_rejected:
        before['degenerate_faces'] += sum(import_rejected.values())
        for part in before['parts']:
            part['degenerate_faces'] += import_rejected.get(part['name'], 0)
        event(journal, 'inspect', '已记录 {} 个顶点重合的退化面，检测时会跳过这些面。'.format(
            sum(import_rejected.values())), level='warning')
    event(journal, 'inspect', f'原件检测得到 {before["triangles"]:,} 个三角面、{before["boundary_edges"]} 条边界边。')
    export_preview(objects, output / 'original.glb')
    report = {'printer': 'Bambu Lab A1', 'build_mm': BUILD_MM, 'options': options, 'before': before, 'after': None,
              'engine': {'name': 'Blender', 'version': bpy.app.version_string}, 'part_sources': origins,
              'import_rejected_faces': import_rejected}
    if options['apply']:
        event(journal, 'repair', '正在按所选参数处理模型网格。')
        scale = 1
        if options['height_mm']:
            height = quality.measured_dimensions(original, [None] * 3, 0)['dimensions_mm'][2]
            if height < .001:
                raise ValueError('模型高度接近零，无法按目标高度缩放。')
            scale = options['height_mm'] / height
            for obj in objects:
                obj.data.transform(Matrix.Scale(scale, 4))
                obj.data.update()
            original = {name: quality.Surface(part.vertices * scale, part.triangles)
                        for name, part in original.items()}
        operations, openings = [], {}
        for obj in objects:
            outcome, repairs = repair(obj, options, before)
            operations.append(outcome)
            openings[obj.name] = repairs
        report['operations'] = operations
        report['union'] = 'union' in options['steps']
        if report['union']:
            if options['bore_mm']:
                raise ValueError('带受保护通孔的模型不能使用布尔并集。')
            objects = union_parts(objects)
        event(journal, 'verify', '正在复测修复结果并比较前后曲面。')
        after, revised = inspect(objects, options)
        report['scale'] = scale
        report['after'] = after
        report['dimension_change_mm'] = [round(b - a, 3) for a, b in zip(before['dimensions_mm'], after['dimensions_mm'])]
        if report['union']:
            original = {objects[0].name: quality.combined(original)}
            openings = {}
        report['surface'] = quality.compare(original, revised, openings,
                                            limits=(options['p95_mm'], options['max_drift_mm']))
        orientation = options['orientation']
        upright = 'XYZ'.index(orientation[0])
        if orientation != 'Z+':
            direction = Vector((0, 0, 0))
            direction[upright] = 1 if orientation[1] == '+' else -1
            rotation = direction.rotation_difference(Vector((0, 0, 1))).to_matrix().to_4x4()
            bottom = min((rotation @ vertex.co).z for obj in objects for vertex in obj.data.vertices)
            rotation.translation.z = -bottom
            for obj in objects:
                obj.data.transform(rotation)
                obj.data.update()
            report['placement'] = {'direction': orientation, 'transform_m': [list(row) for row in rotation]}
            placed, revised = inspect(objects, options, placed=True)
            report['placement']['metrics'] = placed
        event(journal, 'output', '正在生成候选预览并回读打印文件。')
        export_preview(objects, output / 'repaired.glb')
        report['readback'] = export_stl(objects, output / 'model.stl', revised)
        report['print_parts'] = len(objects)
        assembly = []
        if len(objects) > 1:
            for index, obj in enumerate(objects, 1):
                name = f'part-{index:03}.stl'
                assembly.append({'name': obj.name, 'source': origins[obj.name], 'file': name,
                                 **export_stl([obj], output / name, revised)})
            (output / 'assembly.json').write_text(json.dumps({'unit': 'mm', 'parts': assembly,
                'placement': report.get('placement'), 'import': '按清单顺序作为同一对象的多个部件导入，核对相对位置。'},
                ensure_ascii=False), encoding='utf-8')
        report['adoption'] = adoption(report, assembly)
        for message in (*report['adoption']['blocking'], *report['adoption']['review']):
            event(journal, 'output', message, level='warning')
        if not report['adoption']['blocking']:
            model_3mf = output / 'model.3mf'
            try:
                report['3mf'] = export_3mf(revised, model_3mf)
            except (ValueError, ElementTree.ParseError) as error:
                model_3mf.unlink(missing_ok=True)
                report['3mf_issue'] = str(error)
    if not options['apply']:
        event(journal, 'output', '正在整理检测报告与原件预览。')
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, allow_nan=False), encoding='utf-8')


if __name__ == '__main__':
    source, output, *additional = map(Path, sys.argv[sys.argv.index('--') + 1:])
    try:
        main(source, output, additional)
    except (BadZipFile, ElementTree.ParseError, IndexError, KeyError, TypeError, ValueError, OSError) as error:
        message = str(error) if isinstance(error, ValueError) else '无法读取模型。请将网格保存为有效的 STL、OBJ、GLB 或 3MF 后重试。'
        (output / 'error.json').write_text(json.dumps({'message': message}, ensure_ascii=False), encoding='utf-8')
        raise
