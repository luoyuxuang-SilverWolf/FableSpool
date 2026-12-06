"""Geometry measurements used by the Blender repair and delivery stages."""

from bisect import bisect_right
from itertools import accumulate, islice
import math
import struct
from time import monotonic

import bmesh
import bpy
import numpy as np
from mathutils import Matrix
from mathutils.bvhtree import BVHTree


SAMPLES = 4096
INTERSECTION_BLOCK = 1024
INTERSECTION_SECONDS = 15
SEAM_WELD_M = .0000001


def degenerate_face(face, area_epsilon):
    if face.calc_area() > area_epsilon:
        return False
    # Blender's float32 area calculation can round small faces far from the origin to zero.
    points = np.array([tuple(vertex.co) for vertex in face.verts], dtype=np.float64)
    edges = points[1:] - points[0]
    area_vector = np.cross(edges[:-1], edges[1:]).sum(axis=0)
    return float(np.linalg.norm(area_vector)) * .5 <= area_epsilon


def topology(obj, *, area_epsilon=1e-15):
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        unseen = {vertex for vertex in mesh.verts if vertex.link_faces}
        components = 0
        while unseen:
            components += 1
            stack = [unseen.pop()]
            while stack:
                vertex = stack.pop()
                for edge in vertex.link_edges:
                    other = edge.other_vert(vertex)
                    if other in unseen:
                        unseen.remove(other)
                        stack.append(other)
        return {
            'boundary_edges': sum(edge.is_boundary for edge in mesh.edges),
            'nonmanifold_edges': sum(not edge.is_manifold for edge in mesh.edges),
            'nonmanifold_vertices': sum(not vertex.is_manifold for vertex in mesh.verts),
            'inconsistent_normals': sum(edge.is_manifold and not edge.is_contiguous for edge in mesh.edges),
            'degenerate_faces': sum(degenerate_face(face, area_epsilon) for face in mesh.faces),
            'loose_vertices': sum(not vertex.link_faces for vertex in mesh.verts),
            'components': components,
        }
    finally:
        mesh.free()


class Surface:
    def __init__(self, vertices, triangles):
        self.vertices = vertices
        self.triangles = triangles
        self.bounds = np.array([vertices.min(axis=0), vertices.max(axis=0)])
        self.tree = None
        self.points = None

    def index(self):
        if self.tree is None:
            self.tree = BVHTree.FromPolygons(self.vertices.tolist(), self.triangles.tolist(), all_triangles=True)
        return self.tree

    def sample(self):
        if self.points is None:
            rng = np.random.default_rng(1846)
            a, b, c = (self.vertices[self.triangles[:, i]] for i in range(3))
            areas = np.linalg.norm(np.cross(b - a, c - a), axis=1)
            cumulative = np.cumsum(areas, dtype=np.float64)
            if not math.isfinite(cumulative[-1]) or cumulative[-1] <= 0:
                raise ValueError('模型曲面没有有效面积。')
            count = min(SAMPLES, max(128, len(self.triangles) * 16))
            picks = cumulative.searchsorted((np.arange(count) + .5) * cumulative[-1] / count)
            u, v = rng.random((2, count))
            t = np.sqrt(u)[:, None]
            points = (1 - t) * a[picks] + t * ((1 - v[:, None]) * b[picks] + v[:, None] * c[picks])
            indices = np.unique(np.concatenate((self.vertices.argmin(axis=0), self.vertices.argmax(axis=0),
                                                np.linspace(0, len(self.vertices) - 1,
                                                            min(1024, len(self.vertices)), dtype=int))))
            self.points = points, self.vertices[indices]
        return self.points


def capture(parts, scale=1.0):
    surfaces = {}
    for obj in parts:
        mesh = obj.data
        mesh.calc_loop_triangles()
        if not mesh.vertices or not mesh.loop_triangles:
            raise ValueError('模型曲面为空。')
        vertices = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        triangles = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.vertices.foreach_get('co', vertices)
        mesh.loop_triangles.foreach_get('vertices', triangles)
        matrix = np.asarray(obj.matrix_world, dtype=np.float64)
        vertices = (vertices.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]) * scale
        if not np.isfinite(vertices).all():
            raise ValueError('网格包含无效坐标。')
        surfaces[obj.name] = Surface(vertices, triangles.reshape(-1, 3))
    return surfaces


def combined(surfaces):
    vertices, triangles, offset = [], [], 0
    for surface in surfaces.values():
        vertices.append(surface.vertices)
        triangles.append(surface.triangles + offset)
        offset += len(surface.vertices)
    return Surface(np.concatenate(vertices), np.concatenate(triangles))


