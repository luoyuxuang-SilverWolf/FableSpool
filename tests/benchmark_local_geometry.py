"""Run fixed reference images through a configured local geometry backend."""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fablespool.artifacts import file_digest, write_json
from fablespool.model_catalog import LOCAL_STANDARD, LOCAL_TRIPOSR, LOCAL_TURBO
from fablespool.workflow import GpuSample, Settings, WorkflowError, local_geometry, triposr_geometry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('tools', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('model', choices=(LOCAL_STANDARD, LOCAL_TRIPOSR, LOCAL_TURBO))
    parser.add_argument('images', nargs='+', type=Path)
    parser.add_argument('--comfy', default='http://127.0.0.1:8188')
    args = parser.parse_args()
    settings = Settings(dict(os.environ, FABLE_COMFY_URL=args.comfy), tools=args.tools.resolve())
    models = settings.models('local', 'figurine', local_model=args.model)
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for reference in args.images:
        name = reference.stem
        path = args.output / name
        path.mkdir()
        reference_file = 'front' + reference.suffix
        (path / reference_file).write_bytes(reference.read_bytes())
        job = {'id': uuid.uuid4().hex, 'request': {'source_views': {'front': reference_file}, 'pipeline': 'asset'},
               'models': models, 'details': {}}
        if args.model != LOCAL_TRIPOSR:
            graph = settings.workflow(('front',), args.model)
            graph['shape']['inputs']['seed'] = 42
            write_json(path / 'workflow-api.json', graph)
        started = time.monotonic()
        row = {'name': name, 'reference_sha256': file_digest(reference), 'model': args.model}
        try:
            with GpuSample() as gpu:
                if args.model == LOCAL_TRIPOSR:
                    triposr_geometry(settings, job, path)
                else:
                    local_geometry(settings, job, path, job['details'], lambda: None)
            row['raw_sha256'] = file_digest(path / 'raw.glb')
            row['bytes'] = (path / 'raw.glb').stat().st_size
        except WorkflowError as error:
            row.update(error=error.code, reason=str(error))
        row.update(seconds=round(time.monotonic() - started, 1), peak_device_used_mib=gpu.peak)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        write_json(args.output / 'benchmark.json', results)


if __name__ == '__main__':
    main()
