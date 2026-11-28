"""Measure candidate geometry against aligned reference silhouettes."""

import json

import bpy
import numpy as np

from fablespool.workers import quality


PIXELS = 112
VIEWS = {'front': (1, 0, 1, -1), 'back': (1, 0, -1, 1),
         'left': (0, 1, -1, -1), 'right': (0, 1, 1, 1)}


def normalize(mask):
    rows, cols = np.where(mask)
    if not len(rows):
        raise ValueError('参考图或模型没有可用轮廓。')
    crop = mask[rows.min():rows.max() + 1, cols.min():cols.max() + 1]
    scale = (PIXELS - 10) / max(crop.shape)
    height, width = [max(1, round(size * scale)) for size in crop.shape]
    y = (np.arange(height) * crop.shape[0] / height).astype(int)
    x = (np.arange(width) * crop.shape[1] / width).astype(int)
    panel = np.zeros((PIXELS, PIXELS), dtype=bool)
    top, left = (PIXELS - height) // 2, (PIXELS - width) // 2
    panel[top:top + height, left:left + width] = crop[np.ix_(y, x)]
    return panel


def projection(surface, view):
    depth, horizontal, horizontal_sign, direction = VIEWS[view]
    low, high = surface.bounds
    center = (low + high) / 2
    size = max(high[horizontal] - low[horizontal], high[2] - low[2])
    offsets = (np.arange(PIXELS) + .5 - PIXELS / 2) * size * 1.10 / PIXELS
    ray = [0, 0, 0]
    ray[depth] = -direction
    origin = center.tolist()
    origin[depth] = (high[depth] if direction > 0 else low[depth]) + direction * size
    tree = surface.index()
    hits = np.zeros((PIXELS, PIXELS), dtype=bool)
    for index, vertical in enumerate(offsets):
        origin[2] = center[2] + vertical
        for column, x in enumerate(offsets):
            origin[horizontal] = center[horizontal] + x * horizontal_sign
            hits[index, column] = tree.ray_cast(origin, ray)[0] is not None
    return normalize(hits)


def silhouette_scores(run, surface):
    report = json.loads((run / '.pipeline' / 'references.json').read_text(encoding='utf-8'))
    scores = {}
    for view, row in report['views'].items():
        image = bpy.data.images.load(str(run / row['mask']), check_existing=False)
        image.scale(PIXELS * 2, PIXELS * 2)
        pixels = np.empty(PIXELS * PIXELS * 16, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        expected = normalize(pixels[3::4].reshape(PIXELS * 2, PIXELS * 2) >= .5)
        bpy.data.images.remove(image)
        actual = projection(surface, view)
        scores[view] = float(np.count_nonzero(actual & expected) / np.count_nonzero(actual | expected))
    return scores


def assess(run, surface, topology):
    scores = silhouette_scores(run, surface)
    mean = sum(scores.values()) / len(scores)
    a, b, c = (surface.vertices[surface.triangles[:, index]] for index in range(3))
    normals = np.cross(b - a, c - a)
    area = np.linalg.norm(normals, axis=1)
    axial = np.abs(normals).max(axis=1) >= .9995 * area
    invalid = sum(row['nonmanifold_edges'] + row['degenerate_faces'] for row in topology)
    components = sum(row['components'] for row in topology)
    penalty = min(.1, invalid / max(1, len(surface.triangles))) + min(.035, max(0, components - 1) * .001)
    return {'score': float(mean - penalty), 'mean_iou': mean, 'silhouette_iou': scores, 'components': components,
            'triangles': len(surface.triangles), 'nonmanifold_or_degenerate': invalid,
            'axial_surface_fraction': float(area[axial].sum() / max(area.sum(), 1e-12))}


def compare_refinement(before, after, height_mm):
    # Evaluate both shapes in task units, preserving each candidate's native aspect ratios.
    def scaled(surface):
        span = surface.bounds[1] - surface.bounds[0]
        center = surface.bounds.mean(axis=0)
        center[2] = surface.bounds[0, 2]
        return quality.Surface((surface.vertices - center) * (height_mm / (1000 * span[2])), surface.triangles)

    return quality.compare({'subject': scaled(before)}, {'subject': scaled(after)})
