"""Accept staged generated geometry through the real FableSpool job scheduler."""

import argparse
import base64
import json
import shutil
import sys
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fablespool.artifacts import available_artifacts, required_outputs
from fablespool.jobs import JobStore, parse_request
from fablespool.model_readiness import smoke_png
from fablespool.workflow import Settings, run_job


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('workspace', type=Path)
    parser.add_argument('blender', type=Path)
    parser.add_argument('--freecad', type=Path)
    parser.add_argument('--geometry', type=Path)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--parts', type=Path)
    parser.add_argument('--cloud-fixture', action='store_true')
    parser.add_argument('--open-ok', action='store_true')
    args = parser.parse_args()
    if bool(args.freecad) == bool(args.geometry):
        parser.error('choose a FreeCAD executable or an existing GLB')
    settings = Settings({'FABLE_BLENDER': str(args.blender.resolve()),
                         **({'FABLE_FREECAD': str(args.freecad.resolve())} if args.freecad else {})})
    spec = {'pipeline': 'asset', 'mode': 'cloud_api' if args.cloud_fixture else 'local',
            'kind': 'dimension' if args.freecad else 'figurine', 'title': args.geometry.stem if args.geometry else 'CAD bore',
            'description': '保留原有精细结构' if args.open_ok else '模型闭合，保留原有精细结构',
            'height_mm': 100, 'tolerance_mm': .1}
    if args.freecad:
        spec.update(length_mm=80, width_mm=60, hole_mm=24)
    if args.geometry:
        reference = args.reference.read_bytes() if args.reference else smoke_png()
        spec['images'] = {'front': base64.b64encode(reference).decode()}
    if args.cloud_fixture:
        spec['cloud_confirmed'] = True
    request, images = parse_request(spec)
    root = args.workspace.resolve()
    store = JobStore(root / 'production')
    job = store.create(request, settings.models(request['mode'], request['kind']), images)
    run = store.directory(job['id'])
    (run / 'plan.json').write_text(json.dumps({'plan': {'rig_profile': 'rigid'}}), encoding='utf-8')
    if args.geometry:
        shutil.copyfile(args.geometry, run / 'raw.glb')
    if args.parts:
        (run / '.pipeline').mkdir(exist_ok=True)
        shutil.copyfile(args.parts, run / '.pipeline' / 'parts.zip')
    run_job(settings, store, store.claim())
    job = store.get(job['id'])
    print(job['status'], job['stage'], job['error'], run)
    if job['status'] != 'completed':
        print(json.dumps(job['details'].get('recovery', []), ensure_ascii=False))
        sys.exit(1)
    names = available_artifacts(run, job)
    assert set(required_outputs(request)) <= set(names)
    archive = root / (args.geometry.stem + '.zip' if args.geometry else 'CAD-bore.zip')
    with ZipFile(archive, 'w') as output:
        for name in names:
            output.write(run / name, name)
    with ZipFile(archive) as output:
        assert output.testzip() is None
    result = json.loads((run / 'quality.json').read_text(encoding='utf-8'))
    print('DELIVERY', result['delivery']['passed'], 'Bore', result['repair'].get('bore'),
          'Experimental part assembly', result['assembly'].get('experimental_parts', {}).get('used'))


if __name__ == '__main__':
    main()
