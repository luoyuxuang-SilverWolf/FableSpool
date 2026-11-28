import json
import os
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


directory = Path(sys.argv[sys.argv.index('--') + 1])
output = Path(os.environ.get('FABLE_OUTPUT_DIR', str(directory)))
task = json.loads((directory / 'task.json').read_text(encoding='utf-8'))['request']
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(directory / 'raw.glb'), merge_vertices=True)

vertices, faces = [], []
for imported in list(bpy.context.scene.objects):
    if imported.type != 'MESH':
        continue
    offset = len(vertices)
    vertices.extend(imported.matrix_world @ vertex.co for vertex in imported.data.vertices)
    faces.extend(tuple(offset + vertex for vertex in polygon.vertices) for polygon in imported.data.polygons)
if not vertices or not faces:
    raise ValueError('GLB 中没有可导出的网格。')

low = [min(vertex[axis] for vertex in vertices) for axis in range(3)]
high = [max(vertex[axis] for vertex in vertices) for axis in range(3)]
if high[2] - low[2] <= 1e-9:
    raise ValueError('GLB 高度无效。')
base_height = task['base_mm']
height = task['height_mm_including_base']
scale = (height - base_height) / (high[2] - low[2])
origin = Vector(((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]))
shaped = [(vertex - origin) * scale for vertex in vertices]

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
mesh = bpy.data.meshes.new('Bust geometry')
mesh.from_pydata(shaped, [], faces)
mesh.validate()
mesh.update()
bust = bpy.data.objects.new('Bust', mesh)
bpy.context.collection.objects.link(bust)
bust.location.z = base_height

width, depth = ((high[axis] - low[axis]) * scale for axis in (0, 1))
base = None
if base_height:
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, base_height / 2))
    base = bpy.context.object
    base.name = 'Base blank'
    base.dimensions = (width + 8, depth + 8, base_height)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

scene = bpy.context.scene
scene.unit_settings.system = 'METRIC'
scene.unit_settings.length_unit = 'MILLIMETERS'
scene.unit_settings.scale_length = 0.001

for part, name in ((bust, 'bust'), (base, 'base')):
    if part is None:
        continue
    bpy.ops.object.select_all(action='DESELECT')
    part.select_set(True)
    original_height = part.location.z
    if part == bust:
        part.location.z = 0
    bpy.ops.wm.stl_export(filepath=str(output / (name + '.stl')), export_selected_objects=True, use_scene_unit=False)
    part.location.z = original_height

diagnostic = bmesh.new()
diagnostic.from_mesh(mesh)
nonmanifold = sum(not edge.is_manifold for edge in diagnostic.edges)
diagnostic.free()
(output / 'geometry.json').write_text(json.dumps({
    'assembly_height_mm': height, 'bust_height_mm': height - base_height, 'base_height_mm': base_height,
    'source_origin': list(origin), 'source_to_mm_scale': scale, 'up_axis': 'Z',
    'mesh_faces': len(mesh.polygons), 'nonmanifold_edges': nonmanifold,
    'manual_checks': ['self_intersection', 'wall_thickness', 'part_joint', 'slicer_toolpaths'],
}, indent=2), encoding='utf-8')

scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x = 640
scene.render.resolution_y = 640
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'
scene.display.shading.light = 'STUDIO'
scene.display.shading.color_type = 'SINGLE'
scene.display.shading.single_color = (0.65, 0.65, 0.65)
scene.display.shading.show_cavity = True
camera = bpy.data.objects.new('Gray preview', bpy.data.cameras.new('Gray preview'))
bpy.context.collection.objects.link(camera)
scene.camera = camera
camera.data.type = 'ORTHO'
camera.data.ortho_scale = height * 1.45
camera.data.clip_end = max(1000, height * 5)
target = Vector((0, 0, height / 2))

for view, view_direction in (('left', (-1, 0, 0)), ('back', (0, 1, 0)), ('front', (0, -1, 0))):
    camera.location = target + Vector(view_direction) * camera.data.ortho_scale * 2
    camera.rotation_euler = (target - camera.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = str(output / (view + '.png'))
    bpy.ops.render.render(write_still=True)

scene.render.filepath = '//front.png'
bpy.ops.wm.save_as_mainfile(filepath=str(output / 'model.blend'))
