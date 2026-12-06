import json
import unittest
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from fablespool.cloud_models import CLOUD_OPTIONS
from fablespool.api_errors import ApiError
from fablespool.cloud_settings import CloudSettings
from fablespool.desktop import serve
from fablespool.desktop_production import DesktopProduction
from fablespool.jobs import JobStore
from fablespool.progress import recent_events
from fablespool.queue_runner import process_jobs
from fablespool.workbench import CLOUD_PROVIDERS, Workbench
from fablespool.workflow import Settings

from test_asset_pipeline import asset_form
from test_workflow import GLB


class DesktopBackendTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = JobStore(self.root / 'production')
        self.settings = Settings({}, tools=self.root / 'tools')

    def test_stdio_value_error_reply_has_structured_details(self):
        message = '无效的测试请求。'

        def invalid_request():
            raise ValueError(message)

        stdin = StringIO('\n'.join(json.dumps({'op': op, 'request_id': index})
                                   for index, op in enumerate(('invalid', 'valid'), 1)))
        stdout = StringIO()
        with patch('sys.stdin', stdin), patch('sys.stdout', stdout):
            serve({'invalid': invalid_request, 'valid': lambda: 'ok'})
        failure, success = map(json.loads, stdout.getvalue().splitlines())
        self.assertEqual(failure, {'request_id': 1, 'error': message, 'error_info': {
            'error': message, 'message': message, 'code': 'invalid_request', 'retriable': False,
        }})
        self.assertEqual(success, {'request_id': 2, 'result': 'ok'})

    def test_cloud_catalog_reflects_effective_credentials_without_mutating_constants(self):
        cloud = CloudSettings(self.store.root, self.settings)
        workbench = Workbench(self.store, self.settings, cloud)
        providers_before, options_before = deepcopy(CLOUD_PROVIDERS), deepcopy(CLOUD_OPTIONS)

        def check_catalog(expected_providers, expected_model_providers):
            config, status = workbench.request('/api/config')
            self.assertEqual(status, 200)
            self.assertEqual({name: entry['configured'] for name, entry in config['cloud_catalog']['providers'].items()},
                             {name: name in expected_providers for name in CLOUD_PROVIDERS})
            self.assertEqual({entry['id']: entry['configured'] for entry in config['cloud_catalog']['models']},
                             {entry['id']: entry['provider'] in expected_model_providers for entry in CLOUD_OPTIONS})
            return config['cloud_catalog']

        starting = check_catalog(set(), set())
        cloud.save('tokenhub', {'tokenhub_key': 'tokenhub-test-key'})
        cloud.save('tencent', {'tencent_id': 'tencent-test-id'})
        for provider in ('tripo', 'meshy', 'fal'):
            cloud.save(provider, {provider + '_key': provider + '-test-key'})
        files = {'tripo', 'meshy', 'fal'}
        check_catalog(files | {'tokenhub'}, files)
        cloud.save('dashscope', {'ali_key': 'dashscope-test-key'})
        cloud.save('tencent', {'tencent_key': 'tencent-test-key'})
        check_catalog(set(CLOUD_PROVIDERS), files | {'tokenhub'})
        self.assertFalse(self.settings.ali_key)
        self.assertEqual(CLOUD_PROVIDERS, providers_before)
        self.assertEqual(CLOUD_OPTIONS, options_before)
        self.assertFalse(starting['providers']['tokenhub']['configured'])
        self.assertFalse(any(entry['configured'] for entry in starting['models']))
        public, _ = workbench.request('/api/cloud-settings')
        self.assertIs(public['providers']['tokenhub']['tokenhub_key'], True)
        self.assertIs(public['providers']['tencent']['tencent_id'], True)

    def test_dimension_submission_uses_freecad_and_current_planning_consent(self):
        cloud = CloudSettings(self.store.root, self.settings)
        app = Workbench(self.store, self.settings, cloud)
        cloud.save('dashscope', {'ali_key': 'test-key-only'})
        body = dict(asset_form(), kind='dimension', images={}, length_mm=80, width_mm=60, height_mm=100)
        local, code = app.request('/api/jobs', dict(body, mode='local'))
        self.assertEqual(code, 201)
        self.assertEqual(local['models']['geometry'], 'FreeCAD')
        self.assertEqual(local['request']['hole_mm'], 0)
        config, _ = app.request('/api/config')
        submission = dict(body, mode='cloud_api', cloud_confirmed=True, hole_mm=24,
                          confirmed_planner='dashscope', confirmed_settings_revision=config['cloud_settings_revision'])
        remote, _ = app.request('/api/jobs', submission)
        self.assertEqual(remote['models']['geometry'], 'FreeCAD')
        self.assertEqual(remote['request']['hole_mm'], 24)
        cloud.save('dashscope', {'ali_key': 'replacement-key-only'})
        with self.assertRaises(ApiError) as failure:
            app.request('/api/jobs', submission)
        self.assertEqual(failure.exception.code, 'settings_mismatch')
        self.assertEqual(len(self.store.list()), 2)

    def test_published_media_includes_images_and_alternate_mesh_formats(self):
        production = DesktopProduction(self.root)
        job, _ = production.workbench.request('/api/jobs', asset_form())
        directory = production.store.directory(job['id'])
        previews = ['right.png', 'texture.png', 'custom.GLB', 'custom.STL', 'surface.obj', 'assembly.3MF']
        for name in (*previews, 'quality.json'):
            (directory / name).write_bytes(b'published')
        (directory.parent / 'outside.stl').write_bytes(b'outside this run')
        with patch('fablespool.workbench.available_artifacts',
                   return_value=[*previews, 'quality.json', '../outside.stl']):
            view = production.request('/api/jobs/' + job['id'])
        self.assertEqual(view['assets'], {f"/api/jobs/{job['id']}/artifacts/{name}": str((directory / name).resolve())
                                          for name in previews})

    def test_repair_previews_new_imports_before_analysis(self):
        production = DesktopProduction(self.root)
        for suffix in ('.stl', '.obj', '.glb', '.3mf'):
            with self.subTest(suffix=suffix):
                source = self.root / ('sample' + suffix)
                source.write_bytes(GLB if suffix == '.glb' else b'nonempty sample')
                identifier = production.repair.add(source)['id']
                view = production.request('/api/repair/' + identifier)
                original = production.repair.directory(identifier) / ('original' + suffix)
                route = f'/api/repair/{identifier}/{original.name}'
                self.assertIsNone(view['value']['latest'])
                self.assertEqual(view['value']['preview'], {'original': route})
                self.assertEqual(view['assets'], {route: str(original.resolve())})
                original.write_bytes(b'invalid GLB' if suffix == '.glb' else b'')
                view = production.repair.view(identifier)
                self.assertEqual(view['value']['preview'], {})
                self.assertEqual(view['assets'], {})

    def test_repair_keeps_the_analyzed_original_preview(self):
        production = DesktopProduction(self.root)
        source = self.root / 'sample.stl'
        source.write_bytes(b'original sample')
        repair = production.repair
        identifier = repair.add(source)['id']
        folder = repair.directory(identifier)
        item = repair.record(identifier)
        item['latest'] = version = 'a' * 32
        revision = folder / version
        revision.mkdir()
        preview = revision / 'original.glb'
        preview.write_bytes(GLB)
        (revision / 'report.json').write_text('{}', encoding='utf-8')
        repair.write_record(folder, item)

        view = repair.view(identifier)
        route = f'/api/repair/{identifier}/{version}/original.glb'
        self.assertEqual(view['value']['preview'], {'original': route})
        self.assertEqual(view['assets'], {route: str(preview.resolve())})

    def test_queue_survives_prepare_and_run_crashes_preserving_persisted_state(self):
        workbench = Workbench(self.store, self.settings)
        prepare_failure, run_failure, already_blocked, next_job = [
            workbench.request('/api/jobs', dict(asset_form(), title=title))[0]['id']
            for title in ('Prepare failure', 'Run failure', 'Already blocked', 'Next job')
        ]
        self.store.update(prepare_failure, 'queued', '', {})
        stop = Event()
        claim = self.store.claim

        def claim_until_idle(lane):
            job = claim(lane)
            if job is None:
                stop.set()
            return job

        def prepare(job, lane):
            if job['id'] == prepare_failure:
                raise RuntimeError('prepare crashed')

        def run(settings, store, job, *, lane):
            if job['id'] == run_failure:
                store.update(run_failure, 'queued', 'geometry', {**job['details'], 'checkpoint': 'saved'})
                raise RuntimeError('runner crashed')
            if job['id'] == already_blocked:
                store.update(already_blocked, 'blocked', 'plan', job['details'], 'Existing error')
                raise RuntimeError('runner crashed after reporting error')
            store.update(job['id'], 'completed', 'output', job['details'])

        with patch.object(self.store, 'claim', side_effect=claim_until_idle), \
                patch('fablespool.queue_runner.run_job', side_effect=run):
            process_jobs(self.store, self.settings, stop, lane='local', prepare=prepare)

        for identifier, stage, error in ((prepare_failure, 'prepare', 'prepare crashed'),
                                         (run_failure, 'geometry', 'runner crashed')):
            with self.subTest(identifier=identifier):
                job = self.store.get(identifier)
                message = f'后台执行异常：{error}'
                self.assertEqual((job['status'], job['stage'], job['details']['error']), ('failed', stage, message))
                entry, = recent_events(self.store.directory(identifier))
                self.assertEqual((entry['stage'], entry['message'], entry['level']), (stage, message, 'error'))
        self.assertEqual(self.store.get(run_failure)['details']['checkpoint'], 'saved')
        blocked = self.store.get(already_blocked)
        self.assertEqual((blocked['status'], blocked['error']), ('blocked', 'Existing error'))
        self.assertEqual(self.store.get(next_job)['status'], 'completed')
