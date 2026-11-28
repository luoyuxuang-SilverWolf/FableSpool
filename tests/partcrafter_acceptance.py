"""Opt-in offline PartCrafter experiment with a FableSpool-compatible part package."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('repository', type=Path)
    parser.add_argument('reference', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--parts', type=int, choices=range(2, 5), default=3)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.path.insert(0, str(args.repository))
    import torch
    import trimesh
    from PIL import Image, ImageOps
    from fablespool.part_assets import IDENTITY
    from src.pipelines.pipeline_partcrafter import PartCrafterPipeline

    started = time.monotonic()
    reference = ImageOps.contain(Image.open(args.reference).convert('RGB'), (436, 436))
    image = Image.new('RGB', (512, 512), 'white')
    image.paste(reference, ((512 - reference.width) // 2, (512 - reference.height) // 2))
    pipe = PartCrafterPipeline.from_pretrained(str(args.repository / 'weights'), local_files_only=True,
                                              torch_dtype=torch.float16, use_safetensors=True)
    pipe.model_cpu_offload_seq = 'image_encoder_dinov2->transformer->vae'
    pipe.enable_model_cpu_offload(device='cuda')
    with torch.autocast('cuda', dtype=torch.float16):
        output = pipe(image=[image] * args.parts, attention_kwargs={'num_parts': args.parts},
                      generator=torch.Generator('cuda').manual_seed(42), num_tokens=768, num_inference_steps=20,
                      dense_octree_depth=6, hierarchical_octree_depth=7, use_flash_decoder=False)
    parts = output.meshes
    if len(parts) != args.parts or any(part is None or len(part.faces) < 4 for part in parts):
        raise RuntimeError('The model did not produce all requested meshes.')
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = {'schema_version': 1, 'units': 'm', 'space': 'blender_z_up', 'parts': []}
    with ZipFile(args.output / 'parts.zip', 'w', ZIP_DEFLATED) as archive:
        for index, mesh in enumerate(parts, 1):
            identifier = 'part-{:02d}'.format(index)
            path = 'parts/' + identifier + '.glb'
            payload = mesh.export(file_type='glb')
            archive.writestr(path, payload)
            manifest['parts'].append({'id': identifier, 'path': path, 'source_node': 'partcrafter',
                                      'transform': IDENTITY, 'sha256': hashlib.sha256(payload).hexdigest()})
        archive.writestr('parts.json', json.dumps(manifest, indent=2))
    trimesh.util.concatenate(parts).export(args.output / 'raw.glb')
    evidence = {'parts': [len(part.faces) for part in parts], 'seconds': round(time.monotonic() - started, 1),
                'peak_gpu_mib': round(torch.cuda.max_memory_allocated() / 1048576, 1)}
    (args.output / 'trial.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    print(evidence)


if __name__ == '__main__':
    main()
