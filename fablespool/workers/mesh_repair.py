"""Bounded edits of small defective regions in printable meshes."""

from collections import Counter
from itertools import islice
from time import monotonic

import bmesh
import bpy
import numpy as np

from fablespool.workers import quality


def edit_mesh(obj, change):
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        if not change(mesh):
            return False
        loose = [vertex for vertex in mesh.verts if not vertex.link_faces]
        if loose:
            bmesh.ops.delete(mesh, geom=loose, context='VERTS')
        bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
        mesh.to_mesh(obj.data)
        obj.data.update()
        return True
    finally:
        mesh.free()


def trim_nonmanifold_edges(mesh, limit):
    edges = [edge for edge in mesh.edges if len(edge.link_faces) > 2]
    if len(edges) > 24:
        return False
    changed = False
    for edge in edges:
        if not edge.is_valid or edge.calc_length() > limit:
            continue
        faces = list(edge.link_faces)
        if len(faces) == 3:
            # A tiny flap with two free edges can be removed without opening the shell.
            flap = next((face for face in faces if sum(side.is_boundary for side in face.edges) == 2
                         and max(side.calc_length() for side in face.edges) <= limit / 8), None)
            if flap:
                bmesh.ops.delete(mesh, geom=[flap], context='FACES_ONLY')
                changed = True
        elif len(faces) == 4:
            # Collapse a short pinched edge. The resulting vertex fans are handled separately.
            a, b = edge.verts
            bmesh.ops.pointmerge(mesh, verts=[a, b], merge_co=(a.co + b.co) / 2)
            changed = True
    return changed


def face_fans(vertex):
    remaining = set(vertex.link_faces)
    fans = []
    while remaining:
        pending = [remaining.pop()]
        for face in pending:
            for edge in face.edges:
                if vertex in edge.verts:
                    for adjacent in edge.link_faces:
                        if adjacent in remaining:
                            remaining.remove(adjacent)
                            pending.append(adjacent)
        fans.append(pending)
    return fans


def bridge_pinches(mesh, limit):
    vertices = [vertex for vertex in mesh.verts if not vertex.is_manifold and vertex.link_edges
                and all(edge.is_manifold for edge in vertex.link_edges)]
    if len(vertices) > 12:
        return False
    changed = False
    for vertex in vertices:
        if not vertex.is_valid:
            continue
        fans = face_fans(vertex)
        if len(fans) != 2 or not 3 <= len(fans[0]) == len(fans[1]) <= 12:
            continue
        faces = [face for fan in fans for face in fan]
        if any(len(face.verts) != 3 for face in faces) or any(edge.calc_length() > limit for edge in vertex.link_edges):
            continue
        # Truncate the two face fans, then join their inner contours with a short bridge.
        # Separating the fans would break the original connection.
        spokes = list(vertex.link_edges)
        strips = []
        for fan in fans:
            neighbors = {corner for face in fan for corner in face.verts if corner != vertex}
            near = {corner: mesh.verts.new(vertex.co.lerp(corner.co, .25)) for corner in neighbors}
            for face in fan:
                a, b, c = face.verts
                if b == vertex:
                    a, b, c = b, c, a
                elif c == vertex:
                    a, b, c = c, a, b
                strips.append((near[b], b, c, near[c]))
        bmesh.ops.delete(mesh, geom=faces, context='FACES_ONLY')
        bmesh.ops.delete(mesh, geom=[edge for edge in spokes if edge.is_valid and not edge.link_faces], context='EDGES')
        border = []
        for strip in strips:
            mesh.faces.new(strip)
            border.append(mesh.edges.get((strip[0], strip[-1])))
        if not bmesh.ops.bridge_loops(mesh, edges=border)['faces']:
            return False
        changed = True
    return changed