def distance(source, target):
    area, features = source.sample()
    tree = target.index()
    distances = np.fromiter((tree.find_nearest(point)[3] for point in np.concatenate((area, features)).tolist()),
                            dtype=np.float64, count=len(area) + len(features)) * 1000
    return {'p95_mm': float(np.percentile(distances[:len(area)], 95)),
            'max_sample_mm': float(distances.max()), 'samples': len(area),
            'feature_samples': len(features)}


def measured_dimensions(surfaces, targets, tolerance):
    low = np.min([surface.bounds[0] for surface in surfaces.values()], axis=0)
    high = np.max([surface.bounds[1] for surface in surfaces.values()], axis=0)
    dimensions = ((high - low) * 1000).tolist()
    deviations = [None if target is None else measure - target for measure, target in zip(dimensions, targets)]
    return {'dimensions_mm': dimensions, 'target_mm': targets, 'deviation_mm': deviations, 'tolerance_mm': tolerance,
            'dimensions_passed': all(delta is None or abs(delta) <= tolerance + 1e-6 for delta in deviations)}


def measure_bore(surface, target, tolerance):
    low, high = surface.bounds
    tree = surface.index()
    diameters = []
    for level in (.25, .5, .75):
        center = ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2] + (high[2] - low[2]) * level)
        for index in range(4):
            angle = math.pi * index / 4
            x, y = math.cos(angle), math.sin(angle)
            forward = tree.ray_cast(center, (x, y, 0))[3]
            backward = tree.ray_cast(center, (-x, -y, 0))[3]
            if forward is not None and backward is not None:
                diameters.append((forward + backward) * 1000)
    return {'target_mm': target, 'sampled_diameters_mm': diameters,
            'passed': len(diameters) == 12 and all(abs(size - target) <= tolerance + 1e-6 for size in diameters)}


def compare(before, after, openings=None, exact=False, limits=None):
    openings = openings or {}
    height_mm = measured_dimensions(before, [None] * 3, 0)['dimensions_mm'][2]
    p95_limit, max_limit = limits or ((.015, .05) if exact else (height_mm * .0015, height_mm * .005))
    common = before.keys() & after.keys()
    missing = sorted(before.keys() - after.keys())
    added = sorted(after.keys() - before.keys())
    components = {}
    for name in sorted(common):
        original, candidate = before[name], after[name]
        forward = distance(original, candidate)
        reverse = distance(candidate, original)
        exempt = openings.get(name, [])
        if exempt:
            area, features = candidate.sample()
            points = np.concatenate((area, features))
            allowed = np.zeros(len(points), dtype=bool)
            for opening in exempt:
                low, high = np.array(opening['bounds_m'])
                allowed |= ((points >= low - .00001) & (points <= high + .00001)).all(axis=1)
            covered = int(np.count_nonzero(allowed[:len(area)]))
            tree = original.index()
            remaining = np.fromiter((tree.find_nearest(point)[3] for point in points[~allowed].tolist()),
                                    dtype=np.float64, count=int(np.count_nonzero(~allowed))) * 1000
            area_count = len(area) - covered
            if area_count:
                reverse = {**reverse, 'conserved_p95_mm': float(np.percentile(remaining[:area_count], 95)),
                           'conserved_max_mm': float(remaining.max()), 'excluded_area_samples': covered}
        drift = float(np.abs(original.bounds - candidate.bounds).max() * 1000)
        passed = (forward['p95_mm'] <= p95_limit and forward['max_sample_mm'] <= max_limit
                  and reverse.get('conserved_p95_mm', reverse['p95_mm']) <= p95_limit
                  and reverse.get('conserved_max_mm', reverse['max_sample_mm']) <= max_limit and drift <= max_limit)
        components[name] = {'source_to_candidate': forward, 'candidate_to_source': reverse,
                            'bounds_drift_mm': drift, 'passed': bool(passed)}
    return {'p95_limit_mm': p95_limit, 'max_sample_limit_mm': max_limit, 'components': components,
            'missing_components': missing, 'added_components': added,
            'passed': bool(common) and not missing and not added and all(row['passed'] for row in components.values())}


class IntersectionTimeout(Exception):
    pass


def check_deadline(deadline):
    if monotonic() >= deadline:
        raise IntersectionTimeout


