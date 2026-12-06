import json
import unittest
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fablespool.api_errors import ApiError
from fablespool.artifacts import QUAD_FBX, copy_verified, delivery_checks, file_digest, required_outputs, write_json
from fablespool.cloud_models import MESHY_MODEL, TRELLIS, TRIPO_P2
from fablespool.exports import ExportLocation
from fablespool.jobs import JobStore
from fablespool.recipes import STANDARD, stage_spec
from fablespool.repair import RepairWorkspace
from fablespool.workbench import Workbench
from fablespool.workflow import REPAIR_POLICY, Settings, plan, production_stage, run_job

from test_workflow import GLB, form


class CloudDeliveryTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = JobStore(folder.name)
        self.settings = Settings({'FABLE_BLENDER': 'blender', 'MESHY_API_KEY': 'meshy-fixture',
                                  'FAL_KEY': 'fal-fixture', 'TRIPO_API_KEY': 'tripo-fixture'})
        self.app = Workbench(self.store, self.settings)
        self.addCleanup(self.app.local_models.close)

    def create(self, model=MESHY_MODEL, **delivery):
        body = dict(form('cloud_api'), pipeline='asset', description='保持外形', tolerance_mm=.1,
                    cloud_model=model, **delivery)
        return self.app.request('/api/jobs', body)[0]

    def test_new_delivery_validation_and_legacy_fallback(self):
        legacy = self.create()
        self.assertEqual(stage_spec(legacy['request']), STANDARD)
        digital = self.create(TRELLIS, delivery='digital')
        self.assertEqual(digital['request']['material_mode'], 'original')
        self.assertFalse(digital['request']['bind_rig'])
        with self.assertRaises(ValueError):
            self.create(delivery='digital', material_mode='original')
        with self.assertRaises(ValueError):
            self.create(delivery='print', bind_rig=True)

    def finish(self, job):
        directory = self.store.directory(job['id'])
        self.store.update(job['id'], 'running', 'plan', job['details'])
        (directory / 'raw.glb').write_bytes(GLB)
        (directory / 'plan.json').write_text('{}')
        executed = []

        def worker(command, output, timeout, run):
            step = command[-2]
            executed.append(step)
            record = {'quality_passed': True} if step == 'output' else {}
            (output / 'stage.json').write_text(json.dumps(record))
            if step == 'output':
                for name in required_outputs(job['request']):
                    (output / name).write_bytes(GLB if name.endswith('.glb') else b'delivery fixture')
            else:
                (output / 'checkpoint.blend').write_bytes(b'checkpoint')
                if step == 'texture':
                    (output / 'texture.png').write_bytes(b'packed texture')

        with patch('fablespool.workflow.run_tool', side_effect=worker):
            run_job(self.settings, self.store, self.store.get(job['id']))
        job = self.app.view(self.store.get(job['id']))
        self.assertEqual(job['status'], 'completed', job.get('error'))
        self.assertTrue(job['bundle_available'])
        return job, executed

    def test_print_delivery_skips_binding_and_texturing_and_sends_stl(self):
        job, stages = self.finish(self.create(delivery='print'))
        self.assertEqual(stages, ['assembly', 'repair', 'output'])
        self.assertNotIn('model.blend', job['artifacts'])
        self.assertIn('preview.glb', job['artifacts'])
        self.assertEqual(job['repair_source'], 'model.stl')
        workspace = RepairWorkspace(self.store.root, self.store, ExportLocation(self.store.root))
        project_id = workspace.from_job(job['id'])['id']
        project = json.loads((workspace.directory(project_id) / 'project.json').read_text(encoding='utf-8'))
        self.assertEqual(project['design']['asset'], 'model.stl')
        self.assertTrue(project['design']['finished_mesh'])

    def test_digital_original_and_reference_bindings_are_independent(self):
        original, stages = self.finish(self.create(TRELLIS, delivery='digital'))
        self.assertEqual(stages, ['assembly', 'repair', 'output'])
        self.assertNotIn('texture.png', original['artifacts'])
        self.assertNotIn('model.stl', original['artifacts'])
        self.assertEqual(original['repair_source'], 'asset.glb')
        reference, stages = self.finish(self.create(delivery='digital', material_mode='reference', bind_rig=True))
        self.assertEqual(stages, ['assembly', 'repair', 'rigging', 'texture', 'output'])
        self.assertIn('texture.png', reference['artifacts'])

    def test_print_check_failure_stays_in_generation_and_can_expand_once(self):
        job = self.create(delivery='print')
        directory = self.store.directory(job['id'])
        (directory / 'raw.glb').write_bytes(GLB)
        feedback = {'policy': REPAIR_POLICY, 'can_continue': True, 'has_checkpoint': True}
        self.store.update(job['id'], 'blocked', 'repair', {'repair_feedback': feedback, 'cloud_run': {'phase': 'processing'}})
        job = self.app.view(self.store.get(job['id']), related=True)
        self.assertEqual(job['repair_source'], 'raw.glb')
        self.assertFalse(job['bundle_available'])
        self.assertIn('raw.glb', job['artifacts'])
        workspace = RepairWorkspace(self.store.root, self.store, ExportLocation(self.store.root))
        project_id = workspace.from_job(job['id'])['id']
        project = workspace.record(project_id)
        self.assertEqual(project['design']['status'], 'blocked')
        self.assertEqual((workspace.directory(project_id) / 'original.glb').read_bytes(), GLB)
        self.assertEqual(self.store.get(job['id'])['status'], 'blocked')
        self.assertEqual([action['id'] for action in job['actions']], ['retry'])
        resumed = self.store.retry(job['id'])
        self.assertTrue(resumed['details']['repair_expanded'])
        self.assertNotIn('repair_feedback', resumed['details'])
        self.assertEqual(self.store.claim('local')['id'], job['id'])
        self.store.update(job['id'], 'blocked', 'repair', {**resumed['details'],
                          'repair_feedback': {**feedback, 'can_continue': False}})
        self.assertEqual(self.app.view(self.store.get(job['id']), related=True)['actions'], [])
        with self.assertRaises(ApiError) as rejected:
            self.store.retry(job['id'])
        self.assertEqual(rejected.exception.code, 'repair_review_required')

    def test_retry_tries_local_repair_before_cached_voxel_failure(self):
        job = self.create(delivery='print')
        directory = self.store.directory(job['id'])
        pipeline = directory / '.pipeline'
        pipeline.mkdir()
        source = pipeline / 'assembly.blend'
        source.write_bytes(b'assembled mesh')
        old_action = {'number': 3, 'action': 'voxel_medium'}
        job['details']['recovery'] = [old_action]
        cached = {'attempt': {**old_action, 'input_sha256': file_digest(source)},
                  'failure': {'message': 'Old voxel failed', 'code': 'asset_fidelity_failed'}}
        attempts = pipeline / 'repair-attempts.json'
        write_json(attempts, [cached])
        write_json(pipeline / 'recovery.json', old_action)

        def worker(command, output, timeout, run):
            self.assertFalse((pipeline / 'recovery.json').exists())
            (output / 'checkpoint.blend').write_bytes(b'locally repaired mesh')
            write_json(output / 'stage.json', {'passed': True})

        with patch('fablespool.workflow.run_tool', side_effect=worker) as run:
            self.assertTrue(production_stage(self.settings, job, directory, 'repair')['passed'])
        run.assert_called_once()
        history = json.loads(attempts.read_text(encoding='utf-8'))
        self.assertEqual(history[0], cached)
        self.assertEqual(history[1]['attempt']['repair_policy'], REPAIR_POLICY)
        self.assertEqual(history[1]['attempt']['action'], 'cleanup')

    def test_digital_p2_source_is_verified_during_export(self):
        job = self.create(TRIPO_P2, delivery='digital')
        directory = self.store.directory(job['id'])
        source = directory / QUAD_FBX
        source.write_bytes(b'native FBX fixture')
        job, _ = self.finish(job)
        check = delivery_checks(directory, job)[QUAD_FBX]
        source.write_bytes(b'altered FBX bytes!')
        with source.open('rb') as file, self.assertRaisesRegex(ValueError, '资产校验失败'):
            copy_verified(file, BytesIO(), check, QUAD_FBX)

    def test_plan_only_requires_binding_metadata_when_needed(self):
        for request in (self.create(delivery='print'), self.create(delivery='digital', bind_rig=True)):
            directory = self.store.directory(request['id'])
            bind = request['request'].get('bind_rig', False)
            response = {'summary': 'Keep proportions', 'checks': []}
            if bind:
                response['rig_profile'] = 'rigid'
            with patch('fablespool.workflow.agent_reply', return_value=json.dumps(response)) as agent:
                plan(self.settings, request, directory)
            self.assertEqual('rig_profile' in agent.call_args.args[3]['required'], bind)
