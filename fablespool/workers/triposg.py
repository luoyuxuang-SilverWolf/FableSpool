"""Run the pinned TripoSG pipeline with its marching-cubes decoder on Windows."""

import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('runtime', type=Path)
    parser.add_argument('image', type=Path, nargs='?')
    parser.add_argument('output', type=Path, nargs='?')
    parser.add_argument('--probe', action='store_true')
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    sys.path.insert(0, str(args.runtime / 'upstream'))
    import torch
    from PIL import Image, ImageOps
    from triposg.pipelines.pipeline_triposg import TripoSGPipeline

    if not torch.cuda.is_available():
        raise RuntimeError('CUDA GPU is unavailable.')
    if args.probe:
        print(json.dumps({'torch': torch.__version__, 'cuda': torch.version.cuda,
                          'device': torch.cuda.get_device_name(0)}))
        return
    if args.image is None or args.output is None:
        parser.error('image and output are required for inference')
    with Image.open(args.image) as source:
        image = ImageOps.exif_transpose(source).convert('RGBA')
    alpha = image.getchannel('A')
    bounds = alpha.getbbox()
    if bounds is None:
        raise ValueError('Reference image is fully transparent.')
    image = image.crop(bounds)
    # Background removal is left to the reference image. This avoids adding a
    # weight with a separate license and preserves explicit alpha from the user.
    image.thumbnail((436, 436), Image.Resampling.LANCZOS)
    canvas = Image.new('RGB', (512, 512), 'white')
    canvas.paste(image, ((512 - image.width) // 2, (512 - image.height) // 2), image.getchannel('A'))
    pipe = TripoSGPipeline.from_pretrained(str(args.runtime / 'weights'), local_files_only=True,
                                           torch_dtype=torch.float16, use_safetensors=True)
    pipe.model_cpu_offload_seq = 'image_encoder_dinov2->transformer->vae'
    pipe.enable_model_cpu_offload(device='cuda')
    with torch.autocast('cuda', dtype=torch.float16):
        result = pipe(image=canvas, generator=torch.Generator('cuda').manual_seed(args.seed),
                      num_inference_steps=12 if args.quick else 50, guidance_scale=7.0,
                      dense_octree_depth=6 if args.quick else 7,
                      hierarchical_octree_depth=7 if args.quick else 8, use_flash_decoder=False)
    mesh = result.meshes[0]
    if len(mesh.vertices) < 3 or not len(mesh.faces):
        raise ValueError('TripoSG returned no mesh.')
    mesh.export(args.output, file_type='glb')
    print(json.dumps({'vertices': len(mesh.vertices), 'faces': len(mesh.faces),
                      'peak_gpu_mib': round(torch.cuda.max_memory_allocated() / 1048576, 1),
                      'seed': args.seed, 'quick': args.quick}))


if __name__ == '__main__':
    main()