def shared_vertex_intersections(left, right, shared, vertices):
    """Test whether triangles with a common vertex also intersect along a ray from it."""
    origin = vertices[left[np.any(shared, axis=2)]]
    left_edges = vertices[left[~np.any(shared, axis=2)].reshape(-1, 2)] - origin[:, None, :]
    right_edges = vertices[right[~np.any(shared, axis=1)].reshape(-1, 2)] - origin[:, None, :]

    def normalized(vectors):
        length = np.linalg.norm(vectors, axis=-1, keepdims=True)
        return np.divide(vectors, length, out=np.zeros_like(vectors), where=length > 1e-16)

    left_edges, right_edges = normalized(left_edges), normalized(right_edges)
    left_normal = normalized(np.cross(left_edges[:, 0], left_edges[:, 1]))
    right_normal = normalized(np.cross(right_edges[:, 0], right_edges[:, 1]))
    valid = (np.any(left_normal, axis=1) & np.any(right_normal, axis=1))

    def plane_distances(edges, normal):
        distances = np.einsum('nij,nj->ni', edges, normal)
        distances[np.abs(distances) < 1e-7] = 0
        return distances

    left_dist = plane_distances(left_edges, right_normal)
    right_dist = plane_distances(right_edges, left_normal)
    coplanar = ~(left_dist.any(axis=1) | right_dist.any(axis=1))

    # For distinct planes each cone can supply at most one ray along their intersection line.
    left_ray = np.einsum('ni,nij->nj', np.abs(left_dist[:, ::-1]), left_edges)
    right_ray = np.einsum('ni,nij->nj', np.abs(right_dist[:, ::-1]), right_edges)
    left_sides, right_sides = left_dist.prod(axis=1), right_dist.prod(axis=1)
    crossing = ((left_sides <= 0) & (right_sides <= 0) & (np.minimum(left_sides, right_sides) < 0) &
                (np.einsum('ni,ni->n', left_ray, right_ray) > 0))
    if coplanar.any():
        def contains_edge(cone, normal, edges):
            rays = np.concatenate((edges, normalized(edges.sum(axis=1, keepdims=True))), axis=1)
            before = np.einsum('nij,nj->ni', np.cross(cone[:, :1], rays), normal)
            after = np.einsum('nij,nj->ni', np.cross(rays, cone[:, 1:]), normal)
            return ((before > 1e-7) & (after > 1e-7)).any(axis=1)

        l_edges, r_edges = left_edges[coplanar], right_edges[coplanar]
        crossing[coplanar] = (contains_edge(l_edges, left_normal[coplanar], r_edges) |
                              contains_edge(r_edges, right_normal[coplanar], l_edges))
    return valid & crossing


def shared_vertex_pairs(triangles, vertices, deadline):
    # Blender's BVH overlap omits coplanar faces. Check adjacency directly in bounded batches.
    flat = triangles.ravel()
    order = np.argsort(flat, kind='stable')
    sorted_vertices = flat[order]
    face_ids = order // 3
    degree = np.bincount(flat).max()
    for gap in range(1, int(degree)):
        check_deadline(deadline)
        matches = np.flatnonzero(sorted_vertices[:-gap] == sorted_vertices[gap:])
        for start in range(0, len(matches), INTERSECTION_BLOCK):
            check_deadline(deadline)
            positions = matches[start:start + INTERSECTION_BLOCK]
            first, second = face_ids[positions], face_ids[positions + gap]
            left, right = triangles[first], triangles[second]
            shared = left[:, :, None] == right[:, None, :]
            single = shared.sum(axis=(1, 2)) == 1
            if single.any():
                crosses = shared_vertex_intersections(left[single], right[single], shared[single], vertices)
                yield from zip(first[single][crosses].tolist(), second[single][crosses].tolist())


def intersecting_faces(surface, deadline):
    """Yield intersecting triangle indices, excluding ordinary topological adjacency."""
    check_deadline(deadline)
    triangles = surface.triangles
    if not len(triangles):
        return
    vertices = surface.vertices
    axis = int(np.ptp(surface.bounds, axis=0).argmax())
    ordered = np.argsort(vertices[triangles, axis].mean(axis=1), kind='stable')
    blocks = []
    for start in range(0, len(ordered), INTERSECTION_BLOCK):
        check_deadline(deadline)
        indices = ordered[start:start + INTERSECTION_BLOCK]
        faces = triangles[indices]
        unique, remap = np.unique(faces.ravel(), return_inverse=True)
        points = vertices[unique]
        tree = BVHTree.FromPolygons(points.tolist(), remap.reshape(-1, 3).tolist(), all_triangles=True)
        blocks.append((points.min(axis=0), points.max(axis=0), tree, faces, indices))
    # Face membership is disjoint. Test each block pair once, including triangles that span a split.
    for index, (low, high, tree, faces, indices) in enumerate(blocks):
        check_deadline(deadline)
        for other in range(index, len(blocks)):
            low2, high2, tree2, faces2, indices2 = blocks[other]
            if np.any(high < low2) or np.any(high2 < low):
                continue
            check_deadline(deadline)
            pairs = tree.overlap(tree2)
            for start in range(0, len(pairs), INTERSECTION_BLOCK):
                check_deadline(deadline)
                batch = np.asarray(pairs[start:start + INTERSECTION_BLOCK])
                if index == other:
                    batch = batch[batch[:, 0] < batch[:, 1]]
                left, right = faces[batch[:, 0]], faces2[batch[:, 1]]
                shared = left[:, :, None] == right[:, None, :]
                for first, second in batch[~shared.any(axis=(1, 2))]:
                    i, j = int(indices[first]), int(indices2[second])
                    yield min(i, j), max(i, j)
    yield from shared_vertex_pairs(triangles, vertices, deadline)
    check_deadline(deadline)


