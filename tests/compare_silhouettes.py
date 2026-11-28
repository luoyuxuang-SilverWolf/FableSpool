"""Compare orthographic front silhouettes on the fixed local model samples."""

import argparse
import json
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw


PIXELS = 256


def centered(mask):
    box = mask.getbbox()
    if box is None:
        raise ValueError('No foreground silhouette')
    mask = mask.crop(box)
    ratio = min(224 / mask.width, 224 / mask.height)
    mask = mask.resize((max(1, round(mask.width * ratio)), max(1, round(mask.height * ratio))),
                       Image.Resampling.NEAREST)
    panel = Image.new('L', (PIXELS, PIXELS))
    panel.paste(mask, ((PIXELS - mask.width) // 2, (PIXELS - mask.height) // 2))
    return panel


def reference_mask(path):
    with Image.open(path) as source:
        pixels = np.asarray(source.convert('RGB'))
    return centered(Image.fromarray(np.any(pixels < 242, axis=2).astype(np.uint8) * 255))


def mesh_mask(path):
    scene = trimesh.load_scene(path, process=False)
    mesh = scene.to_geometry()
    points = mesh.vertices[:, :2] * np.array([1, -1])
    low, high = points.min(axis=0), points.max(axis=0)
    size = (high - low).max()
    points = (points - (low + high) * .5) / size * 224 + PIXELS / 2
    points = np.rint(points).astype(np.int32)
    panel = Image.new('L', (PIXELS, PIXELS))
    draw = ImageDraw.Draw(panel)
    for triangle in points[mesh.faces].reshape(-1, 6).tolist():
        draw.polygon(triangle, fill=255)
    return centered(panel), len(mesh.faces)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('reference', type=Path)
    parser.add_argument('models', nargs='+', help='Label=path/to/model.glb')
    args = parser.parse_args()
    expected = np.asarray(reference_mask(args.reference)) > 0
    report = {}
    for item in args.models:
        name, path = item.split('=', 1)
        actual, faces = mesh_mask(path)
        mask = np.asarray(actual) > 0
        overlap = np.count_nonzero(mask & expected) / np.count_nonzero(mask | expected)
        report[name] = {'front_silhouette_iou': round(overlap, 4), 'triangles': faces}
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
