import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fablespool.desktop_production import DesktopProduction
from fablespool.diagnostics import diagnose, tool_candidates, tool_check
from fablespool.model_catalog import HUNYUAN_SURFACE_NODE
from fablespool.workflow import HUNYUAN_CHECKPOINT, Settings, WorkflowError, fetch


class EnvironmentTest(unittest.TestCase):
    def test_local_diagnostics_distinguish_service_missing_config_and_executable(self):
        options = {'FABLE_BLENDER': 'no-such-fable-blender.exe'}
        settings = Settings(options)

        def reply(url, **_):
            if url.endswith('/api/tags'):
                return {'models': []}
            raise WorkflowError('接口连接失败或超时。', 'endpoint_unreachable')

        with patch('fablespool.diagnostics.json_api', side_effect=reply):
            results = diagnose(settings, 'local', 'figurine')['checks']
        self.assertEqual({item['id']: item['status'] for item in results}, {
            'ollama': 'ready', 'ollama_model': 'missing_dependency', 'comfy': 'unreachable',
            'workflow': 'ready', 'blender': 'not_executable',
        })

    def test_local_diagnostics_accept_configured_services_and_valid_workflow(self):
        with tempfile.TemporaryDirectory() as temp:
            workflow = Path(temp) / 'workflow.json'
            workflow.write_text(json.dumps({'1': {'class_type': 'LoadImage', 'inputs': {'image': 'FABLE_FRONT'}}}))
            settings = Settings({'FABLE_COMFY_WORKFLOW': str(workflow), 'FABLE_BLENDER': sys.executable})

            def reply(url, **_):
                if url.endswith('/api/tags'):
                    return {'models': [{'name': 'qwen2.5:3b'}]}
                if url.endswith('/object_info/' + HUNYUAN_SURFACE_NODE):
                    return {HUNYUAN_SURFACE_NODE: {}}
                if url.endswith('/object_info/ImageOnlyCheckpointLoader'):
                    return {'ImageOnlyCheckpointLoader': {'input': {'required': {'ckpt_name': [[HUNYUAN_CHECKPOINT]]}}}}
                return {'system': {}}

            with patch('fablespool.diagnostics.json_api', side_effect=reply), \
                    patch('fablespool.diagnostics.subprocess.run', return_value=SimpleNamespace(stdout=b'Blender 4.5.16\n')):
                results = diagnose(settings, 'local', 'figurine')['checks']
            self.assertEqual([item['status'] for item in results], ['ready'] * 6)

    def test_builtin_workflow_reports_missing_checkpoint_separately(self):
        settings = Settings({'FABLE_BLENDER': sys.executable})
        for checkpoints in ([], [HUNYUAN_CHECKPOINT]):
            with self.subTest(checkpoints=checkpoints):
                responses = [
                    {'models': [{'name': 'qwen2.5:3b'}]},
                    {'system': {}},
                    {HUNYUAN_SURFACE_NODE: {}},
                    {'ImageOnlyCheckpointLoader': {'input': {'required': {'ckpt_name': [checkpoints]}}}},
                ]
                with patch('fablespool.diagnostics.json_api', side_effect=responses):
                    checks = {item['id']: item['status'] for item in diagnose(settings, 'local', 'figurine')['checks']}
                self.assertEqual(checks['workflow'], 'ready')
                self.assertEqual(checks['comfy_model'], 'ready' if checkpoints else 'missing_dependency')

    def test_builtin_workflow_distinguishes_missing_node_from_missing_weight(self):
        responses = [{'models': []}, {'system': {}}, {},
                     {'ImageOnlyCheckpointLoader': {'input': {'required': {'ckpt_name': [[HUNYUAN_CHECKPOINT]]}}}}]
        with patch('fablespool.diagnostics.json_api', side_effect=responses):
            checks = {item['id']: item for item in diagnose(Settings(), 'local', 'figurine')['checks']}
        self.assertEqual(checks['workflow']['error_code'], 'geometry_runtime_missing')
        self.assertEqual(checks['comfy_model']['status'], 'ready')

    def test_cloud_diagnostics_report_configuration_without_network_or_credentials(self):
        settings = Settings({'DASHSCOPE_API_KEY': 'test-only-key', 'TENCENTCLOUD_SECRET_ID': 'test-only-id',
                             'TENCENTCLOUD_SECRET_KEY': 'test-only-secret', 'FABLE_TENCENT_REGION': 'region'})
        with patch('fablespool.diagnostics.json_api') as network, \
                patch('fablespool.diagnostics.importlib.util.find_spec', side_effect=ModuleNotFoundError):
            result = diagnose(settings, 'cloud_api', 'figurine')
            network.assert_not_called()
        statuses = {item['id']: item['status'] for item in result['checks']}
        self.assertEqual(statuses['dashscope'], 'configured')
        self.assertEqual(statuses['tencent'], 'missing_dependency')
        self.assertNotIn('test-only-', json.dumps(result))

    def test_blender_version_rejects_an_outdated_installation(self):
        with patch('fablespool.diagnostics.subprocess.run', return_value=SimpleNamespace(stdout=b'Blender 4.2.0\n')):
            self.assertEqual(tool_check('Blender', sys.executable, 'FABLE_BLENDER')['status'], 'invalid_config')

    def test_blender_detection_includes_the_steam_installation_and_library_locations(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            registered = root / 'Other Steam Library/steamapps/common/Blender/blender.exe'
            primary = root / 'My Steam/steamapps/common/Blender/blender.exe'
            for executable in (registered, primary):
                executable.parent.mkdir(parents=True)
                executable.touch()

            def registry(path, *_):
                if path.endswith('Steam App 365670'):
                    return [str(registered.parent)]
                if path.endswith(r'Valve\Steam'):
                    return [str(root / 'My Steam')]
                return []

            with patch('fablespool.diagnostics.windows_registry_paths', side_effect=registry):
                self.assertTrue({registered, primary}.issubset(tool_candidates('blender', root / 'tools')))
                self.assertEqual(tool_candidates('blender', root / 'tools', installed=False), [])

    def test_blender_folder_selection_saves_only_a_validated_executable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            folder = root / 'Steam Library/Blender'
            folder.mkdir(parents=True)
            exe = folder / 'blender.exe'
            app = DesktopProduction(root / 'workspace')
            with self.assertRaisesRegex(ValueError, '没有 blender.exe'):
                app.select_blender(str(folder))
            exe.touch()
            with patch('fablespool.diagnostics.subprocess.run', return_value=SimpleNamespace(stdout=b'Blender 4.2.0\n')):
                with self.assertRaisesRegex(ValueError, '4.3'):
                    app.select_blender(str(folder))
            self.assertNotIn('blender', app.tool_paths())
            with patch('fablespool.diagnostics.subprocess.run', return_value=SimpleNamespace(stdout=b'Blender 5.3.0\n')) as launch:
                self.assertEqual(app.select_blender(str(folder)), {'path': str(exe)})
            self.assertEqual(launch.call_args.args[0], [str(exe), '--version'])
            self.assertEqual(DesktopProduction(root / 'workspace').cloud.base.blender, str(exe))

    def test_truncated_http_download_is_reported_as_interrupted(self):
        response = io.BytesIO(b'incomplete')
        response.headers = {'Content-Length': '100'}
        opener = SimpleNamespace(open=Mock(return_value=response))
        with patch('fablespool.workflow.build_opener', return_value=opener), self.assertRaises(WorkflowError) as error:
            fetch('https://example.com/model.glb')
        self.assertEqual(error.exception.code, 'transfer_interrupted')
