import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fablespool.api_errors import ApiError
from fablespool.artifacts import available_artifacts, file_digest, required_outputs
from fablespool.exports import save_files
from fablespool.jobs import MESHY_MODEL, TRIPO_MODEL, JobStore, parse_request
from fablespool.progress import live_state, preview_model_path
from fablespool.workbench import Workbench, can_bundle, job_asset
from fablespool.workflow import ASSET_STAGES, HUNYUAN_CHECKPOINT, TRIPO_VERSION, Settings, WorkflowError, plan_recovery, run_job

from test_workflow import GLB, PNG, form


def asset_form():
    data = form()
    data.pop('print')
    data.pop('base_mm')
    data.update(pipeline='asset', description='胸像轮廓，闭合，保留正面细节', tolerance_mm=0.10)
    return data


class AssetPipelineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = JobStore(self.temp.name)
        self.settings = Settings({'FABLE_BLENDER': 'placeholder-blender', 'DASHSCOPE_API_KEY': 'test-only'})
        request, images = parse_request(dict(asset_form(), mode='cloud_api'))
        self.job = self.store.create(request, self.settings.models('cloud_api', 'figurine'), images)
        self.run = self.store.directory(self.job['id'])
        self.stages = []

    def run_worker(self, command, output, timeout, directory):
        stage = command[-2]
        self.stages.append(stage)
        if stage == 'output':
            for name in required_outputs(self.job['request']):
                (output / name).write_bytes(GLB if name == 'asset.glb' else b'fixture')
        else:
            (output / 'checkpoint.blend').write_bytes(b'checkpoint')
            if stage == 'texture':
                (output / 'texture.png').write_bytes(b'texture')
        (output / 'stage.json').write_text(json.dumps({'verified_step': stage}), encoding='utf-8')

    def test_asset_snapshot_requires_quality_and_has_no_print_options(self):
        task = self.job['request']
        self.assertEqual(task['pipeline'], 'asset')
        self.assertNotIn('print', task)
        self.assertNotIn('base_mm', task)
        self.assertEqual(task['tolerance_mm'], 0.1)
        sized, _ = parse_request(dict(asset_form(), length_mm=72.5, width_mm=None))
        self.assertEqual(sized['length_mm'], 72.5)
        self.assertNotIn('width_mm', sized)
        with self.assertRaisesRegex(ValueError, '质量要求'):
            parse_request(dict(asset_form(), description=''))

    def test_builtin_workflow_binds_only_submitted_views(self):
        for views in (('front',), ('front', 'left', 'right')):
            with self.subTest(views=views):
                graph = self.settings.workflow(views)
                self.assertEqual(list(graph['views']['inputs']), list(views))
                self.assertEqual(graph['checkpoint']['inputs']['ckpt_name'], HUNYUAN_CHECKPOINT)
                images = [node['inputs']['image'] for node in graph.values() if node['class_type'] == 'LoadImage']
                self.assertEqual(images, ['FABLE_' + view.upper() for view in views])
                self.assertEqual(graph['save']['class_type'], 'SaveGLB')

    def test_file_cloud_comparison_clones_input_after_explicit_cloud_consent(self):
        self.settings.meshy_key = 'test-only-meshy-key'
        self.settings.tripo_key = 'test-only-tripo-key'
        workbench = Workbench(self.store, self.settings)
        route = '/api/jobs/{}/clone'.format(self.job['id'])

        for model, field, version in ((MESHY_MODEL, 'meshy_model', MESHY_MODEL),
                                      (TRIPO_MODEL, 'tripo_model', TRIPO_VERSION)):
            with self.subTest(model=model):
                with self.assertRaises(ValueError):
                    workbench.request(route, {'cloud_model': model, 'cloud_confirmed': False})
                job, status = workbench.request(route, {'cloud_model': model, 'cloud_confirmed': True})
                self.assertEqual(status, 201)
                self.assertEqual(job['details']['source_job'], self.job['id'])
                self.assertEqual(job['models'][field], version)
                self.assertEqual(job['request']['tolerance_mm'], self.job['request']['tolerance_mm'])
                front = self.job['request']['source_views']['front']
                self.assertEqual((self.store.directory(job['id']) / front).read_bytes(), (self.run / front).read_bytes())

    def test_cloud_provider_must_match_the_confirmed_service(self):
        body = dict(asset_form(), mode='cloud_api', confirmed_provider='tencent')
        self.settings.tokenhub_key = 'test-only-tokenhub-key'
        workbench = Workbench(self.store, self.settings)
        mutations = [('/api/jobs', body), ('/api/jobs/{}/clone'.format(self.job['id']),
                     {'cloud_confirmed': True, 'confirmed_provider': 'tencent'})]
        for path, payload in mutations:
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, '云端模型设置已更新') as failure:
                    workbench.request(path, payload)
                self.assertIsInstance(failure.exception, ApiError)
                self.assertEqual(failure.exception.code, 'settings_mismatch')
        self.assertEqual(len(self.store.list()), 1)

    def test_single_view_tokenhub_clone_copies_only_the_disclosed_front_view(self):
        request, images = parse_request(dict(asset_form(), images={'front': PNG, 'left': PNG, 'back': PNG}))
        original = self.store.create(request, self.settings.models('local', 'figurine'), images)
        self.settings.tokenhub_key = 'test-only-tokenhub-key'
        job, status = Workbench(self.store, self.settings).request(
            '/api/jobs/{}/clone'.format(original['id']),
            {'cloud_confirmed': True, 'confirmed_provider': 'tokenhub'},
        )
        self.assertEqual(status, 201)
        self.assertEqual(set(job['request']['source_views']), {'front'})
        self.assertEqual(set(self.store.get(original['id'])['request']['source_views']), {'front', 'left', 'back'})

    def test_asset_package_uses_all_published_files_and_excludes_stage_models(self):
        job_id = self.job['id']
        workbench = Workbench(self.store, self.settings)
        self.assertFalse(can_bundle(self.job, available_artifacts(self.run, self.job)))
        with patch('fablespool.workflow.run_tool', side_effect=self.run_worker):
            (self.run / 'plan.json').write_text('{}', encoding='utf-8')
            (self.run / 'raw.glb').write_bytes(GLB)
            run_job(self.settings, self.store, self.store.claim())
        path = preview_model_path(self.run, 'geometry')
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(GLB)
        resolved = job_asset(self.run, self.store.get(job_id), 'preview-model/geometry')
        self.assertEqual(resolved.read_bytes(), GLB)
        job, status = workbench.request('/api/jobs/' + job_id)
        self.assertEqual(status, 200)
        self.assertTrue(job['bundle_available'])
        bundle_path = Path(self.temp.name) / 'bundle.zip'
        save_files(bundle_path, [(name, self.run / name) for name in job['artifacts']], bundle=True, protected=())
        with ZipFile(bundle_path) as archive:
            self.assertEqual(archive.namelist(), job['artifacts'])
            self.assertIsNone(archive.testzip())
            for name in job['artifacts']:
                self.assertEqual(archive.read(name), (self.run / name).read_bytes())

    def test_seven_stages_resume_from_repair_and_print_state_is_independent(self):
        response = {'choices': [{'message': {'content': '{"summary":"保留轮廓","checks":[],"rig_profile":"bust"}'}}]}

        def produce_geometry(settings, job, directory, details, persist):
            (directory / 'raw.glb').write_bytes(GLB)
            persist()

        def interrupted(command, output, timeout, directory):
            if command[-2] == 'repair':
                raise WorkflowError('修复任务中断。')
            self.run_worker(command, output, timeout, directory)

        with patch('fablespool.workflow.json_api', return_value=response) as planner, \
                patch('fablespool.workflow.cloud_geometry', side_effect=produce_geometry) as generator, \
                patch('fablespool.workflow.shutil.which', return_value=None), \
                patch('fablespool.workflow.run_tool', side_effect=interrupted):
            run_job(self.settings, self.store, self.store.claim())
            planner.assert_called_once()
            generator.assert_called_once()
        saved = self.store.get(self.job['id'])
        self.assertEqual((saved['status'], saved['stage']), ('blocked', 'repair'))
        self.assertEqual(list(saved['details']['stage_results']), ['plan', 'geometry', 'assembly', 'rigging'])
        self.assertNotIn('asset.glb', available_artifacts(self.run, saved))

        restarted = JobStore(self.store.root)
        restarted.recover()
        restarted.retry(self.job['id'])
        with patch('fablespool.workflow.cloud_geometry') as generator, \
                patch('fablespool.workflow.plan') as planner, \
                patch('fablespool.workflow.run_tool', side_effect=self.run_worker):
            run_job(self.settings, restarted, restarted.claim())
            generator.assert_not_called()
            planner.assert_not_called()
        saved = restarted.get(self.job['id'])
        self.assertEqual(saved['status'], 'completed', saved['error'])
        self.assertEqual(self.stages, list(ASSET_STAGES))
        self.assertEqual(list(saved['details']['stage_results']), ['plan', 'geometry', *ASSET_STAGES])
        self.assertIn('asset.glb', available_artifacts(self.run, saved))

        restarted.configure_print(self.job['id'], {'nozzle_mm': .4, 'layer_height_mm': .16, 'material': 'PLA'})
        restarted.mark(self.job['id'], 'sliced', 'mock slice')
        saved = restarted.get(self.job['id'])
        self.assertEqual(saved['status'], 'completed')
        self.assertEqual(saved['stage'], 'output')
        self.assertEqual(saved['details']['printing']['status'], 'sliced')
        self.assertNotIn('print', saved['request'])

    def test_rebuild_is_limited_to_one_attempt_for_classified_nonmanifold_parts(self):
        (self.run / 'raw.glb').write_bytes(GLB)
        (self.run / 'plan.json').write_text('{}', encoding='utf-8')
        actions = []

        def fail_repair(command, output, timeout, directory):
            if command[-2] != 'repair':
                return self.run_worker(command, output, timeout, directory)
            plan = directory / '.pipeline' / 'recovery.json'
            if plan.exists():
                rule = json.loads(plan.read_text(encoding='utf-8'))
                actions.append((rule['action'], rule['metrics']['nonmanifold_parts']))
                failure = {'message': 'Connectivity changed', 'code': 'asset_fidelity_failed',
                           'metrics': {'repair_issue': 'connectivity', 'connectivity_changed': ['Needs repair']}}
            else:
                actions.append(('cleanup', []))
                failure = {'message': 'Nonmanifold edges', 'code': 'asset_topology', 'metrics': {
                    'repair_issue': 'nonmanifold', 'nonmanifold_edges': 12, 'closed_required': True,
                    'nonmanifold_parts': ['Needs repair'],
                    'input_sha256': file_digest(directory / '.pipeline' / 'rigging.blend')}}
            (output / 'error.json').write_text(json.dumps(failure), encoding='utf-8')
            raise WorkflowError('Subprocess failed', 'export_failed')

        with patch('fablespool.workflow.agent_reply') as planner, patch('fablespool.workflow.run_tool', side_effect=fail_repair):
            run_job(self.settings, self.store, self.store.claim())

        job = self.store.get(self.job['id'])
        planner.assert_not_called()
        self.assertEqual(actions, [('cleanup', []), ('voxel_fine', ['Needs repair'])])
        self.assertEqual((job['status'], job['stage']), ('blocked', 'repair'))
        self.assertFalse(job['details'].get('auto_recovery_exhausted'))
        self.assertEqual(job['details']['recovery'][0]['source'], 'rule')
        self.assertNotIn('running_since', job['details']['timing'])
        live = live_state(self.run, job)
        self.assertEqual(live['recovery_count'], 1)
        self.assertEqual(live['completed'], ['plan', 'geometry', 'assembly', 'rigging'])
        self.assertLess(live['percentage'], 100)
        self.assertTrue(any('保留原始网格' in item['message'] for item in live['events']))
        self.assertNotIn('asset.glb', available_artifacts(self.run, job))

    def test_dimensional_and_local_defects_do_not_schedule_voxel_rebuild(self):
        for kind, issue in (('figurine', 'dimensions'), ('figurine', 'self_intersections'),
                            ('figurine', 'open_boundaries'), ('figurine', 'inspection_incomplete'),
                            ('dimension', 'nonmanifold')):
            with self.subTest(kind=kind, issue=issue):
                job = {'request': {**self.job['request'], 'kind': kind}, 'details': {}}
                error = WorkflowError('Fixture defect', 'asset_topology', {
                    'repair_issue': issue, 'closed_required': True, 'nonmanifold_parts': ['Part'],
                    'input_sha256': 'fixture'})
                self.assertFalse(plan_recovery(job, self.run, 'repair', error, lambda: self.fail('Rebuild scheduled')))
