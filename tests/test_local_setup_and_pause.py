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
from fablespool.tool_download import download_archive
from fablespool.tool_install import COMFY_PACKAGES, OLLAMA_PACKAGE, RUNTIME_DIR, install_tool, promote_runtime
from fablespool.workflow import Settings
from test_asset_pipeline import asset_form


class Response(io.BytesIO):
    def __init__(self, body, status=200, content_range=None):
        super().__init__(body)
        self.status = status
        self.headers = {'Content-Range': content_range}


class LocalSetupAndPauseTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_verified_runtime_install_keeps_existing_comfy_models(self):
        original_weights = self.root / 'ComfyUI_windows_portable/ComfyUI/models/checkpoints/test.safetensors'
        original_weights.parent.mkdir(parents=True)
        original_weights.write_bytes(b'keep the existing weight')
        residual_python = self.root / RUNTIME_DIR / 'comfy/python_embeded/python.exe'
        residual_python.parent.mkdir(parents=True)
        residual_python.write_bytes(b'incomplete installation')
        archive = io.BytesIO()
        with ZipFile(archive, 'w') as zip_file:
            zip_file.writestr('ComfyUI_windows_portable/python_embeded/python.exe', b'python')
            zip_file.writestr('ComfyUI_windows_portable/ComfyUI/main.py', b'comfy')
        content = archive.getvalue()
        release = ('https://github.com/test/test.zip', len(content), hashlib.sha256(content).hexdigest())
        with patch('fablespool.tool_install.supported', return_value=True), \
                patch('fablespool.tool_install.release', return_value=release), \
                patch('fablespool.tool_install.open_release', return_value=Response(content)):
            installed = install_tool(self.root, 'comfy')
        self.assertEqual(installed, self.root / RUNTIME_DIR / 'comfy')
        self.assertEqual(managed_service_files(Settings({}, tools=self.root), 'comfy')[0],
                         installed / 'python_embeded/python.exe')
        self.assertEqual((installed / 'ComfyUI/main.py').read_bytes(), b'comfy')
        backup, = (self.root / RUNTIME_DIR).glob('comfy.incomplete-*')
        self.assertEqual((backup / 'python_embeded/python.exe').read_bytes(), b'incomplete installation')
        self.assertEqual(original_weights.read_bytes(), b'keep the existing weight')

    def test_failed_activation_restores_the_previous_runtime(self):
        destination = self.root / 'comfy'
        destination.mkdir()
        (destination / 'keep').touch()
        staged = self.root / 'staged'
        staged.mkdir()
        rename = Path.rename

        def fail_when_activating(path, target):
            if path == staged:
                raise PermissionError('locked')
            return rename(path, target)

        with patch.object(Path, 'rename', fail_when_activating), self.assertRaisesRegex(ValueError, '未能切换'):
            promote_runtime(staged, destination, Mock())
        self.assertTrue((destination / 'keep').is_file())
        self.assertTrue(staged.is_dir())
        self.assertEqual(list(self.root.glob('comfy.incomplete-*')), [])

    def test_wrong_digest_does_not_promote_a_runtime(self):
        release = ('https://github.com/test/test.zip', 4, '0' * 64)
        with patch('fablespool.tool_install.supported', return_value=True), \
                patch('fablespool.tool_install.release', return_value=release), \
                patch('fablespool.tool_install.open_release', return_value=Response(b'bad!')), \
                self.assertRaisesRegex(ValueError, 'SHA-256'):
            install_tool(self.root, 'ollama')
        self.assertFalse((self.root / RUNTIME_DIR / 'ollama').exists())
        self.assertEqual(list((self.root / RUNTIME_DIR / 'downloads').rglob('*.zip')), [])

    def test_offline_archive_is_verified_and_extracted_without_network(self):
        archive = self.root / OLLAMA_PACKAGE
        with ZipFile(archive, 'w') as package:
            package.writestr('ollama.exe', b'ollama')
        content = archive.read_bytes()
        asset = (f'https://github.com/test/{archive.name}', len(content), hashlib.sha256(content).hexdigest())
        with patch('fablespool.tool_install.supported', return_value=True), \
                patch('fablespool.tool_install.release', return_value=asset), \
                patch('fablespool.tool_install.open_release', side_effect=AssertionError('unexpected network request')):
            installed = install_tool(self.root / 'tools', 'ollama', local_archive=archive)
            self.assertEqual((installed / 'ollama.exe').read_bytes(), b'ollama')
            archive.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                install_tool(self.root / 'other', 'ollama', local_archive=archive)
        self.assertFalse((self.root / 'other' / RUNTIME_DIR / 'ollama').exists())

    def test_import_respects_configured_tools_and_detects_the_variant(self):
        app = DesktopProduction(self.root)
        tools = self.root / 'chosen tools'
        tools.mkdir()
        app.tools_file.write_text(json.dumps({'tools': str(tools)}), encoding='utf-8')
        app = DesktopProduction(self.root)
        intel = self.root / 'download (1).7z'
        intel.write_bytes(b'official')
        with patch.dict(COMFY_PACKAGES, {'intel': (8, '0' * 64)}), \
                patch('fablespool.desktop_production.install_tool') as install, \
                patch.object(app, 'start_services'):
            self.assertEqual(app.install_tool_archive(intel), {'tool': 'comfy'})
            self.assertEqual(install.call_args.args, (tools, 'comfy', 'intel'))
            self.assertEqual(install.call_args.kwargs['local_archive'], intel)

    def test_range_download_resumes_complete_and_partial_chunks(self):
        content = b'example123'
        (self.root / '0000.part').write_bytes(content[:4])
        (self.root / '0001.part').write_bytes(content[4:6])
        archive = self.root / 'archive.zip'

        def open_range(_url, headers):
            start, end = map(int, headers['Range'].removeprefix('bytes=').split('-'))
            return Response(content[start:end + 1], 206, f'bytes {start}-{end}/{len(content)}')

        opener = Mock(side_effect=open_range)
        progress = Mock()
        with patch('fablespool.tool_download.CHUNK_SIZE', 4):
            download_archive(opener, 'official', archive, len(content), hashlib.sha256(content).hexdigest(), progress)
        self.assertEqual(archive.read_bytes(), content)
        self.assertEqual({entry.args[1]['Range'] for entry in opener.call_args_list}, {'bytes=6-7', 'bytes=8-9'})
        self.assertEqual(progress.call_args_list[0].args, ('downloading', 6, len(content)))
        self.assertEqual(list(self.root.glob('*.part')), [])

    def test_download_plan_is_restored_after_reopening_the_workspace(self):
        first = DesktopProduction(self.root)
        first.save_tool_downloads({'ollama': 'nvidia_cu126', 'comfy': 'intel'})
        reopened = DesktopProduction(self.root)
        pending = reopened.pending_tool_downloads()
        self.assertEqual(pending, {'ollama': 'nvidia_cu126', 'comfy': 'intel'})
        with patch('fablespool.desktop_production.install_tool') as install, patch.object(reopened, 'start_services'):
            reopened.repair_environment_lock.acquire()
            reopened.resume_tool_downloads(pending)
            self.assertEqual([call.args[1:] for call in install.call_args_list], [('ollama', 'nvidia_cu126'), ('comfy', 'intel')])
        self.assertEqual(reopened.pending_tool_downloads(), {})
        self.assertEqual(reopened.tool_install_progress['phase'], 'completed')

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
