import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from fablespool.api_errors import ApiError
from fablespool.desktop_production import DesktopProduction
from fablespool.planning_model import install_verified_model, pull_model
from fablespool.workflow import EndpointHTTPError, Settings, WorkflowError, agent_reply, plan_recovery
from test_asset_pipeline import asset_form


class Stream(io.BytesIO):
    status = 200


class PlanningModelTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = DesktopProduction(Path(temporary.name))

    def test_pull_uses_layer_bytes_and_rejects_incomplete_responses(self):
        update = Mock()
        opener = Mock()
        layer = 'sha256:' + 'a' * 64
        rows = [{'status': 'pulling model', 'digest': layer, 'total': 20, 'completed': 7},
                {'status': 'verifying sha256 digest'}, {'status': 'success'}]
        opener.open.return_value = Stream(b'\n'.join(json.dumps(row).encode() for row in rows))
        with patch('fablespool.planning_model.build_opener', return_value=opener):
            pull_model(Settings(), update, Event())
            update.assert_any_call('downloading', downloaded=7, total=20)
            update.assert_any_call('verifying')
            opener.open.return_value = Stream(b'{"status":"pulling manifest"}\n')
            with self.assertRaises(WorkflowError) as error:
                pull_model(Settings(), update, Event())
            self.assertEqual(error.exception.code, 'transfer_interrupted')

    def test_download_failure_and_retry_share_one_diagnostic_case(self):
        route = '/api/local-models/planning'
        model_ready = Event()
        began = Event()
        finish = Event()

        def checks(_):
            return [{'status': 'ready', 'message': 'ready'}, {'status': 'ready' if model_ready.is_set() else 'missing_dependency'}]

        def pull(_, update, __):
            update('downloading', downloaded=3, total=10)
            began.set()
            if not finish.wait(4):
                raise AssertionError('test did not release transfer')
            if not model_ready.is_set():
                response = b'{"error":"x509 certificate failed C:\\private"}'
                opener = Mock()
                opener.open.side_effect = HTTPError('http://localhost', 500, 'error', None, io.BytesIO(response))
                with patch('fablespool.planning_model.build_opener', return_value=opener):
                    pull_model(self.app.cloud.base, update, Event())

        def wait_for(phase):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                state = self.app.request(route)['value']
                if state.get('phase') == phase:
                    return state
                sleep(.02)
            self.fail(f'{phase} not reached, last status {state}')

        with patch.object(self.app.planner, 'ensure_service'), patch('fablespool.planning_model.ollama_checks', checks), \
                patch('fablespool.planning_model.pull_model', side_effect=pull) as fetch:
            self.app.request(route, {'action': 'download'})
            self.assertTrue(began.wait(4))
            self.app.request(route, {'action': 'download'})
            self.assertEqual(wait_for('downloading')['downloaded'], 3)
            self.assertEqual(fetch.call_count, 1)
            finish.set()
            failed = wait_for('failed')
            self.assertEqual(failed['error_code'], 'planner_registry_tls')
            entries = self.app.activity.preview(case_id=failed['diagnostic_id'])
            self.assertTrue(any(row.get('http_status') == 500 and row.get('planning_model') == 'qwen2.5:3b' for row in entries))
            self.assertNotIn('private', str(entries))
            began.clear()
            finish.clear()
            self.app.request(route, {'action': 'download'})
            self.assertTrue(began.wait(4))
            model_ready.set()
            finish.set()
            self.assertEqual(wait_for('completed')['diagnostic_id'], failed['diagnostic_id'])

    def test_missing_planner_is_reported_before_creating_a_job(self):
        checks = [{'status': 'ready'}, {'status': 'missing_dependency'}]
        with patch.object(self.app, 'workers_online', return_value=True), \
                patch('fablespool.desktop_production.ollama_checks', return_value=checks):
            with self.assertRaises(ApiError) as error:
                self.app.request('/api/jobs', asset_form())
        self.assertEqual(error.exception.code, 'planner_model_missing')
        self.assertEqual(error.exception.details['settings_section'], 'local')
        self.assertFalse(self.app.store.list())

    def test_worker_404_identifies_missing_model_without_retrying(self):
        job = {'request': {'mode': 'local'}, 'models': {'planning': 'qwen2.5:3b'}, 'details': {}}
        with patch('fablespool.workflow.json_api', side_effect=[EndpointHTTPError(404), {'models': []}]):
            with self.assertRaises(EndpointHTTPError) as error:
                agent_reply(Settings(), job, 'test prompt', {}, Path())
        self.assertEqual(error.exception.code, 'planner_model_missing')
        self.assertFalse(plan_recovery(job, Path(), 'plan', error.exception, Mock()))

    def test_official_fallback_retries_a_bad_initial_range_on_the_other_official_host(self):
        unusable = Mock(status=206, headers={'Content-Range': 'bytes 0-63/1929903008'})
        usable = Mock(status=206, headers={'Content-Range': 'bytes 0-0/1929903008'})
        opener = Mock()
        opener.open.side_effect = [unusable, usable]

        def download(open_blob, url, *_):
            self.assertIs(open_blob(url, {'Range': 'bytes=0-0'}), usable)
            raise WorkflowError('Stop after validating the official source', 'test_done')

        with patch('fablespool.planning_model.build_opener', return_value=opener), \
                patch('fablespool.planning_model.shutil.disk_usage', return_value=Mock(free=5 * 1024**3)), \
                patch('fablespool.planning_model.download_archive', side_effect=download):
            with self.assertRaises(WorkflowError) as error:
                install_verified_model(self.app.cloud.base, Mock(), Event())
        self.assertEqual(error.exception.code, 'test_done')
        unusable.close.assert_called_once()
        urls = [call.args[0].host for call in opener.open.call_args_list]
        self.assertEqual(urls, ['ollama.com', 'registry.ollama.ai'])

    def test_reused_process_is_probed_and_ignores_old_process_output(self):
        process = Mock()
        process.poll.return_value = None
        path = self.app.service_log('ollama')
        path.write_text('ModuleNotFoundError from earlier process', encoding='utf-8')
        self.app.launches['ollama'] = (process, monotonic() - 250, path.stat().st_size)
        with patch('fablespool.desktop_production.service_probe', return_value=({'status': 'ready'}, [])) as probe, \
                patch('fablespool.desktop_production.diagnostic') as record:
            self.assertEqual(self.app.start_services('local', 'dimension', wait=True), {'ollama': 'ready'})
        probe.assert_called_once()
        self.assertLess(record.call_args.kwargs['elapsed_ms'], 1000)
        self.assertEqual(record.call_args.kwargs['evidence'], ())
