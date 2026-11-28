import hashlib
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fablespool.api_errors import ApiError
from fablespool.desktop import BackgroundOperations
from fablespool.desktop_production import DesktopProduction
from fablespool.exports import save_files
from fablespool.jobs import JobStore
from fablespool.workbench import Workbench
from fablespool.workflow import Settings

from test_asset_pipeline import asset_form


class WorkbenchRepairTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = JobStore(self.root / 'data')
        self.settings = Settings({}, tools=self.root / 'tools')
        self.app = Workbench(self.store, self.settings)

    def create(self, title, operation_id=None):
        payload = dict(asset_form(), title=title)
        if operation_id:
            payload['operation_id'] = operation_id
        return self.app.request('/api/jobs', payload)[0]

    def test_summary_pages_do_not_inspect_assets_and_keep_global_active_count(self):
        with patch('fablespool.jobs.timestamp', return_value='2026-11-28T00:00:00+00:00'):
            jobs = [self.create('Job {}'.format(i)) for i in range(3)]
        self.store.update(jobs[2]['id'], 'completed', 'output', {})
        with patch('fablespool.workbench.available_artifacts', side_effect=AssertionError('read an asset')):
            page, status = self.app.request('/api/jobs?view=summary&limit=2')
            self.assertEqual(status, 200)
            self.assertEqual([row['id'] for row in page['items']], [jobs[2]['id'], jobs[1]['id']])
            cursor = page['next_cursor'].replace('+', '%2B')
            last, _ = self.app.request('/api/jobs?view=summary&limit=2&cursor=' + cursor)
            self.assertEqual([row['id'] for row in last['items']], [jobs[0]['id']])
            self.assertEqual(last['active_count'], 2)
            results, _ = self.app.request('/api/jobs?view=summary&q=job%201&filter=active')
            self.assertEqual([row['id'] for row in results['items']], [jobs[1]['id']])
            with self.assertRaises(ApiError) as failure:
                self.app.request('/api/jobs?view=summary&limit=1000')
            self.assertEqual(failure.exception.code, 'invalid_query')

    def test_submit_replay_uses_same_job_after_store_reopen(self):
        identifier = 'a' * 32
        job = self.create('Once', identifier)
        self.app = Workbench(JobStore(self.store.root), self.settings)
        self.assertEqual(self.create('Once', identifier)['id'], job['id'])
        result, _ = self.app.request('/api/job-operations/' + identifier)
        self.assertEqual(result, {'job_id': job['id']})
        self.assertEqual(len(self.store.list()), 1)
        with self.assertRaises(ApiError) as failure:
            self.create('Changed', identifier)
        self.assertEqual(failure.exception.code, 'operation_conflict')

    def test_retry_receipt_prevents_requeue_after_work_has_started(self):
        job = self.create('Recover')
        self.store.update(job['id'], 'blocked', 'geometry', {'paid_confirmation_required': True})
        path = '/api/jobs/' + job['id'] + '/retry'
        with self.assertRaises(ApiError) as failure:
            self.app.request(path, {'operation_id': 'c' * 32})
        self.assertEqual(failure.exception.code, 'paid_confirmation_required')
        payload = {'operation_id': 'c' * 32, 'confirm_paid': True}
        self.app.request(path, payload)
        self.assertEqual(self.store.claim()['id'], job['id'])
        result, _ = self.app.request(path, payload)
        self.assertEqual(result['status'], 'running')

    def test_engine_reads_history_when_worker_is_not_alive(self):
        production = DesktopProduction(self.root / 'workspace')
        page = production.request('/api/jobs?view=summary')['value']
        self.assertEqual(page['items'], [])
        self.assertFalse(page['worker_online'])
        with self.assertRaises(ApiError) as failure:
            production.request('/api/jobs', asset_form())
        self.assertEqual(failure.exception.code, 'queue_unavailable')

    def test_uses_shared_tools_after_saved_directory_disappears(self):
        data = self.root / 'local-data'
        workspace = data / 'desktop'
        tools = data / 'tools'
        tools.mkdir(parents=True)
        production = workspace / 'production'
        production.mkdir(parents=True)
        (production / 'local-tools.json').write_text('{"tools": "../missing"}', encoding='utf-8')
        desktop = DesktopProduction(workspace)
        self.assertEqual(desktop.cloud.base.tools, tools.resolve())
        self.assertIn('失效', desktop.tools_warning)

    def test_desktop_diagnostics_wait_for_cold_launch_and_report_missing_service(self):
        workspace = self.root / 'local-data' / 'desktop'
        desktop = DesktopProduction(workspace)
        path = '/api/diagnostics?mode=local&kind=figurine'
        diagnostic = {'checks': [{'id': 'ollama', 'status': 'unreachable'}]}
        with patch.object(desktop, 'start_services') as launch, patch.object(
                desktop.workbench, 'request', return_value=(diagnostic, 200)):
            response = desktop.request(path)['value']
        launch.assert_called_once_with('local', 'figurine', None, local_model=None, wait=True, wait_limit=25)
        self.assertEqual(response['environment']['workspace'], str(workspace.resolve()))
        self.assertEqual(response['checks'][0]['status'], 'missing_config')
        self.assertIn('ollama.exe', response['checks'][0]['message'])

    def test_corrupt_asset_does_not_replace_existing_export(self):
        source = self.root / 'model.stl'
        source.write_bytes(b'changed!')
        destination = self.root / 'export.zip'
        destination.write_bytes(b'previous export')
        checks = {'model.stl': (8, hashlib.sha256(b'original').hexdigest())}
        with self.assertRaisesRegex(ValueError, '资产校验失败'):
            save_files(str(destination), [('model.stl', source)], bundle=True, protected=(), checks=checks)
        self.assertEqual(destination.read_bytes(), b'previous export')
        self.assertEqual(list(self.root.glob('.fablespool-*.tmp')), [])

    def test_background_save_can_be_polled_before_it_finishes(self):
        permit = Event()

        def save_asset(path):
            permit.wait(timeout=3)
            return {'name': path}

        with ThreadPoolExecutor(max_workers=1) as executor:
            operations = BackgroundOperations({'save_asset': save_asset}, executor)
            try:
                operation = operations.start('save_asset', {'path': 'asset'})['operation_id']
                self.assertEqual(operations.status(operation), {'state': 'running'})
                with self.assertRaises(ApiError):
                    operations.status('unknown')
            finally:
                permit.set()
            operations.pending[operation].result(timeout=3)
            self.assertEqual(operations.status(operation), {'state': 'completed', 'value': {'name': 'asset'}})
