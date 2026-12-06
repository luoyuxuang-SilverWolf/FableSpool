import json
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fablespool.activity_log import ActivityLog, request_label
from fablespool.desktop import serve


class ActivityLogTest(unittest.TestCase):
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
