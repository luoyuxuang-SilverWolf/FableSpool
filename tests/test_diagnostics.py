import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fablespool.diagnostics import diagnose, tool_check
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
                    {'ImageOnlyCheckpointLoader': {'input': {'required': {'ckpt_name': [checkpoints]}}}},
                ]
                with patch('fablespool.diagnostics.json_api', side_effect=responses):
                    checks = {item['id']: item['status'] for item in diagnose(settings, 'local', 'figurine')['checks']}
                self.assertEqual(checks['workflow'], 'ready')
                self.assertEqual(checks['comfy_model'], 'ready' if checkpoints else 'missing_dependency')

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

    def test_truncated_http_download_is_reported_as_interrupted(self):
        response = io.BytesIO(b'incomplete')
        response.headers = {'Content-Length': '100'}
        opener = SimpleNamespace(open=Mock(return_value=response))
        with patch('fablespool.workflow.build_opener', return_value=opener), self.assertRaises(WorkflowError) as error:
            fetch('https://example.com/model.glb')
        self.assertEqual(error.exception.code, 'transfer_interrupted')
