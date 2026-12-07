import json
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fablespool.activity_log import PREVIEW_LIMIT, ActivityLog, request_label
from fablespool.desktop import serve
from fablespool.support_diagnostics import diagnostic, tool_evidence


class ActivityLogTest(unittest.TestCase):
    def test_case_export_keeps_retries_and_environment_without_private_payloads(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = ActivityLog(root / 'activity')
            case_id = log.case_for('comfy')
            unrelated = log.case_for('ollama')
            check = {'component': 'comfy', 'case_id': case_id, 'check': 'comfy',
                     'status': 'failed', 'error_code': 'tool_missing', 'missing_files': ['ComfyUI/main.py']}
            log.observe_check('comfy', check)
            log.observe_check('comfy', check)
            log.observe_check('comfy', check)
            with log.scoped(case_id, 'comfy'):
                diagnostic('environment_snapshot', app_version='0.3.5', free_bytes=123456, gpu='NVIDIA GeForce RTX 4060',
                           hostname='private-workstation', path=r'C:\Users\private-user', api_key='secret-api-key')
                diagnostic('tool_setup', phase='unpacking', status='failed', error_code='tool_archive_unpack',
                           evidence=tool_evidence('CRC error https://private.example/file?signature=private-token'),
                           headers='Bearer secret-api-key', message='raw task text')
                diagnostic('tool_setup', phase='completed', status='completed')
            log.record_diagnostic('tool_setup', case_id=unrelated, component='ollama', status='failed')
            self.assertEqual(ActivityLog(root / 'activity').active_case('comfy'), case_id)
            self.assertEqual(len(log.preview(component='comfy', errors_only=True)), 2)
            self.assertEqual(log.preview(case_id=case_id)[-1]['phase'], 'completed')
            destination = root / 'issue.zip'
            log.export(destination, case_id)
            with ZipFile(destination) as archive:
                self.assertEqual(set(archive.namelist()), {'诊断摘要.md', '故障时间线.jsonl', '环境信息.json', '工具输出摘要.txt'})
                text = '\n'.join(archive.read(name).decode('utf-8') for name in archive.namelist())
            for private in ('private-user', 'secret-api-key', 'private-token', 'raw task text', 'private-workstation', unrelated):
                self.assertNotIn(private, text)
            for evidence in ('ComfyUI/main.py', 'tool_archive_unpack', 'NVIDIA GeForce RTX 4060', '"repeat_count": 2', '"phase": "completed"'):
                self.assertIn(evidence, text)

    def test_exports_local_logs_without_recording_payloads(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = ActivityLog(root / 'activity')
            log.ui([
                {'kind': 'click', 'area': 'settings', 'section': 'tools', 'action': 'import-tool-archive',
                 'value': 'secret-field-value'},
                {'kind': 'change', 'area': 'settings', 'section': 'providers', 'action': 'secret-field-value'},
            ])
            name = request_label('workbench', {'path': '/api/jobs/private-id/retry?token=secret-field-value'})
            log.record('operation_finished', operation=name, status='ok')
            target = root / 'review.zip'
            self.assertEqual(log.export(target), {'files': 1})
            with ZipFile(target) as archive:
                members = archive.namelist()
                self.assertEqual(len(members), 1)
                text = archive.read(members[0]).decode()
            self.assertNotIn('secret-field-value', text)
            self.assertNotIn('private-id', text)
            entries = [json.loads(line) for line in text.splitlines()]
            self.assertEqual(entries[0]['action'], 'import-tool-archive')
            self.assertEqual(entries[1]['action'], '')
            self.assertEqual(entries[2]['operation'], '/api/jobs/:parameter/retry')
            self.assertEqual(entries[3]['event'], 'activity_export')

    def test_job_submission_is_logged_and_job_polling_is_omitted(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            log = ActivityLog(directory)
            lines = '\n'.join(json.dumps({'op': 'workbench', 'args': {'path': '/api/jobs', 'body': body}})
                              for body in (None, {'description': 'private task description'}))
            with patch('sys.stdin', StringIO(lines)), patch('sys.stdout', StringIO()):
                serve({'workbench': lambda **_: {}}, log)
            recorded = next(directory.glob('*.jsonl')).read_text(encoding='utf-8')
            entries = [json.loads(line) for line in recorded.splitlines()]
            self.assertEqual([entry['operation'] for entry in entries], ['/api/jobs'])
            self.assertNotIn('private task description', recorded)

    def test_preview_tails_valid_rows_across_dates_and_updates_without_writing_logs(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            log = ActivityLog(directory)
            first_day = directory / '2026-12-06.jsonl'
            second_day = directory / '2026-12-07.jsonl'
            first_day.write_text(''.join(json.dumps({
                'time': '2026-12-06T21:00:00Z', 'event': 'operation_finished', 'elapsed_ms': index,
            }) + '\n' for index in range(125)), encoding='utf-8')
            second_day.write_text('malformed\n{"time":"2026-12-07T00:00:00Z","event":"desktop_started"}\n', encoding='utf-8')
            old = log.preview()
            self.assertEqual(len(old), PREVIEW_LIMIT)
            self.assertEqual(old[0]['elapsed_ms'], 26)
            self.assertEqual(old[-1]['event'], 'desktop_started')
            with second_day.open('a', encoding='utf-8') as output:
                output.write('{"time":"2026-12-07T00:00:01Z","event":"tool_setup","phase":"completed"}\nunfinished')
            new = log.preview()
            self.assertEqual(new[:-1], old[1:])
            self.assertEqual(new[-1]['phase'], 'completed')
            self.assertEqual(len({entry['key'] for entry in new}), PREVIEW_LIMIT)
            with patch('sys.stdin', StringIO('{"op":"activity_preview"}\n')), patch('sys.stdout', StringIO()):
                serve({'activity_preview': log.preview}, log)
            self.assertEqual(log.preview(), new)