def inspect_intersections(surfaces, *, seconds=INTERSECTION_SECONDS):
    """Count within-part and between-part intersections under one time budget."""
    deadline = monotonic() + seconds
    names = list(surfaces)
    ends = list(accumulate(len(surface.triangles) for surface in surfaces.values()))
    counts = dict.fromkeys(names, 0)
    contacts = set()
    between = 0
    try:
        for first, second in intersecting_faces(combined(surfaces) if len(names) > 1 else surfaces[names[0]], deadline):
            left, right = names[bisect_right(ends, first)], names[bisect_right(ends, second)]
            if left == right:
                counts[left] += 1
            else:
                between += 1
                contacts.add(tuple(sorted((left, right))))
    except IntersectionTimeout:
        complete = False
    else:
        complete = True
    found = sum(counts.values()) + between
    status = ('defects' if found else 'clear') if complete else 'incomplete'
    return {'status': status, 'pairs': found if complete else None, 'found_pairs': found,
            'by_part': counts, 'between_parts': between, 'contacts': sorted(contacts)}


def triangle_separation(left, right, margin):
    """Find a separating direction for an intersecting pair of triangles."""
    lhs = np.roll(left, -1, axis=0) - left
    rhs = np.roll(right, -1, axis=0) - right
    axes = np.vstack((np.cross(lhs[0], lhs[1]), np.cross(rhs[0], rhs[1]),
                      np.cross(lhs[:, None, :], rhs[None, :, :]).reshape(-1, 3)))
    lengths = np.linalg.norm(axes, axis=1)
    valid = lengths > 1e-16
    if not valid.any():
        return np.zeros(3)
    axes = axes[valid] / lengths[valid, None]
    left_projection, right_projection = left @ axes.T, right @ axes.T
    forward = right_projection.max(axis=0) - left_projection.min(axis=0)
    backward = left_projection.max(axis=0) - right_projection.min(axis=0)
    overlap = np.minimum(forward, backward)
    index = overlap.argmin()
    sign = 1 if forward[index] <= backward[index] else -1
    return axes[index] * (sign * max(margin, overlap[index] + margin) / 2)


def separate_local_intersections(obj, surface, max_shift, *, keep_partial=False):
    """Move nearby vertices within a fixed distance, optionally keeping the best scan."""
    if max_shift <= 0 or obj.matrix_world != Matrix.Identity(4):
        return None
    deadline = monotonic() + INTERSECTION_SECONDS
    max_pairs = 32
    best = None
    try:
        pairs = sorted(islice(intersecting_faces(surface, deadline), max_pairs + 1))
        if not pairs or len(pairs) > max_pairs:
            return None
        neighbors = {}
        for edge in obj.data.edges:
            first, second = edge.vertices
            neighbors.setdefault(first, []).append(second)
            neighbors.setdefault(second, []).append(first)
        original, triangles = surface.vertices, surface.triangles
        best = original, pairs
        strategies = ((.08, .25), (.027, .15), (.20, .05)) if keep_partial else ((.08, .25), (.027, .15))
        for gap, spread in strategies:
            seed, active = best if keep_partial else (original, pairs)
            positions = seed.copy()
            for _ in range(8 if keep_partial else 6):
                touched = set()
                for first, second in active:
                    left, right = triangles[first], triangles[second]
                    delta = triangle_separation(positions[left], positions[right], max_shift * gap)
                    faces = set(left) | set(right)
                    for indices, direction in ((left, delta), (right, -delta)):
                        adjacent = {neighbor for vertex in indices for neighbor in neighbors.get(vertex, ())} - faces
                        positions[indices] += direction
                        positions[list(adjacent)] += direction * spread
                        touched.update(indices)
                        touched.update(adjacent)
                selected = sorted(touched)
                offsets = positions[selected] - original[selected]
                lengths = np.linalg.norm(offsets, axis=1)
                positions[selected] = original[selected] + offsets * np.minimum(
                    1, max_shift / np.maximum(lengths, 1e-12))[:, None]
                # Recheck at the float32 precision that Blender stores.
                candidate = Surface(positions.astype(np.float32), triangles)
                active = sorted(islice(intersecting_faces(candidate, deadline), max_pairs + 1))
                if len(active) < len(best[1]):
                    best = positions.copy(), active
                if not active:
                    break
                if len(active) > max_pairs:
                    break
            if not best[1]:
                break
    except IntersectionTimeout:
        pass
    if best is None or len(best[1]) == len(pairs) or best[1] and not keep_partial:
        return None
    positions, remaining = best
    positions = positions.astype(np.float32)
    movement = np.linalg.norm(positions - original, axis=1)
    obj.data.vertices.foreach_set('co', positions.ravel())
    obj.data.update()
    return {'pairs_before': len(pairs), 'pairs_after': len(remaining), 'vertices_moved': int(np.count_nonzero(movement)),
            'max_vertex_shift_mm': float(movement.max() * 1000)}


