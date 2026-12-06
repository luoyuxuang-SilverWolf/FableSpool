import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fablespool.jobs import LOCAL_STANDARD, LOCAL_TRIPOSR, LOCAL_TURBO, JobStore, parse_request
from fablespool.model_catalog import HUNYUAN_REVISION, HUNYUAN_SURFACE_NODE
from fablespool.workflow import (HUNYUAN_CHECKPOINT, HUNYUAN_STANDARD_CHECKPOINT, TRIPOSR_FILES, Settings,
                                local_geometry, triposr_geometry)
from fablespool.workbench import Workbench
from test_asset_pipeline import asset_form
from test_workflow import GLB, PNG

class LocalModelsTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = Settings({}, tools=self.root / 'tools')
        self.store = JobStore(self.root / 'data')
        self.api = Workbench(self.store, self.settings)

    def test_catalog_and_geometry_snapshot_match_the_selected_model(self):
        config, _ = self.api.request('/api/config')
        self.assertEqual(set(config) & {'local', 'hybrid', 'cloud_api'}, {'local', 'cloud_api'})
        self.assertEqual(config['local']['default_model'], LOCAL_TURBO)
        self.assertEqual([model['id'] for model in config['local']['models']], [LOCAL_TURBO, LOCAL_STANDARD])
        for model, checkpoint, steps in ((LOCAL_TURBO, HUNYUAN_CHECKPOINT, 20),
                                         (LOCAL_STANDARD, HUNYUAN_STANDARD_CHECKPOINT, 50)):
            with self.subTest(model=model):
                request = dict(asset_form(), local_model=model, images={view: PNG for view in ('front','left','back','right')})
                job, status = self.api.request('/api/jobs', request)
                self.assertEqual(status, 201)
                self.assertEqual(job['request']['local_model'], model)
                self.assertEqual(job['models']['local_model'], model)
                self.assertEqual(job['request']['quality_preset'], 'precision')
                self.assertEqual(job['request']['delivery'], 'print')
                graph = self.settings.workflow(job['request']['source_views'], model)
                self.assertEqual(graph['checkpoint']['inputs']['ckpt_name'], checkpoint)
                self.assertEqual(graph['shape']['inputs']['steps'], steps)
                self.assertEqual(set(graph['views']['inputs']), {'front','left','back','right'})
                self.assertEqual(graph['mesh']['class_type'], HUNYUAN_SURFACE_NODE)

    def test_hunyuan_regenerates_a_legacy_failure_with_the_same_local_model(self):
        request, images = parse_request(dict(asset_form(), local_model=LOCAL_STANDARD))
        request.pop('quality_preset')
        request.pop('delivery')
        models = self.settings.models('local', 'figurine', local_model=LOCAL_STANDARD)
        legacy_graph = {'mesh': {'class_type': 'VoxelToMesh', 'inputs': {'algorithm': 'surface net'}}}
        original = self.store.create(request, {**models, 'workflow_revision': 'hunyuan-mv-1'}, images, legacy_graph)
        self.store.update(original['id'], 'blocked', 'repair', {})
        self.assertIsNone(self.store.claim())
        with self.assertRaisesRegex(ValueError, '仅支持高精度'):
            parse_request(dict(asset_form(), quality_preset='standard'))
        created, status = self.api.request('/api/jobs/' + original['id'] + '/clone', {'same_local': True})
        self.assertEqual(status, 201)
        self.assertEqual(created['request']['mode'], 'local')
        self.assertEqual(created['request']['quality_preset'], 'precision')
        self.assertEqual(created['models']['local_model'], LOCAL_STANDARD)
        self.assertEqual(created['models']['workflow_revision'], HUNYUAN_REVISION)
        self.assertEqual(created['details']['source_job'], original['id'])
        old = self.store.directory(original['id'])
        new = self.store.directory(created['id'])
        self.assertEqual((new / 'refs/front.png').read_bytes(), (old / 'refs/front.png').read_bytes())
        self.assertEqual(json.loads((old / 'workflow-api.json').read_text(encoding='utf-8')), legacy_graph)

    def test_hunyuan_uses_foreground_for_a_subject_only_generation(self):
        request = dict(asset_form(), local_model=LOCAL_STANDARD, description='模型闭合，只保留人物本体，不要背景板')
        job, _ = self.api.request('/api/jobs', request)
        run = self.store.directory(job['id'])
        matte = run / '.pipeline' / 'geometry-refs' / 'front-rgb.png'
        history = {'comfy-job': {'outputs': {'save': {'3d': [{'filename': 'model.glb'}]}}}}
        with patch('fablespool.workflow.hunyuan_references', return_value={'front': matte}) as prepare, \
                patch('fablespool.workflow.comfy_upload', return_value='matte.png') as upload, \
                patch('fablespool.workflow.json_api', side_effect=[{HUNYUAN_SURFACE_NODE: {}},
                                                                  {'prompt_id': 'comfy-job'}, history]) as service, \
                patch('fablespool.workflow.fetch', return_value=GLB):
            local_geometry(self.settings, job, run, job['details'], lambda: None)
        prepare.assert_called_once_with(self.settings, run, {'front': 'refs/front.png'}, True)
        upload.assert_called_once_with(self.settings.comfy, matte)
        submitted = service.call_args_list[1].args[1]['prompt']
        self.assertTrue(submitted['mesh']['inputs']['subject_only'])
        self.assertEqual(submitted['ref_front']['inputs']['image'], 'matte.png')
        self.assertEqual(job['details']['geometry_source']['foreground_views'], ['front'])

    def test_local_selector_rejects_multiple_triposr_views_and_new_fusion(self):
        with self.assertRaisesRegex(ValueError, '支持高精度'):
            parse_request(dict(asset_form(), local_model=LOCAL_TRIPOSR, images={'front': PNG, 'left': PNG}))
        with self.assertRaisesRegex(ValueError, '有效的模式'):
            parse_request(dict(asset_form(), mode='hybrid'))

    def test_triposr_runs_local_cli_and_publishes_valid_geometry(self):
        for name in TRIPOSR_FILES:
            marker = self.settings.triposr / name
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_bytes(b'fixture')
        request, images = parse_request(asset_form())
        model = {'local_model': LOCAL_TRIPOSR, 'workflow_revision': 'triposr-1'}
        job = self.store.create(request, model, images)
        run = self.store.directory(job['id'])
        self.assertFalse((run / 'workflow-api.json').exists())

        def runner(command, **options):
            self.assertEqual(command[5:7], [str(self.settings.triposr / 'run.py'), str(run / 'refs' / 'front.png')])
            self.assertEqual(options['env']['HF_HUB_OFFLINE'], '1')
            self.assertEqual(options['stdin'], subprocess.DEVNULL)
            destination = Path(command[command.index('--output-dir') + 1]) / '0'
            destination.mkdir()
            (destination / 'mesh.glb').write_bytes(GLB)

        with patch('fablespool.workflow.subprocess.run', side_effect=runner):
            triposr_geometry(self.settings, job, run)
        self.assertEqual((run / 'raw.glb').read_bytes(), GLB)