def rebuild_patch(mesh, vertices, rings, limit):
    start = next((face for face in mesh.faces if frozenset(vertex.index for vertex in face.verts) == vertices), None)
    if start is None:
        return False
    region = {start}
    for _ in range(rings):
        region.update(neighbor for face in tuple(region) for edge in face.edges for neighbor in edge.link_faces)
        if len(region) > 64:
            return False
    points = np.array([tuple(vertex.co) for face in region for vertex in face.verts])
    if np.linalg.norm(np.ptp(points, axis=0)) > limit:
        return False
    edges = {edge for face in region for edge in face.edges}
    border = [edge for edge in edges if sum(neighbor not in region for neighbor in edge.link_faces) == 1]
    if not 3 <= len(border) <= 32 or any(count != 2 for count in Counter(v for edge in border for v in edge.verts).values()):
        return False
    bmesh.ops.delete(mesh, geom=list(region), context='FACES_ONLY')
    bmesh.ops.delete(mesh, geom=[edge for edge in edges if edge.is_valid and not edge.link_faces], context='EDGES')
    return bool(bmesh.ops.triangle_fill(mesh, edges=border, use_beauty=True)['geom'])


def intersecting_patch_faces(surface):
    try:
        pairs = list(islice(quality.intersecting_faces(surface, monotonic() + quality.INTERSECTION_SECONDS), 9))
    except quality.IntersectionTimeout:
        return []
    if len(pairs) > 8:
        return []
    # Several intersecting triangles can share a face. Start with that face in each region.
    counts = Counter(index for pair in pairs for index in pair)
    return [frozenset(surface.triangles[index]) for index, _ in counts.most_common()]


def refine_print_mesh(obj, accept, height_m, *, expanded=False, close_boundary=None):
    def trial(label, change):
        original = obj.data
        candidate = original.copy()
        obj.data = candidate
        adopted = False
        try:
            try:
                changed = change()
            except (ValueError, RuntimeError):
                changed = False
            if changed:
                adopted = accept(label)
            return adopted
        finally:
            if adopted:
                if not original.users:
                    bpy.data.meshes.remove(original)
            else:
                obj.data = original
                bpy.data.meshes.remove(candidate)

    def separate(limit, *, partial=False):
        surface = quality.capture([obj])[obj.name]
        return quality.separate_local_intersections(obj, surface, limit, keep_partial=partial)

    def bridge():
        bridge_limit = min(height_m * .004, .00045 if expanded else .0003)
        if not edit_mesh(obj, lambda mesh: bridge_pinches(mesh, bridge_limit)):
            return False
        separate(.00001, partial=True)
        return True

    edge_limit = min(height_m * .001, .00012 if expanded else .00008)
    trial('修整短边与薄片', lambda: edit_mesh(obj, lambda mesh: trim_nonmanifold_edges(mesh, edge_limit)))
    if close_boundary:
        trial('闭合剩余局部边界', lambda: edit_mesh(obj, close_boundary))
    trial('局部解交', lambda: separate(min(.00015, height_m * .0015), partial=True))
    for _ in range(4 if expanded else 2):
        faces = intersecting_patch_faces(quality.capture([obj])[obj.name])
        limit = min(height_m * (.024 if expanded else .018), .002 if expanded else .0015)
        if not any(trial('重建局部面片', lambda: edit_mesh(obj, lambda mesh: rebuild_patch(mesh, face, rings, limit)))
                   for face in faces for rings in range(1, 5 if expanded else 4)):
            break
    trial('修复点连接', bridge)


def defect_markers(parts, surfaces):
    markers = []

    def add(kind, part, point):
        markers.append({'kind': kind, 'part': part, 'position_m': [float(value) for value in point]})

    for obj in parts[:16]:
        if len(markers) >= 16:
            break
        surface = surfaces[obj.name]
        for vertices in intersecting_patch_faces(surface)[:min(3, 16 - len(markers))]:
            add('intersection', obj.name, surface.vertices[list(vertices)].mean(axis=0))
        mesh = bmesh.new()
        try:
            mesh.from_mesh(obj.data)
            for edge in islice((edge for edge in mesh.edges if not edge.is_manifold), min(3, 16 - len(markers))):
                add('boundary' if edge.is_boundary else 'nonmanifold', obj.name,
                    (obj.matrix_world @ ((edge.verts[0].co + edge.verts[1].co) / 2)))
            for vertex in islice((vertex for vertex in mesh.verts if not vertex.is_manifold), min(2, 16 - len(markers))):
                add('nonmanifold', obj.name, obj.matrix_world @ vertex.co)
        finally:
            mesh.free()
    return markers