def verify_stl(path, original, expected_components, *, check_intersections=True):
    """Read our binary STL and check it against the mesh that was exported."""
    with path.open('rb') as stream:
        header = stream.read(84)
    if len(header) != 84:
        raise ValueError('STL 回读失败，文件头不完整。')
    count = struct.unpack_from('<I', header, 80)[0]
    if count != len(original.triangles) or path.stat().st_size != 84 + 50 * count:
        raise ValueError('STL 回读失败，文件长度或三角面数量与导出网格不一致。')

    existing = set(bpy.data.objects)
    try:
        result = bpy.ops.wm.stl_import(filepath=str(path))
        parts = [obj for obj in bpy.data.objects if obj not in existing and obj.type == 'MESH']
        if 'FINISHED' not in result or not parts:
            raise ValueError('STL 无法重新载入。')
        readback = capture(parts, scale=.001)
        surface = combined(readback)
        fidelity = compare({'delivery': original}, {'delivery': surface}, exact=True)
        # The imported Blender mesh remains in mm, so convert the area threshold.
        records = {obj.name: topology(obj, area_epsilon=1e-9) for obj in parts}
        components = sum(row['components'] for row in records.values())
        bounds_match = bool(np.allclose(surface.bounds, original.bounds, atol=.000001, rtol=0))
        matched = fidelity['passed'] and bounds_match and components == expected_components and len(surface.triangles) == count
        closed = not any(row['nonmanifold_edges'] or row['nonmanifold_vertices'] or row['inconsistent_normals']
                         for row in records.values())
        intersection = inspect_intersections(readback) if check_intersections else None
        for name, row in records.items():
            if intersection is not None:
                row['self_intersections'] = (intersection['by_part'][name]
                                             if intersection['status'] != 'incomplete' else None)
        return surface, {'triangles': count, 'components': components, 'expected_components': expected_components,
                         'min_mm': (surface.bounds[0] * 1000).tolist(), 'max_mm': (surface.bounds[1] * 1000).tolist(),
                         'fidelity': fidelity, 'bounds_passed': bounds_match, 'matched': matched,
                         'closed': closed, 'topology': records,
                         'degenerate_faces': sum(row['degenerate_faces'] for row in records.values()),
                         'intersection_check': intersection}
    finally:
        for obj in set(bpy.data.objects) - existing:
            mesh = obj.data if obj.type == 'MESH' else None
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh is not None and not mesh.users:
                bpy.data.meshes.remove(mesh)


def valid_uv(obj, *, unit_bounds=True):
    layer = obj.data.uv_layers.active
    if layer is None or not len(layer.data):
        return False
    coordinates = np.empty(len(layer.data) * 2, dtype=np.float32)
    layer.data.foreach_get('uv', coordinates)
    return bool(np.isfinite(coordinates).all() and (not unit_bounds or
                coordinates.min() >= -1e-5 and coordinates.max() <= 1.00001))


def valid_weights(obj):
    armatures = [modifier.object for modifier in obj.modifiers if modifier.type == 'ARMATURE' and modifier.object]
    if len(armatures) != 1:
        return False
    bones = armatures[0].data.bones
    group_ids = {group.index for group in obj.vertex_groups if group.name in bones}
    for vertex in obj.data.vertices:
        weights = [group.weight for group in vertex.groups if group.group in group_ids]
        if not weights or any(not math.isfinite(weight) or weight < 0 for weight in weights) or sum(weights) <= 0:
            return False
    return True
