import hashlib
import io
import json
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile

from fablespool.api_errors import ApiError
from fablespool.desktop_production import DesktopProduction
from fablespool.local_services import managed_service_files
from fablespool.local_task import cancel_comfy, task_process_tree
from fablespool.tool_install import RUNTIME_DIR, install_tool
from fablespool.workflow import Settings
from test_asset_pipeline import asset_form


class LocalSetupAndPauseTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_verified_runtime_install_keeps_existing_comfy_models(self):
        original_weights = self.root / 'ComfyUI_windows_portable/ComfyUI/models/checkpoints/test.safetensors'
        original_weights.parent.mkdir(parents=True)
        original_weights.write_bytes(b'keep the existing weight')
        archive = io.BytesIO()
        with ZipFile(archive, 'w') as zip_file:
            zip_file.writestr('ComfyUI_windows_portable/python_embeded/python.exe', b'python')
            zip_file.writestr('ComfyUI_windows_portable/ComfyUI/main.py', b'comfy')
        content = archive.getvalue()
        release = ('https://github.com/test/test.zip', len(content), hashlib.sha256(content).hexdigest())
        with patch('fablespool.tool_install.supported', return_value=True), \
                patch('fablespool.tool_install.release', return_value=release), \
                patch('fablespool.tool_install.open_release', return_value=io.BytesIO(content)):
            installed = install_tool(self.root, 'comfy')
        self.assertEqual(installed, self.root / RUNTIME_DIR / 'comfy')
        self.assertEqual(managed_service_files(Settings({}, tools=self.root), 'comfy')[0],
                         installed / 'python_embeded/python.exe')
        self.assertEqual(original_weights.read_bytes(), b'keep the existing weight')

    def test_wrong_digest_does_not_promote_a_runtime(self):
        release = ('https://github.com/test/test.zip', 4, '0' * 64)
        with patch('fablespool.tool_install.supported', return_value=True), \
                patch('fablespool.tool_install.release', return_value=release), \
                patch('fablespool.tool_install.open_release', return_value=io.BytesIO(b'bad!')), \
                self.assertRaisesRegex(ValueError, 'SHA-256'):
            install_tool(self.root, 'ollama')
        self.assertEqual(list((self.root / RUNTIME_DIR).iterdir()), [])

    def test_remove_and_cancel_only_the_paused_comfy_prompt(self):
        active_prompt = '11111111-2222-4333-8444-555555555555'
        empty = {'queue_pending': [[0, 'another-prompt']], 'queue_running': []}
        queue = {'queue_pending': [[0, 'queued-prompt'], *empty['queue_pending']],
                 'queue_running': [[0, active_prompt, {}, {'client_id': 'job-a'}]]}
        job = {'id': 'job-a', 'details': {'precision_candidates': {'base': {'comfy_pending_id': 'queued-prompt'}}}}
        stop_server = Mock()
        stats = {'system': {'comfyui_version': '0.47.0'}}
        with patch('fablespool.local_task.json_api', side_effect=[queue, stats, empty, empty, empty]), \
                patch('fablespool.local_task.fetch') as post, patch('fablespool.local_task.sleep'):
            cancel_comfy(Settings({}), job, stop_server)
        stop_server.assert_not_called()
        comfy = Settings({}).comfy
        self.assertEqual([(call.args[0], json.loads(call.args[1])) for call in post.call_args_list],
                         [(comfy + '/queue', {'delete': ['queued-prompt']}),
                          (comfy + f'/api/jobs/{active_prompt}/cancel', {})])

    def test_pause_is_persisted_and_resume_keeps_completed_checkpoints(self):
        app = DesktopProduction(self.root)
        job = app.workbench.request('/api/jobs', asset_form())[0]
        claimed = app.store.claim('local')
        self.assertEqual(claimed['id'], job['id'])
        details = {**claimed['details'], 'comfy_prompt_id': 'interrupted',
                   'stage_results': {'plan': {'artifact': 'plan.json'}}}
        job_id = job['id']
        app.store.update(job_id, 'running', 'geometry', details)
        self.assertEqual(app.request(f'/api/jobs/{job_id}/pause', {})['value']['status'], 'pausing')
        self.assertFalse(app.store.update(job_id, 'completed', 'output', details))
        app.store.recover()
        self.assertIsNone(app.store.claim('local'))
        with self.assertRaises(ApiError):
            app.store.retry(job_id)
        with patch('fablespool.desktop_production.cancel_comfy') as cancel:
            app.finish_pause(app.store.next_pause())
        cancel.assert_called_once()
        paused = app.store.get(job_id)
        self.assertEqual(paused['status'], 'paused')
        self.assertEqual(paused['stage'], 'geometry')
        self.assertNotIn('comfy_prompt_id', paused['details'])
        self.assertEqual(paused['details']['stage_results'], details['stage_results'])
        self.assertEqual(app.store.retry(job_id)['status'], 'queued')

    def test_task_process_is_stopped_when_the_isolation_scope_closes(self):
        command = [sys.executable, '-c', 'import sys,time; sys.stdin.buffer.read(1); print("running", flush=True); time.sleep(20); print("completed", flush=True)']
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=sys.platform != 'win32') as process:
            try:
                with task_process_tree(process):
                    process.stdin.write(b'1')
                    process.stdin.flush()
                    self.assertEqual(process.stdout.readline(), b'running\r\n' if sys.platform == 'win32' else b'running\n')
                process.wait(timeout=3)
                self.assertEqual(process.stdout.read(), b'')
            finally:
                if process.poll() is None:
                    if sys.platform == 'win32':
                        process.kill()
                    else:
                        process.send_signal(signal.SIGKILL)
