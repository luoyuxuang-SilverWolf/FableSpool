import base64
import hashlib
import json
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fablespool.artifacts import available_artifacts, committed_outputs, required_outputs, validate_snapshot
from fablespool.jobs import MESHY_MODEL, TOKENHUB_MULTIVIEW, TRIPO_MODEL, JobStore, parse_request, timestamp
from fablespool.workflow import (MESHY_MULTI_IMAGE, TOKENHUB_URL, TRIPO_URL, TRIPO_VERSION, EndpointHTTPError,
                                Settings, WorkflowError, run_job)


GLB = struct.pack('<4sIIII', b'glTF', 2, 20, 0, 0x4E4F534A)
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\nmock').decode()


def form(mode='local'):
    return {'title': '银狼胸像', 'kind': 'figurine', 'mode': mode, 'cloud_confirmed': True,
            'height_mm': 100, 'base_mm': 10, 'images': {'front': PNG},
            'print': {'nozzle_mm': 0.4, 'layer_height_mm': 0.16, 'material': 'PLA'}}


class PipelineTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = JobStore(directory.name)
        self.settings = Settings({'FABLE_BLENDER': 'blender'})

    def create(self, mode='local'):
        request, images = parse_request(form(mode))
        workflow = {'1': {'class_type': 'LoadImage', 'inputs': {'image': 'FABLE_FRONT'}}}
        return self.store.create(request, self.settings.models(mode, 'figurine'), images, workflow)

    def finish(self, command, directory, *_):
        self.assertIn('--background', command)
        for name in ('model.blend', 'bust.stl', 'base.stl', 'geometry.json', 'front.png', 'left.png', 'back.png'):
            (directory / name).write_bytes(b'mock')

    def create_meshy(self):
        self.settings.meshy_key = 'test-only-meshy-key'
        left = base64.b64encode(b'\xff\xd8\xff left').decode()
        request, images = parse_request(dict(form('cloud_api'), cloud_model=MESHY_MODEL,
                                             images={'left': left, 'front': PNG}))
        job = self.store.create(request, self.settings.models('cloud_api', 'figurine', MESHY_MODEL), images)
        (self.store.directory(job['id']) / 'plan.json').write_text('{}')
        return job, left

    def test_meshy_sends_front_first_and_resumes_download_without_resubmitting(self):
        job, side = self.create_meshy()
        finished = {'status': 'SUCCEEDED', 'model_urls': {'glb': 'https://assets.meshy.ai/test.glb'},
                    'consumed_credits': 25}
        with patch('fablespool.workflow.meshy_request', side_effect=[{'result': 'mesh-one'}, finished, finished]) as mesh, \
                patch('fablespool.workflow.fetch', side_effect=[WorkflowError('下载中断。'), GLB]), \
                patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, self.store, self.store.claim())
            partial = self.store.get(job['id'])
            self.assertEqual((partial['status'], partial['stage']), ('blocked', 'geometry'))
            self.assertEqual(partial['details']['meshy_attempt']['job_id'], 'mesh-one')
            self.store.retry(job['id'])
            run_job(self.settings, self.store, self.store.claim())
        result = self.store.get(job['id'])
        self.assertEqual(result['status'], 'awaiting_slice')
        self.assertEqual(result['details']['meshy_attempt']['credits'], 25)
        self.assertEqual(mesh.call_args_list[0].args[1:], (MESHY_MULTI_IMAGE, {
            'ai_model': MESHY_MODEL, 'geometry_resolution': '2k', 'should_texture': False,
            'should_remesh': False, 'target_formats': ['glb'],
            'image_urls': ['data:image/png;base64,' + PNG, 'data:image/jpeg;base64,' + side],
        }))
        self.assertEqual([call.args[1] for call in mesh.call_args_list[1:]], [MESHY_MULTI_IMAGE + '/mesh-one'] * 2)

    def test_meshy_ambiguous_submission_requires_paid_confirmation(self):
        job, _ = self.create_meshy()
        with patch('fablespool.workflow.meshy_request', side_effect=EndpointHTTPError(502)) as mesh:
            run_job(self.settings, self.store, self.store.claim())
            saved = self.store.get(job['id'])
            self.assertEqual(saved['details']['failure_code'], 'meshy_submit_unknown')
            with self.assertRaises(ValueError):
                self.store.retry(job['id'])
            retried = self.store.retry(job['id'], allow_paid=True)
            self.assertNotIn('meshy_attempt', retried['details'])
            self.assertEqual(retried['details']['meshy_prior_attempts'], [saved['details']['meshy_attempt']])
        mesh.assert_called_once()

    def create_tripo(self, images):
        self.settings.tripo_key = 'test-only-tripo-key'
        request, decoded = parse_request(dict(form('cloud_api'), cloud_model=TRIPO_MODEL, images=images))
        job = self.store.create(request, self.settings.models('cloud_api', 'figurine', TRIPO_MODEL), decoded)
        (self.store.directory(job['id']) / 'plan.json').write_text('{}')
        return job

    def test_tripo_uploads_named_views_and_resumes_download_without_resubmitting(self):
        jpeg = b'\xff\xd8\xff back'
        job = self.create_tripo({'back': base64.b64encode(jpeg).decode(), 'front': PNG})
        headers = {'Authorization': 'Bearer ' + self.settings.tripo_key}
        result_url = 'https://cdn.tripo3d.ai/output/model.glb'
        finished = {'code': 0, 'data': {'status': 'success', 'output': {'model_url': result_url},
                                        'credits_consumed': 40}}
        with patch('fablespool.workflow.json_api', side_effect=[
                {'code': 0, 'data': {'task_id': 'tripo-task'}}, finished, finished]) as tripo, \
                patch('fablespool.workflow.fetch', side_effect=[
                    b'{"code":0,"data":{"file_token":"file_front"}}',
                    b'{"code":0,"data":{"file_token":"file_back"}}',
                    WorkflowError('下载中断。'), GLB]) as fetch, \
                patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, self.store, self.store.claim())
            blocked = self.store.get(job['id'])
            self.assertEqual((blocked['status'], blocked['stage']), ('blocked', 'geometry'))
            self.assertEqual(blocked['details']['tripo_attempt']['job_id'], 'tripo-task')
            self.assertFalse(blocked['details'].get('paid_confirmation_required'))
            self.store.retry(job['id'])
            run_job(self.settings, self.store, self.store.claim())
        for call, data in zip(fetch.call_args_list[:2], (base64.b64decode(PNG), jpeg)):
            url, body, sent_headers = call.args
            self.assertEqual(url, TRIPO_URL + '/files')
            self.assertEqual(sent_headers['Authorization'], headers['Authorization'])
            self.assertIn('multipart/form-data; boundary=', sent_headers['Content-Type'])
            self.assertIn(b'name="file"', body)
            self.assertIn(data, body)
        self.assertEqual([call.args for call in fetch.call_args_list[2:]], [(result_url,), (result_url,)])
        self.assertEqual(tripo.call_args_list[0].args, (TRIPO_URL + '/generation/multiview-to-model', {
            'model': TRIPO_VERSION, 'geometry_quality': 'detailed', 'texture': False, 'pbr': False, 'export_uv': False,
            'inputs': [{'front': 'file_front'}, {'back': 'file_back'}],
        }))
        self.assertEqual([call.args for call in tripo.call_args_list[1:]], [(TRIPO_URL + '/tasks/tripo-task', None)] * 2)
        completed = self.store.get(job['id'])
        self.assertEqual(completed['status'], 'awaiting_slice')
        self.assertEqual(completed['details']['tripo_attempt']['credits'], 40)

    def test_tripo_single_view_submission_with_unknown_outcome_requires_paid_confirmation(self):
        job = self.create_tripo({'front': PNG})
        with patch('fablespool.workflow.tripo_upload', return_value='file_front'), \
                patch('fablespool.workflow.json_api', side_effect=EndpointHTTPError(502)) as tripo:
            run_job(self.settings, self.store, self.store.claim())
        tripo.assert_called_once()
        url, payload = tripo.call_args.args
        self.assertEqual(url, TRIPO_URL + '/generation/image-to-model')
        self.assertEqual(payload['input'], 'file_front')
        saved = self.store.get(job['id'])
        self.assertEqual(saved['details']['failure_code'], 'tripo_submit_unknown')
        with self.assertRaises(ValueError):
            self.store.retry(job['id'])
        retried = self.store.retry(job['id'], allow_paid=True)
        self.assertNotIn('tripo_attempt', retried['details'])
        self.assertEqual(retried['details']['tripo_prior_attempts'], [saved['details']['tripo_attempt']])

    def test_tripo_rejected_request_can_be_retried_after_recharge(self):
        job = self.create_tripo({'front': PNG})
        with patch('fablespool.workflow.tripo_upload', return_value='file_front'), \
                patch('fablespool.workflow.json_api', return_value={'code': 2010, 'message': 'private response'}):
            run_job(self.settings, self.store, self.store.claim())
        saved = self.store.get(job['id'])
        self.assertEqual(saved['details']['failure_code'], 'tripo_submit_rejected')
        self.assertIn('积分不足', saved['error'])
        self.assertNotIn('private response', saved['error'])
        self.assertNotIn('tripo_attempt', saved['details'])
        self.assertEqual(self.store.retry(job['id'])['status'], 'queued')

    def test_local_generation_retains_task_sizes_and_requires_print_checks_in_order(self):
        job = self.create()
        directory = self.store.directory(job['id'])

        def local_api(url, payload=None, **_):
            if url.endswith('/api/generate'):
                self.assertEqual(payload['keep_alive'], 0)
                return {'response': '{"summary":"规划","checks":[]}'}
            if url.endswith('/prompt'):
                self.assertEqual(payload['prompt']['1']['inputs']['image'], 'upload.png')
                return {'prompt_id': 'job-1'}
            if url.endswith('/history/job-1'):
                return {'job-1': {'outputs': {'22': {'3d': [{'filename': 'result.glb', 'type': 'output'}]}}}}
            raise AssertionError(url)

        with patch('fablespool.workflow.comfy_upload', return_value='upload.png'), \
                patch('fablespool.workflow.json_api', side_effect=local_api), \
                patch('fablespool.workflow.fetch', return_value=GLB), \
                patch('fablespool.workflow.shutil.which', return_value=None), \
                patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, self.store, self.store.claim())
        saved = self.store.get(job['id'])
        self.assertEqual(saved['status'], 'awaiting_slice', saved['error'])
        self.assertEqual(saved['request']['height_mm_including_base'], 100)
        self.assertEqual(saved['details']['comfy_prompt_id'], 'job-1')
        self.assertEqual((directory / 'raw.glb').read_bytes(), GLB)
        snapshot = json.loads((directory / 'task.json').read_text(encoding='utf-8'))
        self.assertEqual(snapshot['schema_version'], 1)
        self.assertEqual(snapshot['job_id'], job['id'])
        self.assertEqual(snapshot['input_files']['front']['sha256'], hashlib.sha256(base64.b64decode(PNG)).hexdigest())
        manifest = json.loads((directory / 'artifacts.json').read_text(encoding='utf-8'))
        self.assertEqual([item['name'] for item in manifest['outputs']], list(required_outputs(saved['request'])))
        self.assertTrue(all(item['sha256'] == hashlib.sha256(b'mock').hexdigest() for item in manifest['outputs']))
        with self.assertRaises(ValueError):
            self.store.mark(job['id'], 'printed', 'oops')
        self.store.mark(job['id'], 'sliced', '逐层检查通过')
        self.assertEqual(self.store.mark(job['id'], 'printed', '试装通过')['status'], 'printed')

    def test_uncertain_cloud_submit_requires_consent_after_restart(self):
        job = self.create('cloud_api')
        self.store.claim()
        detail = {'tencent_attempt': {'started_at': timestamp(), 'region': 'region'}}
        self.store.update(job['id'], 'running', 'geometry', detail)
        self.store.recover()
        (self.store.directory(job['id']) / 'plan.json').write_text('{}')
        client = SimpleNamespace()
        with patch('fablespool.workflow.tencent', return_value=(client, None, 'region')):
            run_job(self.settings, self.store, self.store.claim())
        saved = self.store.get(job['id'])
        self.assertTrue(saved['details']['paid_confirmation_required'])
        with self.assertRaises(ValueError):
            self.store.retry(job['id'])
        job = self.store.retry(job['id'], allow_paid=True)
        self.assertNotIn('tencent_attempt', job['details'])
        self.assertEqual(job['details']['tencent_prior_attempts'], [detail['tencent_attempt']])

    def test_confirmed_tencent_billing_rejection_explains_block_and_keeps_attempt(self):
        job = self.create('cloud_api')
        directory = self.store.directory(job['id'])
        (directory / 'plan.json').write_text('{}')
        rejection = RuntimeError('private provider response')
        rejection.code = 'ResourceUnavailable.NotExist'
        rejection.requestId = '11111111-2222-4333-8444-555555555555'
        client = SimpleNamespace(SubmitHunyuanTo3DProJob=Mock(side_effect=rejection))
        models = SimpleNamespace(SubmitHunyuanTo3DProJobRequest=Mock)
        with patch('fablespool.workflow.tencent', return_value=(client, models, 'region')):
            run_job(self.settings, self.store, self.store.claim())
        saved = self.store.get(job['id'])
        self.assertEqual((saved['status'], saved['stage']), ('blocked', 'geometry'))
        self.assertIn(rejection.code, saved['error'])
        self.assertNotIn('private provider response', saved['error'])
        self.assertEqual(saved['details']['failure_code'], 'tencent_billing_unavailable')
        self.assertNotIn('paid_confirmation_required', saved['details'])
        self.assertNotIn('tencent_attempt', saved['details'])
        attempt, = saved['details']['tencent_prior_attempts']
        self.assertEqual((attempt['status'], attempt['request_id']), ('rejected', rejection.requestId))
        self.assertEqual(self.store.retry(job['id'])['status'], 'queued')
        client.SubmitHunyuanTo3DProJob.assert_called_once()

    def test_cloud_download_interruption_resumes_original_job_without_resubmitting(self):
        job = self.create('cloud_api')
        self.settings.ali_key = 'mock-key'
        file = SimpleNamespace(Type='GLB', Url='https://example.com/result.glb')

        def submit(request):
            payload = json.loads(request.from_json_string.call_args.args[0])
            self.assertEqual(payload['GenerateType'], 'Geometry')
            self.assertEqual(payload['ImageBase64'], PNG)
            return SimpleNamespace(JobId='paid-1', RequestId='request-1')

        def query(request):
            self.assertEqual(request.JobId, 'paid-1')
            return SimpleNamespace(Status='DONE', ResultCreditConsumed=10, ResultCreditDetails='{}', ResultFile3Ds=[file])

        client = SimpleNamespace(SubmitHunyuanTo3DProJob=Mock(side_effect=submit),
                                 QueryHunyuanTo3DProJob=Mock(side_effect=query))
        models = SimpleNamespace(SubmitHunyuanTo3DProJobRequest=Mock, QueryHunyuanTo3DProJobRequest=SimpleNamespace)
        planner_reply = {'choices': [{'message': {'content': '{"summary":"规划","checks":[]}'}}]}
        directory = self.store.directory(job['id'])
        with patch('fablespool.workflow.tencent', return_value=(client, models, 'region')), \
                patch('fablespool.workflow.json_api', return_value=planner_reply) as planner, \
                patch('fablespool.workflow.fetch', side_effect=[WorkflowError('响应中断。', 'transfer_interrupted'), GLB]), \
                patch('fablespool.workflow.run_tool', side_effect=self.finish) as exporter:
            run_job(self.settings, self.store, self.store.claim())
            failed = self.store.get(job['id'])
            self.assertEqual((failed['status'], failed['stage']), ('blocked', 'geometry'))
            self.assertEqual(failed['details']['failure_code'], 'transfer_interrupted')
            self.assertEqual(failed['details']['tencent_attempt']['job_id'], 'paid-1')
            self.assertNotIn('raw.glb', available_artifacts(directory, failed))
            exporter.assert_not_called()
            restarted = JobStore(self.store.root)
            restarted.recover()
            restarted.retry(job['id'])
            run_job(self.settings, restarted, restarted.claim())
            planner.assert_called_once()
            exporter.assert_called_once()
        saved = self.store.get(job['id'])
        self.assertEqual(saved['status'], 'awaiting_slice', saved['error'])
        self.assertEqual(saved['details']['tencent_attempt']['credits'], 10)
        self.assertNotIn('failure_code', saved['details'])
        client.SubmitHunyuanTo3DProJob.assert_called_once()
        self.assertEqual(client.QueryHunyuanTo3DProJob.call_count, 2)

    def test_tokenhub_reuses_job_id_after_interrupted_download(self):
        self.settings.tokenhub_key = 'test-only-tokenhub-key'
        job = self.create('cloud_api')
        directory = self.store.directory(job['id'])
        (directory / 'plan.json').write_text('{}')
        result_url = 'https://example.com/tokenhub.glb'
        complete = {'status': 'completed', 'data': [{'type': 'glb', 'url': result_url}]}
        responses = [{'id': 'tokenhub-job-1', 'request_id': 'request-1'}, complete, complete]
        with patch('fablespool.workflow.json_api', side_effect=responses) as network, \
                patch('fablespool.workflow.fetch', side_effect=[WorkflowError('响应中断。', 'transfer_interrupted'), GLB]), \
                patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, self.store, self.store.claim())
            saved = self.store.get(job['id'])
            self.assertEqual(saved['details']['tokenhub_attempt']['job_id'], 'tokenhub-job-1')
            self.assertEqual(saved['status'], 'blocked')
            self.store.retry(job['id'])
            run_job(self.settings, self.store, self.store.claim())
        self.assertEqual(self.store.get(job['id'])['status'], 'awaiting_slice')
        submit, first_query, resumed_query = network.call_args_list
        self.assertEqual(submit.args, (TOKENHUB_URL + '/api/3d/submit', {
            'model': 'hy-3d-3.1', 'generate_type': 'Geometry', 'face_count': 150000, 'image_base64': PNG,
        }))
        self.assertEqual(submit.kwargs['headers']['Authorization'], 'Bearer test-only-tokenhub-key')
        self.assertEqual(first_query.args, (TOKENHUB_URL + '/api/3d/query', {
            'model': 'hy-3d-3.1', 'id': 'tokenhub-job-1',
        }))
        self.assertEqual(first_query, resumed_query)

    def test_tokenhub_submit_timeout_requires_confirmation(self):
        self.settings.tokenhub_key = 'test-only-tokenhub-key'
        job = self.create('cloud_api')
        (self.store.directory(job['id']) / 'plan.json').write_text('{}')
        with patch('fablespool.workflow.json_api', side_effect=WorkflowError('连接中断。')) as network:
            run_job(self.settings, self.store, self.store.claim())
        saved = self.store.get(job['id'])
        self.assertTrue(saved['details']['paid_confirmation_required'])
        with self.assertRaises(ValueError):
            self.store.retry(job['id'])
        retried = self.store.retry(job['id'], allow_paid=True)
        self.assertNotIn('tokenhub_attempt', retried['details'])
        self.assertEqual(retried['details']['tokenhub_prior_attempts'], [saved['details']['tokenhub_attempt']])
        network.assert_called_once()

    def test_native_multiview_uses_selected_cloud_model_and_keeps_signed_links_private(self):
        request, images = parse_request(dict(form('cloud_api'), cloud_model=TOKENHUB_MULTIVIEW))
        with self.assertRaisesRegex(ValueError, 'TokenHub API Key'):
            self.settings.models('cloud_api', 'figurine', TOKENHUB_MULTIVIEW)
        self.settings.tokenhub_key = 'test-only-tokenhub-key'
        self.settings.tokenhub_model = 'hy-3d-3.0'
        models = self.settings.models('cloud_api', 'figurine', TOKENHUB_MULTIVIEW)
        for invalid in ({}, {'left': 'http://assets.example.com/side.png'}, {'right': 'https://127.0.0.1/a.png'}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.store.create(request, models, images, cloud_views=invalid)
        side = 'https://assets.example.com/right.png?signature=private-test'
        back = 'https://assets.example.com/back.png'
        job = self.store.create(request, models, images, cloud_views={'right': side, 'back': back})
        run = self.store.directory(job['id'])
        validate_snapshot(run, job)
        self.assertNotIn('private-test', (run / 'task.json').read_text(encoding='utf-8'))
        (run / 'plan.json').write_text('{}')
        replies = [{'id': 'native-one'}, {'status': 'completed', 'data': [{'type': 'glb', 'url': 'https://example.com/out'}]}]
        with patch('fablespool.workflow.tokenhub_request', side_effect=replies) as remote, \
                patch('fablespool.workflow.fetch', return_value=GLB), \
                patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, self.store, self.store.claim())
        self.assertEqual(self.store.get(job['id'])['status'], 'awaiting_slice')
        self.assertEqual(remote.call_args_list[0].args[2], {
            'model': 'hy-3d-3.1', 'generate_type': 'Geometry', 'face_count': 150000, 'image_base64': PNG,
            'multi_view_images': [{'view_type': 'back', 'view_image_url': back},
                                  {'view_type': 'right', 'view_image_url': side}],
        })
        self.assertEqual(remote.call_args_list[1].args[2], {'model': 'hy-3d-3.1', 'id': 'native-one'})

    def test_local_worker_restart_queries_the_saved_prompt(self):
        job = self.create()
        directory = self.store.directory(job['id'])

        def interrupted(url, payload=None, **_):
            if url.endswith('/api/generate'):
                return {'response': '{"summary":"规划","checks":[]}'}
            if url.endswith('/prompt'):
                return {'prompt_id': 'saved-local-123'}
            raise KeyboardInterrupt

        with patch('fablespool.workflow.comfy_upload', return_value='upload.png'), \
                patch('fablespool.workflow.json_api', side_effect=interrupted), \
                patch('fablespool.workflow.shutil.which', return_value=None), self.assertRaises(KeyboardInterrupt):
            run_job(self.settings, self.store, self.store.claim())
        saved = self.store.get(job['id'])
        self.assertEqual((saved['status'], saved['stage']), ('running', 'geometry'))
        self.assertEqual(saved['details']['comfy_prompt_id'], 'saved-local-123')
        inputs_before = (directory / 'task.json').read_bytes()

        def resume(url, **_):
            self.assertTrue(url.endswith('/history/saved-local-123'), url)
            return {'saved-local-123': {'outputs': {'one': {'models': [{'filename': 'model.glb'}]}}}}

        restarted = JobStore(self.store.root)
        restarted.recover()
        with patch('fablespool.workflow.json_api', side_effect=resume), \
                patch('fablespool.workflow.fetch', return_value=GLB), \
                patch('fablespool.workflow.shutil.which', return_value=None), \
                patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, restarted, restarted.claim())
        saved = restarted.get(job['id'])
        self.assertEqual(saved['status'], 'awaiting_slice', saved['error'])
        self.assertEqual((directory / 'task.json').read_bytes(), inputs_before)

    def test_failed_export_is_private_and_committed_export_survives_restart(self):
        job = self.create()
        directory = self.store.directory(job['id'])
        (directory / 'plan.json').write_text('{}')
        (directory / 'raw.glb').write_bytes(GLB)
        (directory / 'base.stl').write_bytes(b'old partial attempt')

        def incomplete(command, staging, *_):
            self.finish(command, staging)
            (staging / 'base.stl').unlink()

        with patch('fablespool.workflow.run_tool', side_effect=incomplete):
            run_job(self.settings, self.store, self.store.claim())
        failed = self.store.get(job['id'])
        self.assertEqual(failed['details']['failure_code'], 'export_incomplete')
        self.assertEqual(available_artifacts(directory, failed), ['task.json', 'plan.json', 'raw.glb'])
        self.assertFalse((directory / 'artifacts.json').exists())

        self.store.retry(job['id'])
        with patch('fablespool.workflow.run_tool', side_effect=self.finish):
            run_job(self.settings, self.store, self.store.claim())
        self.assertEqual((directory / 'base.stl').read_bytes(), b'mock')
        self.store.update(job['id'], 'running', 'postprocess', {})
        self.store.recover()
        with patch('fablespool.workflow.run_tool') as exporter:
            run_job(self.settings, self.store, self.store.claim())
            exporter.assert_not_called()
        saved = self.store.get(job['id'])
        self.assertEqual(saved['status'], 'awaiting_slice')
        self.assertIn('artifacts.json', available_artifacts(directory, saved))
        with (directory / 'base.stl').open('ab') as output:
            output.write(b'extra')
        self.assertEqual(committed_outputs(directory, saved), ())

    def test_completed_legacy_runs_keep_original_downloads(self):
        job = self.create()
        directory = self.store.directory(job['id'])
        (directory / 'task.json').write_text('{}')
        self.finish(['--background'], directory)
        self.store.update(job['id'], 'sliced', 'sliced', {})
        saved = self.store.get(job['id'])
        self.assertIn('bust.stl', available_artifacts(directory, saved))
        self.assertNotIn('artifacts.json', available_artifacts(directory, saved))

    def test_changed_reference_stops_before_invoking_provider(self):
        job = self.create('cloud_api')
        directory = self.store.directory(job['id'])
        original = directory / job['request']['source_views']['front']
        data = original.read_bytes()
        original.write_bytes(data[:-1] + b'x')
        with patch('fablespool.workflow.plan') as planner, patch('fablespool.workflow.tencent') as provider:
            run_job(self.settings, self.store, self.store.claim())
            planner.assert_not_called()
            provider.assert_not_called()
        saved = self.store.get(job['id'])
        self.assertEqual(saved['details']['failure_code'], 'invalid_task_snapshot')
        self.assertEqual(saved['status'], 'blocked')

    def test_server_does_not_allow_missing_cloud_consent(self):
        request = form('cloud_api')
        request.pop('cloud_confirmed')
        with self.assertRaisesRegex(ValueError, '确认'):
            parse_request(request)


if __name__ == '__main__':
    unittest.main()
