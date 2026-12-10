import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, call, patch
from zipfile import ZipFile

from fablespool.api_errors import ApiError
from fablespool.desktop_production import DesktopProduction


def report(*checks):
    return {'checks': list(checks), 'mode': 'local', 'kind': 'figurine'}


class StartupCheckTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = DesktopProduction(self.root)

    def state(self):
        return self.app.request('/api/startup')['value']

    def wait_for(self, condition):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            state = self.state()
            if condition(state):
                return state
            sleep(.03)
        self.fail(f'Startup never entered expected state: {state}')

    def test_ready_environment_skips_automatic_repairs(self):
        ok = {'id': 'ollama', 'status': 'ready', 'label': 'Ollama'}
        with patch.object(self.app, 'startup_environment', return_value=report(ok)) as inspect, \
                patch.object(self.app, 'repair_environment') as repair:
            self.app.request('/api/startup', {})
            first = self.wait_for(lambda state: state['phase'] == 'ready')
            second = self.app.request('/api/startup', {})['value']
            self.assertEqual(first['case_id'], second['case_id'])
            inspect.assert_called_once()
            repair.assert_not_called()

    def test_automatic_configuration_keeps_byte_progress_and_rechecks(self):
        model = {'id': 'ollama_model', 'status': 'missing_dependency', 'label': '本地规划模型',
                 'message': '模型缺失。', 'repair_action': 'ollama_model'}
        active = dict(model, status='starting', model_download='ollama_model', downloaded=37, total=100)
        done = dict(model, status='ready')
        finish = Event()
        values = iter((report(model), report(active)))

        def inspect(*_):
            if finish.is_set():
                return report(done)
            return next(values, report(active))

        with patch.object(self.app, 'startup_environment', side_effect=inspect), \
                patch.object(self.app, 'repair_environment', return_value=report(active)) as repair:
            self.app.request('/api/startup', {})
            pending = self.wait_for(lambda state: state.get('downloaded') == 37)
            self.assertEqual(pending['phase'], 'configuring')
            self.assertEqual(pending['total'], 100)
            self.app.request('/api/startup', {})
            finish.set()
            self.wait_for(lambda state: state['phase'] == 'ready')
            repair.assert_called_once_with(('local', 'figurine', None, None), ['ollama_model'], {}, 'nvidia_cu126')

    def test_failure_keeps_manual_destination_and_a_scoped_export(self):
        model = {'id': 'ollama_model', 'status': 'missing_dependency', 'label': '本地规划模型',
                 'message': '规划模型尚未安装。', 'error_code': 'planner_model_missing'}
        with patch.object(self.app, 'startup_environment', return_value=report(model)):
            self.app.request('/api/startup', {})
            failed = self.wait_for(lambda state: state['phase'] == 'failed')
        self.assertEqual(failed['settings_section'], 'local')
        self.assertEqual(failed['error_code'], 'planner_model_missing')
        output = self.root / 'startup.zip'
        self.app.activity.export(output, failed['case_id'])
        with ZipFile(output) as archive:
            timeline = [json.loads(line) for line in archive.read('故障时间线.jsonl').splitlines()]
            self.assertTrue(any(event.get('check') == 'ollama_model' and event.get('error_code') == 'planner_model_missing'
                                for event in timeline))

        with patch.object(self.app, 'startup_environment', return_value=report(dict(model, status='ready'))):
            self.app.request('/api/startup', {'retry': True})
            ready = self.wait_for(lambda state: state['phase'] == 'ready')
        self.assertNotEqual(ready['case_id'], failed['case_id'])

    def test_blender_alone_satisfies_tool_gate_and_cloud_is_still_checked(self):
        blender = {'id': 'blender', 'label': 'Blender', 'status': 'ready'}
        cloud = {'id': 'dashscope', 'label': '百炼', 'status': 'configured'}
        self.app.cloud.base.geometry_python = Path(__file__)
        with patch('fablespool.desktop_production.ollama_checks', return_value=[]), \
                patch('fablespool.desktop_production.comfy_checks', return_value=[]) as geometry, \
                patch.object(self.app, 'describe_weights'), \
                patch('fablespool.desktop_production.tool_check', return_value=blender) as tool, \
                patch('fablespool.desktop_production.cloud_checks', return_value=[cloud]) as cloud_checks, \
                patch.object(self.app.cloud, 'probe', return_value={'status': 'connected'}) as probe:
            self.app.request('/api/startup', {'mode': 'cloud_api', 'kind': 'dimension'})
            self.wait_for(lambda state: state['phase'] == 'ready')
        tool.assert_called_once_with('Blender', self.app.cloud.base.blender, 'FABLE_BLENDER')
        probe.assert_called_once_with('dashscope', {})
        self.assertEqual(geometry.call_args.args[1], self.app.cloud.base.default_local_model)
        self.assertEqual(cloud_checks.call_args.args[1:], ('dimension', None))

    def test_freecad_alone_satisfies_tool_gate_without_downloading_blender(self):
        missing = {'id': 'blender', 'label': 'Blender', 'status': 'missing_config'}
        freecad = {'id': 'freecad', 'label': 'FreeCAD', 'status': 'ready'}
        self.app.cloud.base.geometry_python = Path(__file__)
        with patch('fablespool.desktop_production.ollama_checks', return_value=[]), \
                patch('fablespool.desktop_production.comfy_checks', return_value=[]), \
                patch.object(self.app, 'describe_weights'), \
                patch('fablespool.desktop_production.tool_check', side_effect=[missing, freecad]) as tool, \
                patch.object(self.app, 'repair_environment') as repair:
            self.app.request('/api/startup', {})
            self.wait_for(lambda state: state['phase'] == 'ready')
        self.assertEqual([invocation.args[0] for invocation in tool.call_args_list], ['Blender', 'FreeCAD'])
        repair.assert_not_called()

    def test_missing_tools_try_blender_before_freecad(self):
        blender = {'id': 'blender', 'label': 'Blender', 'status': 'missing_config', 'repair_action': 'install_blender'}
        freecad = {'id': 'freecad', 'label': 'FreeCAD', 'status': 'missing_config', 'repair_action': 'freecad'}
        with patch.object(self.app, 'startup_environment', side_effect=[report(blender, freecad), report(blender, freecad),
                                                                       report(dict(freecad, status='ready'))]), \
                patch.object(self.app, 'repair_environment', side_effect=[
                    {'repair_errors': {'blender': '下载失败。'}}, {}]) as repair:
            self.app.request('/api/startup', {})
            ready = self.wait_for(lambda state: state['phase'] == 'ready')
        self.assertEqual(ready['total_checks'], 1)
        self.assertEqual(repair.call_args_list, [
            call(('local', 'figurine', None, None), ['install_blender'], {}, 'nvidia_cu126'),
            call(('local', 'dimension', None, None), ['freecad'], {}, 'nvidia_cu126'),
        ])

    def test_both_tools_missing_offers_manual_configuration(self):
        blender = {'id': 'blender', 'label': 'Blender', 'status': 'missing_config',
                   'message': '缺少 Blender。', 'guide': 'blender-guide'}
        freecad = {'id': 'freecad', 'label': 'FreeCAD', 'status': 'missing_config',
                   'message': '缺少 FreeCAD。', 'guide': 'freecad-guide'}
        with patch.object(self.app, 'startup_environment', return_value=report(blender, freecad)), \
                patch.object(self.app, 'repair_environment') as repair:
            self.app.request('/api/startup', {})
            failed = self.wait_for(lambda state: state['phase'] == 'failed')
        self.assertEqual(failed['check_id'], 'blender')
        self.assertEqual(failed['total_checks'], 1)
        self.assertIn('Blender 或 FreeCAD', failed['message'])
        self.assertEqual(failed['modeling_guides'], {'blender': 'blender-guide', 'freecad': 'freecad-guide'})
        repair.assert_not_called()

    def test_pending_blender_download_is_deferred_to_the_startup_gate(self):
        self.app.startup_gate = True
        self.app.save_tool_downloads({'blender': 'nvidia_cu126'})
        with patch('fablespool.desktop_production.can_install_tools', return_value=True), \
                patch.object(self.app, 'resume_tool_downloads') as resume, self.app:
            resume.assert_not_called()
            self.assertFalse(self.app.repair_environment_lock.locked())
            self.assertIn('blender', self.app.pending_tool_downloads())

    def test_ollama_manifest_access_error_has_actionable_diagnostics(self):
        self.app.service_log('ollama').write_text(
            r'bad manifest: CreateFile C:\Users: Access is denied', encoding='utf-8')
        process = Mock()
        process.poll.return_value = None
        self.app.launches['ollama'] = (process, 0, 0)
        model = {'id': 'ollama_model', 'label': '本地规划模型', 'status': 'missing_dependency'}
        check = self.app.describe_diagnostics(report(model))['checks'][0]
        self.assertEqual(check['error_code'], 'planner_manifest_permission')
        self.assertNotIn('repair_action', check)
        models = self.root / 'ollama-models'
        models.mkdir()
        with patch('fablespool.desktop_production.unreadable_model_directory', return_value=None):
            self.app.select_ollama_models(models)
        self.assertEqual(self.app.tool_paths()['ollama_models'], str(models.resolve()))
        process.terminate.assert_called_once()
        self.assertNotIn('ollama', self.app.launches)

    def test_model_folder_with_unreadable_parent_is_rejected_before_reconfiguring(self):
        models = self.root / 'ollama-models'
        models.mkdir()
        with patch('fablespool.desktop_production.unreadable_model_directory', return_value=self.root):
            with self.assertRaises(ApiError) as failure:
                self.app.select_ollama_models(models)
        self.assertEqual(failure.exception.code, 'planner_manifest_permission')
        self.assertIn(str(self.root), str(failure.exception))
        self.assertNotIn('ollama_models', self.app.tool_paths())
