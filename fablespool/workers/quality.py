"""Geometry measurements used by the Blender repair and delivery stages."""

import math

import bmesh
import numpy as np
from mathutils.bvhtree import BVHTree


SAMPLES = 4096
INTERSECTION_BLOCK = 2048


def topology(obj):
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
            'degenerate_faces': sum(face.calc_area() <= 1e-15 for face in mesh.faces),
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


def self_intersections(surface):
    """Count triangle pairs without a shared source vertex."""
    triangles = surface.triangles
    vertices = surface.vertices
    axis = int(np.ptp(surface.bounds, axis=0).argmax())
    ordered = np.argsort(vertices[triangles, axis].mean(axis=1), kind='stable')
    blocks = []
    for start in range(0, len(ordered), INTERSECTION_BLOCK):
        faces = triangles[ordered[start:start + INTERSECTION_BLOCK]]
        unique, remap = np.unique(faces.ravel(), return_inverse=True)
        points = vertices[unique]
        tree = BVHTree.FromPolygons(points.tolist(), remap.reshape(-1, 3).tolist(), all_triangles=True)
        blocks.append((points.min(axis=0), points.max(axis=0), tree, faces))
    count = 0
    # Face membership is disjoint. Test each block pair once, including triangles that span a split.
    for index, (low, high, tree, faces) in enumerate(blocks):
        for other in range(index, len(blocks)):
            low2, high2, tree2, faces2 = blocks[other]
            if np.any(high < low2) or np.any(high2 < low):
                continue
            for first, second in tree.overlap(tree2):
                if index == other and first >= second:
                    continue
                a, b, c = faces[first]
                d, e, f = faces2[second]
                if a not in (d, e, f) and b not in (d, e, f) and c not in (d, e, f):
                    count += 1
    return count


def inter_object_contacts(surfaces):
    """Report potential new contacts; intersecting components can be intentional."""
    pairs = []
    names = sorted(surfaces, key=lambda name: (surfaces[name].bounds[0][0], name))
    for index, name in enumerate(names):
        a = surfaces[name]
        for other in names[index + 1:]:
            b = surfaces[other]
            if b.bounds[0][0] >= a.bounds[1][0]:
                break
            if (np.minimum(a.bounds[1], b.bounds[1]) > np.maximum(a.bounds[0], b.bounds[0])).all():
                if a.index().overlap(b.index()):
                    pairs.append(sorted((name, other)))
    return sorted(pairs)


def valid_uv(obj):
    layer = obj.data.uv_layers.active
    if layer is None or not len(layer.data):
        return False
    coordinates = np.empty(len(layer.data) * 2, dtype=np.float32)
    layer.data.foreach_get('uv', coordinates)
    return bool(np.isfinite(coordinates).all() and coordinates.min() >= -1e-5 and coordinates.max() <= 1.00001)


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
