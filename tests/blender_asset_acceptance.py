"""Opt-in real Blender acceptance using geometry and reference images made in the test."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile


def seed(root):
    import bmesh
    import bpy
    import numpy as np
    from mathutils import Matrix

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from fablespool.workers import quality

    readback_mesh = bpy.data.meshes.new('STL area precision')
    readback_mesh.from_pydata([
        (28.253877639770508, 8.418501853942871, 70.73918914794922),
        (28.25336456298828, 8.418465614318848, 70.73918914794922),
        (28.25336456298828, 8.418501853942871, 70.73908996582031),
        (0., 0., 0.), (1., 0., 0.), (2., 0., 0.),
    ], [], [(0, 1, 2), (3, 4, 5)])
    readback_obj = bpy.data.objects.new('STL area precision', readback_mesh)
    assert quality.topology(readback_obj, area_epsilon=1e-9)['degenerate_faces'] == 1
    bpy.data.objects.remove(readback_obj)
    bpy.data.meshes.remove(readback_mesh)

    triangles = quality.Surface(np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.],
                                          [.2, .2, -1.], [.2, .2, 1.], [.7, .2, 0.]]),
                                np.array([[0, 1, 2], [3, 4, 5]]))
    assert quality.inspect_intersections({'part': triangles})['pairs'] == 1
    shared_vertex = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [.6, .2, -1.], [.2, .6, 1.]])
    for points, right, expected in (
            (shared_vertex, [0, 3, 4], 1),
            (shared_vertex * [1., -1., 1.], [0, 3, 4], 1),
            (np.array([*shared_vertex[:3], [-1., 0., 0.], [0., -1., 0.]]), [0, 3, 4], 0),
            (np.array([*shared_vertex[:3], [2., 0., 0.], [0., -1., 0.]]), [0, 3, 4], 0),
            (np.array([*shared_vertex[:3], [0., -1., 0.], [0., 0., 1.]]), [0, 1, 3], 0),
            (np.array([*shared_vertex[:3], [.6, .2, 0.], [.2, .6, 0.]]), [0, 3, 4], 1)):
        surface = quality.Surface(points, np.array([[0, 1, 2], right]))
        assert quality.inspect_intersections({'part': surface})['pairs'] == expected, right
    stopped = quality.inspect_intersections({'part': triangles}, seconds=0)
    assert stopped['status'] == 'incomplete' and stopped['pairs'] is None

    def reset():
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def sphere(radius, position, name):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=radius, location=position)
        bpy.context.object.name = name

    def box(half_size, position, name):
        bpy.ops.mesh.primitive_cube_add(size=2, location=position)
        obj = bpy.context.object
        obj.data.transform(Matrix.Diagonal((*half_size, 1)))
        obj.name = name
        return obj

    def write(name):
        bpy.ops.export_scene.gltf(filepath=str(root / name / 'raw.glb'), export_format='GLB')

    reset()
    sphere(.48, (0, 0, .48), 'Body')
    sphere(.32, (0, 0, 1.14), 'Head')
    write('S1')

    reset()
    sphere(.48, (0, 0, .48), 'Body')
    sphere(.32, (0, 0, 1.18), 'Head')
    box((.055, .041, .18), (.51, .02, 1.20), 'Separate ornament')
    write('S2')

    reset()
    obj = box((.36, .26, .50), (0, 0, .5), 'Small missing surface')
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=63, use_grid_fill=True)
    incident = max((face for face in bm.faces if face.normal.z > .9),
                   key=lambda face: -face.calc_center_median().length)
    bmesh.ops.delete(bm, geom=[incident], context='FACES_ONLY')
    bm.to_mesh(obj.data)
    bm.free()
    write('S3')

    reset()
    box((.4, .32, .5), (0, 0, .5), 'Main')
    box((.018, .025, .16), (.44, .03, .37), 'Thin separate component')
    write('S4')

    reset()
    outer = box((40, 30, 50), (0, 0, 50), 'Dimension part')
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=12, depth=140, location=(0, 0, 50))
    cutter = bpy.context.object
    hole = outer.modifiers.new('Bore', 'BOOLEAN')
    hole.operation, hole.object = 'DIFFERENCE', cutter
    bpy.context.view_layer.objects.active = outer
    bpy.ops.object.modifier_apply(modifier=hole.name)
    bpy.data.objects.remove(cutter, do_unlink=True)
    bpy.ops.wm.stl_export(filepath=str(root / 'S5/.pipeline/cad/part.stl'))

    reset()
    obj = box((.4, .32, .5), (0, 0, .5), 'Missing entire side')
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.delete(bm, geom=[max(bm.faces, key=lambda face: face.normal.z)], context='FACES_ONLY')
    bm.to_mesh(obj.data)
    bm.free()
    write('S6')

    reset()
    box((.3, .25, .5), (0, 0, .5), 'Same name')
    bpy.ops.export_scene.gltf(filepath=str(root / 'S7/a.glb'), export_format='GLB')
    reset()
    box((.12, .08, .14), (0, 0, 0), 'Same name')
    bpy.ops.export_scene.gltf(filepath=str(root / 'S7/b.glb'), export_format='GLB')
    reset()
    box((.3, .25, .5), (0, 0, .5), 'Main Component')
    accessory = box((.12, .08, .14), (.5, 0, .33), 'Accessory')
    accessory.rotation_euler[2] = .65
    write('S7')
    transforms = [
        ('a', None, Matrix.Translation((.06, .07, .03))),
        ('b', 'a', Matrix.Translation((.44, -.07, .30)) @ Matrix.Rotation(.65, 4, 'Z')),
    ]
    # Move root geometry against its translated group without changing the combined mesh.
    reset()
    box((.3, .25, .5), (-.06, -.07, .47), 'Same name')
    bpy.ops.export_scene.gltf(filepath=str(root / 'S7/a.glb'), export_format='GLB')
    with ZipFile(root / 'S7/.pipeline/parts.zip', 'w') as archive:
        manifest = {'schema_version': 1, 'units': 'm', 'space': 'blender_z_up', 'parts': []}
        for identifier, parent, pose in reversed(transforms):
            payload = (root / 'S7' / (identifier + '.glb')).read_bytes()
            path = 'parts/' + identifier + '.glb'
            archive.writestr(path, payload)
            manifest['parts'].append({'id': identifier, 'parent': parent, 'path': path, 'source_node': 'fixture',
                                      'sha256': hashlib.sha256(payload).hexdigest(),
                                      'transform': [list(row) for row in pose]})
        archive.writestr('parts.json', json.dumps(manifest))


def run(blender, root):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from fablespool.model_readiness import smoke_png
    from fablespool.progress import preview_path, preview_model_path

    stages = ('assembly', 'rigging', 'repair', 'texture', 'output')
    worker = Path(__file__).resolve().parents[1] / 'fablespool/workers/asset.py'

    def execute(script, arguments, destination, log):
        env = dict(os.environ, FABLE_OUTPUT_DIR=str(destination), PYTHONDONTWRITEBYTECODE='1',
                   OMP_NUM_THREADS='4')
        with log.open('wb') as output:
            return subprocess.run([str(blender), '--background', '--factory-startup', '--threads', '4',
                                   '--python-exit-code', '1', '--python', str(script), '--', *map(str, arguments)],
                                  stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                  env=env, timeout=600).returncode

    root.mkdir(parents=True)
    samples = ['S{}'.format(number) for number in range(1, 9)]
    for name in samples:
        (root / name / '.pipeline' / 'cad').mkdir(parents=True)
    if execute(Path(__file__).resolve(), ['seed', root], root, root / 'seed.log'):
        raise RuntimeError('Fixture preparation failed, inspect seed.log')
    shutil.copyfile(root / 'S2/raw.glb', root / 'S8/raw.glb')
    result = {}
    for name in samples:
        directory = root / name
        request = {'kind': 'dimension' if name == 'S5' else 'figurine',
                   'mode': 'cloud_api' if name == 'S8' else 'local', 'pipeline': 'asset',
                   'description': '闭合，保留配件', 'source_views': {'front': 'front-reference.png'},
                   'height_mm': 100, 'tolerance_mm': .1}
        if name == 'S5':
            request.update(length_mm=80, width_mm=60, hole_mm=24)
        (directory / 'task.json').write_text(json.dumps({'request': request}), encoding='utf-8')
        (directory / 'plan.json').write_text(json.dumps({'plan': {'rig_profile': 'rigid'}}), encoding='utf-8')
        (directory / 'front-reference.png').write_bytes(smoke_png())
        result[name] = {'stages': {}}
        for stage in stages:
            output = directory / ('stage-' + stage)
            output.mkdir()
            returncode = execute(worker, [stage, directory], output, directory / (stage + '.log'))
            if returncode:
                error = output / 'error.json'
                if not error.is_file():
                    raise RuntimeError('{} {} failed without a worker report'.format(name, stage))
                result[name]['failed'] = {'stage': stage, **json.loads(error.read_text(encoding='utf-8'))}
                break
            report_path = output / 'stage.json'
            result[name]['stages'][stage] = json.loads(report_path.read_text(encoding='utf-8'))
            if stage != 'output':
                shutil.copyfile(output / 'checkpoint.blend', directory / '.pipeline' / (stage + '.blend'))
                shutil.copyfile(report_path, directory / '.pipeline' / (stage + '.json'))
            if stage == 'repair':
                for pick in (preview_path, preview_model_path):
                    if pick(output, stage).is_file():
                        shutil.copyfile(pick(output, stage), pick(directory, stage))
            if stage == 'texture':
                shutil.copyfile(output / 'texture.png', directory / '.pipeline/texture.png')
        (root / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(name, 'blocked' if 'failed' in result[name] else 'passed', flush=True)

    for name in set(samples) - {'S6'}:
        assert result[name]['stages']['output']['quality_passed'], (name, result[name].get('failed', {}))
    assert result['S3']['stages']['repair']['filled_openings']
    assert sum(map(len, result['S3']['stages']['repair']['filled_openings'].values())) == 1
    assert not result['S4']['stages']['repair']['connectivity_changed']
    assert result['S6']['failed']['stage'] == 'repair' and result['S6']['failed']['code'] == 'asset_topology'
    assert result['S7']['stages']['assembly']['experimental_parts']['used']
    assert not (root / 'S6/stage-output').exists()

    imported = root / 'repeat-index'
    output = imported / 'result'
    output.mkdir(parents=True)
    source = imported / 'part.obj'
    source.write_text('v 0 0 0\nv 20 0 0\nv 0 20 0\nv 0 0 20\n'
                      'f 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\nf 1 2 1\n', encoding='utf-8')
    from fablespool.repair import repair_options
    options = repair_options({'mode': 'auto', 'steps': ['cleanup', 'normals', 'holes', 'intersections']})
    (imported / 'options.json').write_text(json.dumps({**options, 'apply': True, 'source_names': ['part.obj']}),
                                          encoding='utf-8')
    worker = worker.with_name('print_repair.py')
    if execute(worker, [source, output], output, imported / 'repair.log'):
        raise RuntimeError('Repeated-index face fixture failed, inspect repair.log')
    repair = json.loads((output / 'report.json').read_text(encoding='utf-8'))
    assert repair['before']['degenerate_faces'] == 1 and repair['after']['degenerate_faces'] == 0
    assert repair['readback']['closed'] and repair['readback']['matched'] and repair['adoption']['automatic']
    print('Repeated-index face reported and safely skipped', flush=True)


if __name__ == '__main__':
    if '--' in sys.argv:
        _, destination = sys.argv[sys.argv.index('--') + 1:]
        seed(Path(destination))
    else:
        run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
