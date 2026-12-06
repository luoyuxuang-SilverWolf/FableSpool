import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fablespool.artifacts import write_json
from fablespool.desktop_production import DesktopProduction
from fablespool.progress import event
from fablespool.repair import RepairWorkspace, repair_options


class PrintRepairTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.desktop = DesktopProduction(self.root / 'workspace')
        self.repair = self.desktop.repair
        self.source = self.root / '模型.obj'
        self.source.write_text('original fixture', encoding='utf-8')
        self.identifier = self.repair.add(self.source)['id']
        self.folder = self.repair.directory(self.identifier)

    def run_candidate(self, mode='manual', *, blocking=(), review=()):
        def worker(command, scratch, timeout, source):
            output = scratch / 'result'
            header = b'glTF\x02\x00\x00\x00\x14\x00\x00\x00' + b'\x00' * 8
            (output / 'original.glb').write_bytes(header)
            (output / 'repaired.glb').write_bytes(header)
            (output / 'model.stl').write_bytes(b'model')
            write_json(output / 'report.json', {'adoption': {'automatic': not blocking and not review,
                       'blocking': blocking, 'review': review}})

        with patch('fablespool.repair.run_tool', side_effect=worker):
            self.repair.run(self.identifier, {'mode': mode}, True, 'blender')
        return self.repair.record(self.identifier)['latest']

    def test_auto_publish_preserves_older_adoption_when_recheck_needs_review(self):
        first = self.run_candidate('auto')
        blocked = self.run_candidate('auto', blocking=['open mesh'])
        latest = self.repair.view(self.identifier)['value']
        self.assertEqual(latest['result'], first)
        self.assertEqual(latest['candidate'], blocked)
        self.assertTrue(latest['preview']['adopted'].endswith(first + '/repaired.glb'))
        with self.assertRaisesRegex(ValueError, '阻断项'):
            self.repair.change(self.identifier, 'adopt', {'version': blocked, 'confirmed': True})
        pending = self.run_candidate('auto', review=['shape drift'])
        with self.assertRaisesRegex(ValueError, '复核'):
            self.repair.change(self.identifier, 'adopt', {'version': pending})
        self.repair.change(self.identifier, 'adopt', {'version': pending, 'confirmed': True})
        self.repair.change(self.identifier, 'rollback', {'version': pending})
        self.assertEqual(self.repair.record(self.identifier)['result'], first)

    def test_backup_contains_integrity_manifest_and_failed_export_leaves_existing_file(self):
        revision = self.run_candidate('auto')
        backup = self.root / '备份.zip'
        self.repair.save(self.identifier, revision, 'backup', backup)
        with ZipFile(backup) as archive:
            files = json.loads(archive.read('checks.json'))
            self.assertIn('originals/original.obj', files)
            self.assertIn('adopted/model.stl', files)
            for name, metadata in files.items():
                data = archive.read(name)
                self.assertEqual(metadata, {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        destination = self.root / '模型.stl'
        destination.write_bytes(b'existing')
        (self.folder / revision / 'model.stl').write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, '版本校验失败'):
            self.repair.save(self.identifier, revision, 'model.stl', destination)
        self.assertEqual(destination.read_bytes(), b'existing')

    def test_unadopted_project_can_be_backed_up_without_exporting_a_print_version(self):
        candidate = self.run_candidate()
        backup = self.root / 'candidate.zip'
        reply = self.desktop.save_asset('/api/repair/' + self.identifier + '/backup', backup)
        self.assertEqual(reply['path'], str(backup))
        with ZipFile(backup) as archive:
            self.assertIn('candidate/model.stl', archive.namelist())
            self.assertNotIn('adopted/model.stl', archive.namelist())
        with self.assertRaisesRegex(ValueError, '当前已采用'):
            self.repair.save(self.identifier, candidate, 'model.stl', self.root / 'candidate.stl')

    def test_reopen_reports_interrupted_operation_with_versions_intact(self):
        revision = self.run_candidate('auto')
        item = self.repair.record(self.identifier)
        item['operation']['state'] = 'running'
        write_json(self.folder / 'project.json', item)
        copy = RepairWorkspace(self.desktop.workspace, self.repair.store, self.repair.exports)
        reopened = copy.view(self.identifier)['value']
        self.assertEqual(reopened['result'], revision)
        self.assertEqual(reopened['operation']['state'], 'failed')

    def test_live_progress_reports_current_engine_stage_and_keeps_failure_log(self):
        def worker(command, scratch, timeout, source):
            event(scratch, 'inspect', '检查网格')
            live = self.desktop.request('/api/repair/' + self.identifier + '/progress')['value']
            self.assertEqual(live['state'], 'running')
            self.assertEqual(live['stage'], 'inspect')
            self.assertEqual(live['message'], '检查网格')
            self.assertEqual([row['stage'] for row in live['events']], ['prepare', 'inspect'])
            raise ValueError('样件不可读取')

        with patch('fablespool.repair.run_tool', side_effect=worker), self.assertRaisesRegex(ValueError, '样件不可读取'):
            self.repair.run(self.identifier, {}, True, 'blender')
        reopened = RepairWorkspace(self.desktop.workspace, self.repair.store, self.repair.exports)
        final = reopened.progress(self.identifier)
        self.assertEqual(final['state'], 'failed')
        self.assertEqual(final['events'][-1]['level'], 'error')
        self.assertEqual(final['events'][-1]['stage'], 'inspect')

    def test_print_options_reject_invalid_values(self):
        self.assertEqual(repair_options({})['mode'], 'manual')
        for values in ({'p95_mm': 1, 'max_drift_mm': .1}, {'target_mm': [None, float('nan'), None]},
                       {'nozzle_mm': .2, 'layer_mm': .2}, {'orientation': 'custom'}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                repair_options(values)
