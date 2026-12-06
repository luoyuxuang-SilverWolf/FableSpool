import json
import tempfile
import unittest
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import patch

from fablespool.artifacts import publish_outputs, required_outputs, write_json
from fablespool.cloud_settings import CloudSettings
from fablespool.jobs import JobStore, parse_request, timestamp
from fablespool.migration import ASSET_WARNING, INPUT_WARNING, Migration
from fablespool.progress import live_state
from fablespool.workflow import Settings
from fablespool.workbench import Workbench

from test_asset_pipeline import asset_form
from test_workflow import GLB


class MigrationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = JobStore(root / 'old')
        self.destination = JobStore(root / 'desktop' / 'production')
        self.settings = Settings({'TOKENHUB_API_KEY': 'test-only'})
        self.cloud = CloudSettings(self.destination.root, self.settings)
        self.migration = Migration(self.destination, self.cloud, Lock())

    def create(self, mode='local'):
        request, images = parse_request(dict(asset_form(), mode=mode))
        models = self.settings.models(mode, request['kind'])
        return self.source.create(request, models, images)

    def complete(self, job):
        run = self.source.directory(job['id'])
        scratch = run / '.fixture-outputs'
        scratch.mkdir()
        for name in required_outputs(job['request']):
            (scratch / name).write_bytes(GLB if name in ('asset.glb', 'preview.glb') else b'fixture')
        publish_outputs(run, scratch, job)
        scratch.rmdir()
        self.source.update(job['id'], 'completed', 'output', {})

    def wait_for_migration(self):
        self.migration.thread.join(timeout=10)
        self.assertFalse(self.migration.thread.is_alive())
        return self.migration.status()['batch']

    def begin(self, **kwargs):
        scan = self.migration.inspect(self.source.root)
        self.migration.begin(scan['token'], **kwargs)
        return self.wait_for_migration()

    def test_status_exposes_actions_for_interrupted_and_completed_batches(self):
        self.create()
        batch = self.begin()
        self.assertEqual(batch['verified'], 1)
        self.assertTrue(batch['rollback_available'])
        self.assertFalse(batch['can_resume'])
        self.migration.rollback()
        self.assertFalse(self.migration.status()['batch']['rollback_available'])
        self.migration.write_batch({'phase': 'copy', 'verified': 0, 'total': 1})
        interrupted = self.migration.status()['batch']
        self.assertTrue(interrupted['can_resume'])
        self.assertTrue(interrupted['can_discard'])
        self.assertFalse(interrupted['rollback_available'])

    def test_running_api_import_is_held_and_resume_preserves_remote_id(self):
        original = self.create('cloud_api')
        identifier = original['id']
        attempt = {'job_id': 'remote-original', 'started_at': timestamp()}
        self.source.update(identifier, 'running', 'geometry', {'tokenhub_attempt': attempt})
        report = self.begin()['report']
        self.assertEqual((report['held'], report['warnings']), (1, {}))
        self.destination.recover()
        migrated = self.destination.get(identifier)
        self.assertEqual(migrated['status'], 'running')
        self.assertEqual(live_state(self.destination.directory(identifier), migrated)['status'], 'import_held')
        self.assertIsNone(self.destination.claim())
        with self.assertRaisesRegex(ValueError, '确认'):
            self.destination.retry(identifier, activate_import=True)
        self.destination.retry(identifier, activate_import=True, cloud_confirmed=True)
        claimed = self.destination.claim()
        self.assertEqual(claimed['details']['tokenhub_attempt'], attempt)
        with self.assertRaisesRegex(ValueError, '已继续生产'):
            self.migration.rollback()

    def test_retired_task_is_excluded_from_access_and_migration(self):
        active = self.create()
        legacy = self.create()
        identifier = legacy['id']
        request = dict(legacy['request'], mode='hybrid')
        with self.source.connection() as db:
            db.execute('UPDATE jobs SET request=? WHERE id=?', (json.dumps(request), identifier))
        path = self.source.directory(identifier) / 'task.json'
        snapshot = json.loads(path.read_text(encoding='utf-8'))
        write_json(path, dict(snapshot, request=request))

        self.assertEqual([job['id'] for job in self.source.list()], [active['id']])
        api = Workbench(self.source, self.settings)
        route = '/api/jobs/' + identifier
        with self.assertRaises(KeyError):
            api.request(route + '/live')
        for action in ('retry', 'clone'):
            with self.assertRaises(KeyError):
                api.request(route + '/' + action, {'cloud_confirmed': True, 'confirm_paid': True})
        self.assertEqual(self.source.claim()['id'], active['id'])
        self.assertIsNone(self.source.claim())
        self.source.update(active['id'], 'blocked', 'geometry', {})

        report = self.begin()['report']
        self.assertEqual((report['source_count'], report['imported']), (1, [active['id']]))
        self.assertFalse(self.destination.directory(identifier).exists())
        self.assertEqual(self.destination.get(active['id'])['migration']['held'], True)

    def test_publish_interruption_resumes_and_rollback_keeps_new_jobs(self):
        identifiers = sorted(self.create()['id'] for _ in range(2))
        rename = Path.rename

        def fail_second(path, target):
            if path.name == identifiers[1] and path.parent.name == 'files':
                raise OSError('injected interruption')
            return rename(path, target)

        with patch.object(Path, 'rename', fail_second):
            paused = self.begin()
        self.assertEqual(paused['phase'], 'publish')
        self.assertIn('error', paused)
        self.assertEqual(self.destination.list(), [])
        self.assertTrue(self.destination.directory(identifiers[0]).is_dir())
        self.migration = Migration(self.destination, self.cloud, Lock())
        self.migration.resume()
        self.assertEqual(self.wait_for_migration()['phase'], 'complete')
        request, images = parse_request(asset_form())
        native = self.destination.create(request, self.settings.models('local', 'figurine'), images)
        self.assertEqual(self.migration.rollback()['batch']['phase'], 'rolled_back')
        self.assertEqual([job['id'] for job in self.destination.list()], [native['id']])
        self.assertEqual(len(self.source.list()), len(identifiers))

    def test_lack_of_space_pauses_copy_and_source_can_be_reused(self):
        identifier = self.create()['id']
        with patch('fablespool.migration.shutil.disk_usage', return_value=SimpleNamespace(free=0)):
            paused = self.begin()
        self.assertEqual(paused['phase'], 'copy')
        self.assertIn('磁盘空间不足', paused['error'])
        self.assertFalse(self.destination.list())
        self.migration.resume()
        self.assertEqual(self.wait_for_migration()['report']['imported'], [identifier])

    def test_missing_input_and_bad_manifest_are_reported(self):
        job = self.create()
        self.complete(job)
        run = self.source.directory(job['id'])
        (run / job['request']['source_views']['front']).unlink()
        (run / 'preview.glb').write_bytes(b'x' * len(GLB))
        report = self.begin()['report']
        self.assertEqual(report['warnings'][job['id']], [INPUT_WARNING, ASSET_WARNING])
        self.assertTrue((self.destination.directory(job['id']) / 'migration-invalid-artifacts.json').is_file())
        self.assertEqual(self.source.get(job['id'])['status'], 'completed')

    def test_repeat_is_deduplicated_and_conflict_needs_explicit_choice(self):
        job = self.create()
        self.complete(job)
        self.assertEqual(self.begin()['phase'], 'complete')
        scan = self.migration.inspect(self.source.root)
        self.assertEqual((scan['duplicates'], scan['new']), (1, 0))
        # Create a distinct revision of the same task on the old workbench.
        self.source.update(job['id'], 'completed', 'output', {'changed': True})
        scan = self.migration.inspect(self.source.root)
        self.assertEqual(scan['conflicts'], [job['id']])
        with self.assertRaisesRegex(ValueError, '冲突'):
            self.migration.begin(scan['token'])
        self.migration.begin(scan['token'], skip_conflicts=True)
        self.assertEqual(self.wait_for_migration()['report']['skipped_conflicts'], [job['id']])
        self.assertEqual(self.destination.get(job['id'])['details'], {})
