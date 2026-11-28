"""Prepare local references and extract a closed surface from the decoded field."""

import argparse
import json
from pathlib import Path


def foreground_mask(image, session):
    import numpy as np
    from PIL import Image
    from scipy.ndimage import gaussian_filter, grey_opening

    pixels = np.asarray(image.resize((320, 320), Image.Resampling.LANCZOS))
    normalized = (pixels / max(float(pixels.max()), 1e-6) - (.485, .456, .406)) / (.229, .224, .225)
    inputs = {session.get_inputs()[0].name: normalized.transpose(2, 0, 1)[None].astype(np.float32)}
    scores = session.run(None, inputs)[0][0, 0]
    spread = float(np.ptp(scores))
    if not np.isfinite(scores).all() or spread < 1e-6:
        raise ValueError('Foreground model returned a flat or invalid mask')
    mask = Image.fromarray(((scores - scores.min()) / spread * 255).astype(np.uint8))
    resized = np.asarray(mask.resize(image.size, Image.Resampling.LANCZOS))
    footprint = ((0, 1, 0), (1, 1, 1), (0, 1, 0))
    cleaned = gaussian_filter(grey_opening(resized, footprint=footprint).astype(np.float64), sigma=2)
    return Image.fromarray((cleaned >= 127).astype(np.uint8) * 255)


def prepare_reference(source, target, weight, subject_only):
    from PIL import Image, ImageOps

    with Image.open(source) as file:
        image = ImageOps.exif_transpose(file).convert('RGBA')
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    alpha = image.getchannel('A')
    if alpha.getextrema()[0] == 255:
        if not subject_only:
            return
        if weight is None:
            raise SystemExit(3)
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        session = ort.InferenceSession(str(weight), sess_options=options, providers=['CPUExecutionProvider'])
        alpha = foreground_mask(image.convert('RGB'), session)
        image.putalpha(alpha)
    box = alpha.point(lambda pixel: 255 if pixel >= 127 else 0).getbbox()
    if box is None or min(box[2] - box[0], box[3] - box[1]) < 8:
        raise ValueError('No usable foreground in reference')
    scale = 960 / max(box[2] - box[0], box[3] - box[1])
    image = image.crop(box)
    image = image.resize(tuple(round(size * scale) for size in image.size), Image.Resampling.LANCZOS)
    canvas = Image.new('RGBA', (1100, 1100))
    canvas.alpha_composite(image, ((1100 - image.width) // 2, (1100 - image.height) // 2))
    canvas.save(target)
    background = Image.new('RGBA', canvas.size, (255, 255, 255, 255))
    background.alpha_composite(canvas)
    background.convert('RGB').save(target.with_name(target.stem + '-rgb.png'))
    metadata = {'subject_aspect': (box[2] - box[0]) / (box[3] - box[1]),
                'touches_border': box[0] < 3 or box[1] < 3 or box[2] > alpha.width - 3 or box[3] > alpha.height - 3}
    target.with_suffix('.json').write_text(json.dumps(metadata), encoding='utf-8')


def remove_dust(vertices, faces):
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    edges = faces[:, (0, 1, 2)].ravel(), faces[:, (1, 2, 0)].ravel()
    adjacency = coo_matrix((np.ones(len(edges[0]), dtype=bool), edges), shape=(len(vertices), len(vertices)))
    _, labels = connected_components(adjacency.tocsr(), directed=False)
    parts = labels[faces[:, 0]]
    sizes = np.bincount(parts)
    if np.count_nonzero(sizes) <= 1:
        return vertices, faces
    main = sizes.argmax()
    height = np.ptp(vertices[labels == main], axis=0).max()
    low, high = np.full((len(sizes), 3), np.inf), np.full((len(sizes), 3), -np.inf)
    np.minimum.at(low, labels, vertices)
    np.maximum.at(high, labels, vertices)
    dust = (sizes <= 16) & ((high - low).max(axis=1) < .003 * height)
    dust[main] = False
    faces = faces[~dust[parts]]
    used, remapped = np.unique(faces.ravel(), return_inverse=True)
    return vertices[used], remapped.reshape(-1, 3)


def extract_surface(source, target, threshold, subject_only):
    import numpy as np
    from skimage.measure import marching_cubes

    field = np.load(source, allow_pickle=False)
    if field.ndim != 3 or not 16 <= min(field.shape) <= max(field.shape) <= 513:
        raise ValueError('Invalid decoded volume dimensions')
    field = np.nan_to_num(field, copy=False, nan=threshold - 1)
    np.clip(field, threshold - 1, threshold + 1, out=field)
    padded = np.pad(field, 1, constant_values=threshold - 1)
    vertices, faces, _, _ = marching_cubes(padded, level=threshold, allow_degenerate=False, method='lewiner')
    if subject_only:
        vertices, faces = remove_dust(vertices, faces)
    half_size = max(field.shape) / 2
    vertices = (vertices[:, ::-1].copy() - half_size) / half_size
    np.savez(target, vertices=vertices, faces=faces)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=('reference', 'surface', 'probe'))
    parser.add_argument('source', type=Path, nargs='?')
    parser.add_argument('target', type=Path, nargs='?')
    parser.add_argument('--weight', type=Path)
    parser.add_argument('--threshold', type=float, default=.6)
    parser.add_argument('--subject-only', action='store_true')
    args = parser.parse_args()
    if args.operation == 'probe':
        import onnxruntime
        from PIL import Image
        from scipy.ndimage import gaussian_filter
        from skimage.measure import marching_cubes
    elif args.operation == 'reference':
        prepare_reference(args.source, args.target, args.weight, args.subject_only)
    else:
        extract_surface(args.source, args.target, args.threshold, args.subject_only)


if __name__ == '__main__':
    main()
