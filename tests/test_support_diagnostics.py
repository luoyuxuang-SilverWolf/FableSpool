import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from fablespool.cloud_run import CloudRun
from fablespool.support_diagnostics import diagnostic_scope
from fablespool.tool_download import download_archive
from fablespool.workflow import Settings, WorkflowError, fetch, local_geometry, run_tool


class SupportDiagnosticsTest(unittest.TestCase):
    def test_download_interruption_preserves_checkpoints_and_reports_retry_count(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / '0000.part').write_bytes(b'ab')
            report = Mock()
            opener = Mock(side_effect=OSError('private-download-url'))
            with diagnostic_scope(report), patch('fablespool.tool_download.CHUNK_SIZE', 4), \
                    patch('fablespool.tool_download.sleep'):
                with self.assertRaises(OSError):
                    download_archive(opener, 'official', directory / 'archive.zip', 4, '0' * 64, Mock())
            self.assertEqual(opener.call_count, 3)
            self.assertEqual((directory / '0000.part').read_bytes(), b'ab')
            name, fields = report.call_args.args
            self.assertEqual(name, 'tool_transfer')
            self.assertEqual((fields['resumed_bytes'], fields['retry_count'], fields['status']), (2, 2, 'failed'))
            self.assertNotIn('private-download-url', json.dumps(fields))

    def test_comfy_out_of_memory_has_a_specific_failure_code(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'workflow-api.json').write_text('{}', encoding='utf-8')
            job = {'id': '0' * 32, 'request': {'source_views': {}}, 'models': {}}
            failure = {'fixture': {'outputs': {}, 'status': {'messages': [
                ['execution_error', {'exception_message': 'CUDA out of memory. Private input file: secret.png'}],
            ]}}}
            with patch('fablespool.workflow.json_api', return_value=failure):
                with self.assertRaises(WorkflowError) as result:
                    local_geometry(Settings({}), job, directory, {'comfy_prompt_id': 'fixture'}, Mock())
            self.assertEqual(result.exception.code, 'geometry_gpu_oom')
            self.assertEqual(result.exception.metrics['diagnostic_evidence'], ['gpu_out_of_memory'])

    def test_export_worker_reports_exit_status_without_raw_output(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            report = Mock()
            error = subprocess.CalledProcessError(17, ['blender'], stderr=b'PermissionError: sensitive-file-name.glb')
            with diagnostic_scope(report), patch('fablespool.workflow.subprocess.run', side_effect=error):
                with self.assertRaises(WorkflowError):
                    run_tool(['blender.exe'], directory, 30, directory)
            event, fields = report.call_args.args
            self.assertEqual(event, 'job_stage')
            self.assertEqual(fields['exit_code'], 17)
            self.assertEqual(fields['error_code'], 'export_failed')
            self.assertEqual(fields['evidence'], ['tool_permission_denied'])
            self.assertNotIn('sensitive-file-name', json.dumps(fields))

    def test_cloud_http_failure_and_unknown_submission_keep_their_distinct_stages(self):
        report = Mock()
        opener = Mock()
        opener.open.side_effect = HTTPError('https://private.example/?key=secret', 403, 'private', {}, None)
        with diagnostic_scope(report), patch('fablespool.workflow.build_opener', return_value=opener):
            with self.assertRaises(WorkflowError):
                fetch('https://private.example/?key=secret', b'private input', {'Authorization': 'Bearer secret'})
            execution = CloudRun({}, Mock(), Mock())
            execution.mark('submission_unknown')
        records = [entry.args for entry in report.call_args_list]
        self.assertEqual(records[0][0], 'cloud_request')
        self.assertEqual(records[0][1]['http_status'], 403)
        self.assertEqual(records[1], ('cloud_stage', {'phase': 'submission_unknown'}))
        self.assertNotIn('secret', json.dumps(records))
