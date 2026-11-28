"""Run an installed TripoSR, with a CPU mesh extraction fallback on Windows."""

import importlib.util
import runpy
import sys
from pathlib import Path
from types import ModuleType


def marching_cubes(volume, level):
    import torch
    from skimage.measure import marching_cubes as extract_surface

    vertices, triangles, _, _ = extract_surface(
        volume.detach().cpu().float().numpy(), level=level,
        gradient_direction='descent', allow_degenerate=False,
    )
    # TripoSR expects torchmcubes' coordinate order and reverses it after this call.
    return torch.from_numpy(vertices[:, ::-1].copy()), torch.from_numpy(triangles.copy()).long()


if __name__ == '__main__':
    entry = Path(sys.argv[1]).resolve(strict=True)
    sys.path.insert(0, str(entry.parent))
    if importlib.util.find_spec('torchmcubes') is None:
        fallback = ModuleType('torchmcubes')
        fallback.marching_cubes = marching_cubes
        sys.modules['torchmcubes'] = fallback
    sys.argv = [str(entry), *sys.argv[2:]]
    output = Path(sys.argv[sys.argv.index('--output-dir') + 1]) / '0' / 'mesh.glb'
    weights = Path(sys.argv[sys.argv.index('--pretrained-model-name-or-path') + 1])
    import rembg
    from onnxruntime import SessionOptions
    from rembg.sessions.u2net import U2netSession
    from tsr.models.tokenizers import image as image_tokenizer

    class LocalU2netSession(U2netSession):
        @classmethod
        def download_models(cls, *args, **kwargs):
            return str(weights / 'u2net.onnx')

    def local_mask_session():
        return LocalU2netSession('u2net', SessionOptions(), providers=['CPUExecutionProvider'])

    def local_dino_config(*, repo_id, filename):
        if repo_id != 'facebook/dino-vitb16' or filename != 'config.json':
            raise ValueError('The local TripoSR runtime expects DINO ViT-B/16.')
        return str(weights / 'dino-config.json')

    # The TripoSR checkpoint already includes the encoder's parameters.
    image_tokenizer.hf_hub_download = local_dino_config
    # Upstream's CLI calls rembg without specifying a background model.
    rembg.new_session = local_mask_session
    runpy.run_path(str(entry), run_name='__main__')

    from trimesh import load_mesh
    from tsr.utils import to_gradio_3d_orientation

    mesh = load_mesh(output, process=False)
    to_gradio_3d_orientation(mesh).export(output)
