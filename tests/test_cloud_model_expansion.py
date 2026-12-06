import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fablespool.artifacts import CLOUD_VIEWS_FILE, GLB_NAME, QUAD_FBX, available_artifacts, validate_snapshot
from fablespool.cloud_models import (HI3D, HY36, HY_EXPRESS, MESHY_LITE, MESHY_STANDARD, MESHY_T25,
                                     RODIN, TRELLIS, TRIPO_P2)
from fablespool.jobs import JobStore
from fablespool.workbench import Workbench
from fablespool.workflow import (FAL_ROUTE, MESHY_MULTI_IMAGE, MESHY_SINGLE_IMAGE, TRIPO_P2_VERSION, Settings, WorkflowError,
                                fal_geometry, meshy_geometry, tokenhub_geometry, tripo_geometry)

from test_workflow import GLB, PNG, form


class CloudModelExpansionTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        blender = Path(folder.name) / 'blender.exe'
        blender.touch()
        self.store = JobStore(folder.name)
        self.settings = Settings({'FABLE_BLENDER': str(blender), 'TOKENHUB_API_KEY': 'tokenhub-test',
                                  'MESHY_API_KEY': 'meshy-test', 'TRIPO_API_KEY': 'tripo-test', 'FAL_KEY': 'fal-test'})
        self.app = Workbench(self.store, self.settings)
        self.addCleanup(self.app.local_models.close)
        self.model_url = 'https://models.example.com/asset.glb'

    def create(self, model, **fields):
        job, status = self.app.request('/api/jobs', dict(form('cloud_api'), cloud_model=model, **fields))
        self.assertEqual(status, 201)
        return job, self.store.directory(job['id'])

    def test_catalog_lists_all_nine_choices(self):
        config, status = self.app.request('/api/config', None)
        self.assertEqual(status, 200)
        models = {item['id']: item for item in config['cloud_catalog']['models']}
        expected = {HY36: 'tokenhub', HY_EXPRESS: 'tokenhub', MESHY_LITE: 'meshy', MESHY_STANDARD: 'meshy',
                    RODIN: 'tokenhub', HI3D: 'tokenhub', TRIPO_P2: 'tripo', MESHY_T25: 'meshy', TRELLIS: 'fal'}
        self.assertEqual({name: models[name]['provider'] for name in expected}, expected)
        self.assertTrue(config['cloud_api']['fal_configured'])
        self.assertNotIn('fal-test', json.dumps(config))

    def test_tokenhub_models_send_provider_specific_payload_and_download(self):
        front = 'https://photos.example.com/front.jpg?signature=private'
        left = 'https://photos.example.com/left.jpg'
        angle = 'https://photos.example.com/angle.jpg'
        cases = (
            (HY36, {}, {'generate_type': 'Geometry', 'image_base64': PNG}, [{'type': 'glb', 'url': self.model_url}]),
            (HY_EXPRESS, {}, {'enable_geometry': True, 'result_format': 'glb', 'image_base64': PNG},
             [{'type': 'glb', 'url': self.model_url}]),
            (HI3D, {}, {'request_type': 1, 'format': 2, 'image_base64': PNG}, {'url': self.model_url}),
            (HI3D, {'front': front, 'left': left}, {'multi_images': [front, left], 'multi_images_bit': '1010'},
             {'url': self.model_url}),
            (RODIN, {'front': front, 'left': left, 'left_front': angle},
             {'images': [front, left, angle], 'image_label': ['F', 'L', 'FL'], 'material': 'None',
              'geometry_file_format': 'glb'}, [{'name': 'asset.glb', 'url': self.model_url}]),
        )
        for model, links, expected, files in cases:
            with self.subTest(model=model, links=bool(links)):
                job, directory = self.create(model, confirmed_provider='tokenhub', cloud_views=links)
                validate_snapshot(directory, job)
                if links:
                    self.assertEqual(json.loads((directory / CLOUD_VIEWS_FILE).read_text(encoding='utf-8')), links)
                    self.assertNotIn('signature=private', json.dumps(job))
                details = {}
                with patch('fablespool.workflow.tokenhub_request', side_effect=[
                        {'id': 'unit-task'}, {'status': 'completed', 'data': files}]) as service, \
                        patch('fablespool.workflow.fetch', return_value=GLB):
                    tokenhub_geometry(self.settings, job, directory, details, Mock())
                self.assertEqual((directory / GLB_NAME).read_bytes(), GLB)
                self.assertEqual(details['tokenhub_attempt']['job_id'], 'unit-task')
                payload = service.call_args_list[0].args[2]
                self.assertEqual(payload['model'], model)
                self.assertEqual({name: payload[name] for name in expected}, expected)
                if model == HY_EXPRESS:
                    self.assertNotIn('face_count', payload)

    def test_model_input_requirements_apply_before_queueing(self):
        with self.assertRaisesRegex(ValueError, '一张正面'):
            self.create(MESHY_T25, images={'front': PNG, 'back': PNG})
        with self.assertRaises(ValueError):
            self.create(RODIN)
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            self.create(RODIN, cloud_views={'front': 'https://127.0.0.1/secret'})
        with self.assertRaisesRegex(ValueError, '侧背图'):
            self.create(HI3D, cloud_views={'front': 'https://photos.example.com/front.jpg'})

    def test_meshy_variants_select_correct_route_on_submit_and_poll(self):
        cases = ((MESHY_LITE, MESHY_MULTI_IMAGE, {'ai_model': MESHY_LITE, 'should_remesh': True}),
                 (MESHY_STANDARD, MESHY_MULTI_IMAGE, {'ai_model': 'meshy-7.1', 'geometry_resolution': 'standard'}),
                 (MESHY_T25, MESHY_SINGLE_IMAGE, {'ai_model': MESHY_T25, 'model_type': 'smart-topology',
                                                  'image_url': 'data:image/png;base64,' + PNG, 'target_polycount': 15000}))
        for model, route, expected in cases:
            with self.subTest(model=model):
                job, directory = self.create(model, confirmed_provider='meshy')
                with patch('fablespool.workflow.meshy_request', side_effect=[
                        {'result': 'mesh-id'}, {'status': 'SUCCEEDED', 'model_urls': {'glb': self.model_url}}]) as service, \
                        patch('fablespool.workflow.fetch', return_value=GLB):
                    meshy_geometry(self.settings, job, directory, {}, Mock())
                _, path, payload = service.call_args_list[0].args
                self.assertEqual(path, route)
                self.assertEqual({name: payload[name] for name in expected}, expected)
                self.assertEqual(service.call_args_list[1].args[1], route + '/mesh-id')

    def test_tripo_p2_reuses_paid_fbx_when_local_conversion_is_retried(self):
        job, directory = self.create(TRIPO_P2, confirmed_provider='tripo')
        details = {}
        fbx = b'Kaydara FBX Binary  \x00\x1a\x00 original'
        with patch('fablespool.workflow.tripo_upload', return_value='ref-front'), \
                patch('fablespool.workflow.tripo_request', side_effect=[
                    {'task_id': 'quad-id'}, {'status': 'success', 'output': {'model_url': self.model_url}}]) as service, \
                patch('fablespool.workflow.fetch', return_value=fbx), \
                patch('fablespool.workflow.tripo_preview_glb', side_effect=[WorkflowError('conversion failed'), None]):
            with self.assertRaises(WorkflowError):
                tripo_geometry(self.settings, job, directory, details, Mock())
            tripo_geometry(self.settings, job, directory, details, Mock())
        self.assertEqual(service.call_count, 2)
        payload = service.call_args_list[0].args[2]
        self.assertEqual(payload['model'], TRIPO_P2_VERSION)
        self.assertIs(payload['quad'], True)
        self.assertNotIn('geometry_quality', payload)
        self.assertEqual((directory / QUAD_FBX).read_bytes(), fbx)
        self.assertIn(QUAD_FBX, available_artifacts(directory, job))

    def test_trellis_keeps_original_glb_and_resumes_existing_queue_task(self):
        job, directory = self.create(TRELLIS, confirmed_provider='fal')
        details = {}
        completed = {'status': 'COMPLETED'}
        model = {'model_glb': {'url': self.model_url}}
        with patch('fablespool.workflow.fal_request', side_effect=[
                {'request_id': 'trellis-id'}, completed, model, completed, model]) as service, \
                patch('fablespool.workflow.fetch', side_effect=[WorkflowError('download failed'), GLB]):
            with self.assertRaises(WorkflowError):
                fal_geometry(self.settings, job, directory, details, Mock())
            fal_geometry(self.settings, job, directory, details, Mock())
        base = FAL_ROUTE + '/requests/trellis-id'
        self.assertEqual([call.args[1] for call in service.call_args_list],
                         [FAL_ROUTE, base + '/status', base, base + '/status', base])
        self.assertEqual((directory / GLB_NAME).read_bytes(), GLB)
