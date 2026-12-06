import base64
import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from fablespool.artifacts import QUAD_FBX
from fablespool.cloud_models import HY36, MESHY_MODEL, TRIPO_P2
from fablespool.jobs import JobStore, parse_request, timestamp
from fablespool.progress import live_state
from fablespool.queue_runner import process_jobs
from fablespool.workflow import EndpointHTTPError, Settings, WorkflowError, run_job

from test_workflow import GLB, PNG, form


REFERENCE = base64.b64encode(b'\x89PNG\r\n\x1a\n' + struct.pack('>I4sII', 13, b'IHDR', 512, 512)).decode()
MODEL_URL = 'https://example.com/result.glb'
TOKENHUB_RESULT = {'status': 'completed', 'data': [{'type': 'glb', 'url': MODEL_URL}]}


class CloudRunTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(folder.name)
        blender = Path(folder.name) / 'blender.exe'
        blender.touch()
        self.settings = Settings({'FABLE_BLENDER': str(blender), 'TOKENHUB_API_KEY': 'test-tokenhub',
                                  'MESHY_API_KEY': 'test-meshy', 'TRIPO_API_KEY': 'test-tripo',
                                  'DASHSCOPE_API_KEY': 'test-dashscope'})

    def create(self, model=None, image=REFERENCE):
        mode = 'cloud_api' if model else 'local'
        payload = dict(form(mode), cloud_model=model, images={'front': image})
        if not model:
            payload.update(kind='dimension', images={}, length_mm=60, width_mm=40)
        request, images = parse_request(payload)
        job = self.store.create(request, self.settings.models(mode, request['kind'], model), images)
        (self.store.directory(job['id']) / 'plan.json').write_text('{}')
        return job['id']

    def run_next(self, lane):
        job = self.store.claim(lane)
        self.assertIsNotNone(job)
        run_job(self.settings, self.store, job, lane=lane)
        return self.store.get(job['id'])

    def make_due(self, job):
        job['details']['cloud_run']['next_poll_at'] = timestamp()
        self.store.update(job['id'], 'queued', job['stage'], job['details'])

    def fake_export(self, settings, job, directory):
        self.assertTrue((directory / 'raw.glb').is_file())
        (directory / 'bust.stl').write_bytes(b'printed sample')

    def test_pending_cloud_reopens_on_same_id_and_local_worker_continues(self):
        cloud = self.create(HY36)
        local = self.create()
        (self.store.directory(local) / 'raw.glb').write_bytes(GLB)
        with patch('fablespool.workflow.tokenhub_request', side_effect=[
                {'id': 'original'}, {'status': 'queued'}, TOKENHUB_RESULT]) as service, \
                patch('fablespool.workflow.fetch', return_value=GLB), \
                patch('fablespool.workflow.export_outputs', side_effect=self.fake_export):
            waiting = self.run_next('cloud')
            live = live_state(self.store.directory(cloud), waiting)
            self.assertEqual((waiting['status'], live['cloud']['phase']), ('queued', 'remote_queue'))
            self.assertIsNone(live['cloud']['progress'])
            self.assertIsNotNone(live['cloud']['next_poll_at'])
            self.assertIsNone(self.store.claim('cloud'))
            self.assertEqual(self.run_next('local')['id'], local)
            self.store = JobStore(self.store.root)
            self.store.recover()
            self.make_due(self.store.get(cloud))
            ready = self.run_next('cloud')
            self.assertEqual(ready['details']['cloud_run']['phase'], 'local_ready')
            self.assertFalse((self.store.directory(cloud) / 'bust.stl').exists())
            done = self.run_next('local')
            self.assertEqual((done['id'], done['status']), (cloud, 'awaiting_slice'))
            self.assertEqual(done['details']['cloud_run']['phase'], 'done')
        self.assertEqual([call.args[1] for call in service.call_args_list],
                         ['/api/3d/submit', '/api/3d/query', '/api/3d/query'])
        self.assertEqual(service.call_args.args[2]['id'], 'original')

    def test_local_worker_finishes_while_cloud_request_is_still_in_flight(self):
        cloud_started = Event()
        local_finished = Event()
        release_cloud = Event()
        stop = Event()
        self.create(HY36)
        local = self.create()
        (self.store.directory(local) / 'raw.glb').write_bytes(GLB)

        def provider(settings, route, payload, timeout):
            if route.endswith('/submit'):
                return {'id': 'slow'}
            cloud_started.set()
            release_cloud.wait(5)
            return {'status': 'queued'}

        def export(settings, job, directory):
            self.fake_export(settings, job, directory)
            if job['id'] == local:
                local_finished.set()

        workers = [Thread(target=process_jobs, args=(self.store, self.settings, stop), kwargs={'lane': lane})
                   for lane in ('cloud', 'local')]
        with patch('fablespool.workflow.tokenhub_request', side_effect=provider), \
                patch('fablespool.workflow.export_outputs', side_effect=export):
            workers[0].start()
            try:
                self.assertTrue(cloud_started.wait(4))
                workers[1].start()
                self.assertTrue(local_finished.wait(4))
                self.assertFalse(release_cloud.is_set())
            finally:
                stop.set()
                release_cloud.set()
                for worker in workers:
                    if worker.ident:
                        worker.join(5)
        self.assertEqual(self.store.get(local)['status'], 'awaiting_slice')

    def test_real_meshy_progress_and_download_retry_reuse_original_task(self):
        job_id = self.create(MESHY_MODEL)
        ready = {'status': 'SUCCEEDED', 'model_urls': {'glb': MODEL_URL}}
        with patch('fablespool.workflow.meshy_request', side_effect=[
                {'result': 'mesh-original'}, {'status': 'IN_PROGRESS', 'progress': 43}, ready, ready]) as service, \
                patch('fablespool.workflow.fetch', side_effect=[EndpointHTTPError(403), GLB]):
            waiting = self.run_next('cloud')
            self.assertEqual(live_state(self.store.directory(job_id), waiting)['cloud']['progress'], 43)
            self.make_due(waiting)
            stopped = self.run_next('cloud')
            self.assertEqual((stopped['status'], stopped['details']['cloud_run']['phase']), ('blocked', 'downloading'))
            self.assertFalse(stopped['details'].get('paid_confirmation_required'))
            self.store.retry(job_id)
            self.assertEqual(self.run_next('cloud')['details']['cloud_run']['phase'], 'local_ready')
        self.assertEqual([call.args[1] for call in service.call_args_list[1:]], ['/multi-image-to-3d/mesh-original'] * 3)

    def test_temporary_query_backoff_keeps_known_id(self):
        self.create(HY36)
        with patch('fablespool.workflow.tokenhub_request', side_effect=[{'id': 'retry-remote'}, EndpointHTTPError(429, 80)]):
            waiting = self.run_next('cloud')
        self.assertEqual(waiting['status'], 'queued')
        self.assertEqual(waiting['details']['tokenhub_attempt']['job_id'], 'retry-remote')
        self.assertEqual(waiting['details']['cloud_run']['transient_failures'], 1)
        self.assertIsNone(self.store.claim('cloud'))

    def test_asset_postprocess_retry_uses_published_source_without_contacting_provider(self):
        request, images = parse_request(dict(form('cloud_api'), cloud_model=HY36, images={'front': REFERENCE},
                                             pipeline='asset', description='保留面部轮廓', tolerance_mm=0.1))
        job = self.store.create(request, self.settings.models('cloud_api', 'figurine', HY36), images)
        directory = self.store.directory(job['id'])
        (directory / 'plan.json').write_text('{}')
        with patch('fablespool.workflow.tokenhub_request', side_effect=[{'id': 'id'}, TOKENHUB_RESULT]), \
                patch('fablespool.workflow.fetch', return_value=GLB):
            self.run_next('cloud')
        with patch('fablespool.workflow.production_stage', side_effect=WorkflowError('tool stopped', 'export_failed')), \
                patch('fablespool.workflow.tokenhub_request') as service:
            failed = self.run_next('local')
        self.assertEqual(failed['details']['cloud_run']['phase'], 'processing')
        self.assertEqual(failed['status'], 'blocked')
        self.store.retry(job['id'])
        self.assertIsNone(self.store.claim('cloud'))
        with patch('fablespool.workflow.production_stage', return_value={}), \
                patch('fablespool.workflow.tokenhub_request') as resumed:
            finished = self.run_next('local')
        service.assert_not_called()
        resumed.assert_not_called()
        self.assertEqual(finished['status'], 'completed')

    def test_unknown_acceptance_blocks_automatic_resubmission_after_restart(self):
        job_id = self.create(HY36)
        with patch('fablespool.workflow.tokenhub_request', side_effect=WorkflowError('response lost')) as service:
            uncertain = self.run_next('cloud')
        self.assertEqual(uncertain['details']['cloud_run']['phase'], 'submission_unknown')
        self.assertTrue(uncertain['details']['paid_confirmation_required'])
        self.store.recover()
        self.assertIsNone(self.store.claim('cloud'))
        with self.assertRaises(ValueError):
            self.store.retry(job_id)
        self.store.retry(job_id, allow_paid=True)
        service.assert_called_once()
        self.assertIsNotNone(self.store.claim('cloud'))

    def test_missing_tool_and_invalid_reference_block_before_provider_charge(self):
        self.create(HY36, PNG)
        with patch('fablespool.workflow.tokenhub_request') as service:
            blocked = self.run_next('cloud')
            self.assertEqual(blocked['details']['failure_code'], 'invalid_cloud_input')
            self.create(HY36)
            self.settings.blender = None
            blocked = self.run_next('cloud')
            self.assertEqual(blocked['details']['failure_code'], 'tool_not_configured')
        service.assert_not_called()

    def test_changed_credentials_block_remote_resume_and_remain_private(self):
        job_id = self.create(HY36)
        with patch('fablespool.workflow.tokenhub_request', side_effect=[{'id': 'original'}, {'status': 'queued'}]):
            self.make_due(self.run_next('cloud'))
        self.settings.tokenhub_key = 'different-account'
        with patch('fablespool.workflow.tokenhub_request') as service:
            stopped = self.run_next('cloud')
        service.assert_not_called()
        self.assertEqual(stopped['details']['failure_code'], 'cloud_credentials_changed')
        self.assertNotIn('fingerprint', json.dumps(self.store.get(job_id)))

    def test_p2_conversion_runs_only_in_local_lane(self):
        job_id = self.create(TRIPO_P2)
        original = b'Kaydara FBX Binary  \x00\x1a\x00 model'
        with patch('fablespool.workflow.tripo_upload', return_value='reference'), \
                patch('fablespool.workflow.tripo_request', side_effect=[{'task_id': 'original'},
                       {'status': 'success', 'output': {'model_url': MODEL_URL}}]), \
                patch('fablespool.workflow.fetch', return_value=original), \
                patch('fablespool.workflow.tripo_preview_glb') as convert:
            ready = self.run_next('cloud')
        convert.assert_not_called()
        self.assertEqual(ready['details']['cloud_run']['phase'], 'local_ready')
        self.assertEqual((self.store.directory(job_id) / QUAD_FBX).read_bytes(), original)

        def write_glb(settings, directory):
            (directory / 'raw.glb').write_bytes(GLB)

        with patch('fablespool.workflow.tripo_preview_glb', side_effect=write_glb) as convert, \
                patch('fablespool.workflow.tripo_request') as service, \
                patch('fablespool.workflow.export_outputs', side_effect=self.fake_export):
            self.run_next('local')
        convert.assert_called_once()
        service.assert_not_called()
