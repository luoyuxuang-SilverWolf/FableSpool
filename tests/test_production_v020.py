import hashlib
import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from fablespool.jobs import JobStore
from fablespool.local_models import LocalModels
from fablespool.model_catalog import LOCAL_TRIPOSG, LOCAL_TURBO
from fablespool.model_files import ModelFile
from fablespool.part_assets import IDENTITY, extract_parts
from fablespool.workflow import Settings, WorkflowError, select_comfy_mesh


def minimal_mesh():
    payload = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{}]}).encode()
    return b'glTF' + struct.pack('<III', 2, len(payload) + 20, len(payload)) + b'JSON' + payload


class ProductionV020Test(TestCase):
    def test_comfy_main_mesh_role_rejects_ambiguous_outputs(self):
        outputs = {'secondary': {'3d': [{'filename': 'other.glb'}]},
                   'save': {'3d': [{'filename': 'primary.glb'}, {'filename': 'log.txt'}]}}
        self.assertEqual(select_comfy_mesh(outputs, 'save')['filename'], 'primary.glb')
        self.assertIsNone(select_comfy_mesh(outputs, 'unknown'))
        with self.assertRaisesRegex(WorkflowError, '多个 GLB'):
            select_comfy_mesh(outputs)

    def test_experimental_model_stays_out_of_task_choices(self):
        settings = Settings({})
        self.assertIn(LOCAL_TRIPOSG, [model['id'] for model in settings.local_catalog()])
        self.assertNotIn(LOCAL_TRIPOSG, [model['id'] for model in settings.public()['local']['models']])
        with self.assertRaisesRegex(ValueError, '不可用'):
            settings.models('local', 'figurine', local_model=LOCAL_TRIPOSG)

    def test_model_integrity_and_inference_have_separate_receipts(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            model = ModelFile('nested/weight.bin', 4, hashlib.sha256(b'good').hexdigest(), {})
            with patch('fablespool.local_models.MODEL_FILES', {LOCAL_TURBO: (model,)}), \
                    patch('fablespool.local_models.gpu_info', return_value=[]):
                settings = Settings({}, tools=root / 'tools')
                store = JobStore(root / 'workspace')
                manager = LocalModels(store)
                target = manager.targets(settings, LOCAL_TURBO)[0] / model.name
                target.parent.mkdir(parents=True)
                target.write_bytes(b'good')
                with patch('fablespool.local_models.environment_check', return_value={'engine': 'fixture'}), \
                        patch('fablespool.local_models.GpuSample') as gpu, \
                        patch('fablespool.local_models.smoke_geometry', return_value={'bytes': 1024}) as smoke:
                    gpu.return_value.__enter__.return_value.peak = 33
                    manager.validate(settings, LOCAL_TURBO, 'probe')
                    result = manager.readiness(settings, LOCAL_TURBO)
                    self.assertEqual([result[k] for k in ('weights', 'environment', 'smoke')],
                                     ['passed', 'passed', 'pending'])
                    smoke.assert_not_called()
                    manager.validate(settings, LOCAL_TURBO, 'smoke')
                    self.assertEqual(manager.readiness(settings, LOCAL_TURBO)['smoke'], 'passed')
                restored = LocalModels(store)
                self.assertEqual(restored.readiness(settings, LOCAL_TURBO)['smoke'], 'passed')
                target.write_bytes(b'bad!')
                self.assertEqual(restored.readiness(settings, LOCAL_TURBO)['smoke'], 'pending')
                restored.validate(settings, LOCAL_TURBO, 'probe')
                self.assertEqual(restored.readiness(settings, LOCAL_TURBO)['weights'], 'failed')

    def test_part_bundle_rejects_invalid_hierarchy_and_extra_files(self):
        mesh = minimal_mesh()
        base = {'schema_version': 1, 'units': 'm', 'space': 'blender_z_up'}
        row = {'id': 'head', 'path': 'parts/head.glb', 'transform': IDENTITY,
               'sha256': hashlib.sha256(mesh).hexdigest(), 'source_node': 'fixture'}
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            bundle = root / 'parts.zip'
            for invalid, expected in [({}, None), ({'parent': 'head'}, '父级'),
                                      ({'sha256': '0' * 64}, '校验'), ({'path': '../head.glb'}, '文件')]:
                with self.subTest(invalid=invalid):
                    with ZipFile(bundle, 'w') as archive:
                        archive.writestr('parts/head.glb', mesh)
                        archive.writestr('parts.json', json.dumps(dict(base, parts=[dict(row, **invalid)])))
                    if expected:
                        with self.assertRaisesRegex(ValueError, expected):
                            extract_parts(bundle, root / 'out')
                    else:
                        self.assertEqual(extract_parts(bundle, root / 'out')['parts'][0]['id'], 'head')
            with ZipFile(bundle, 'w') as archive:
                archive.writestr('parts/head.glb', mesh)
                archive.writestr('unbound.txt', b'extra')
                archive.writestr('parts.json', json.dumps(dict(base, parts=[row])))
            with self.assertRaisesRegex(ValueError, '未声明'):
                extract_parts(bundle, root / 'out')
