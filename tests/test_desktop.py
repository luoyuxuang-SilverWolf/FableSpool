import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from fablespool.artifacts import publish_outputs, required_outputs
from fablespool.desktop import DesktopWorkspace
from fablespool.jobs import JobStore, parse_request
from fablespool.workflow import Settings

from test_asset_pipeline import asset_form
from test_workflow import GLB


class DesktopWorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = JobStore(self.root / 'old')
        self.workspace = DesktopWorkspace(self.root / 'client')
        request, images = parse_request(asset_form())
        self.job = self.store.create(request, Settings({}).models('local', 'figurine'), images)
        self.source = self.store.directory(self.job['id'])
        stage = self.root / 'stage'
        stage.mkdir()
        for name in required_outputs(request):
            (stage / name).write_bytes(GLB if name == 'preview.glb' else b'fixture')
        publish_outputs(self.source, stage, self.job)
        self.store.update(self.job['id'], 'completed', 'output', {})

    def test_import_and_export_are_independent_of_old_assets(self):
        identifier = self.job['id']
        self.assertEqual([job['id'] for job in self.workspace.select_source(self.store.root)['jobs']], [identifier])
        imported = self.workspace.import_job(identifier)
        model = Path(imported['model_path'])
        self.assertNotEqual(model, self.source / 'preview.glb')
        self.assertEqual(model.read_bytes(), GLB)
        self.assertEqual(self.workspace.import_job(identifier), imported)
        self.assertEqual(self.workspace.status()['imports'], [imported])
        (self.source / 'preview.glb').unlink()
        output = self.root / 'saved.zip'
        self.workspace.save_bundle(identifier, str(output))
        with ZipFile(output) as archive:
            self.assertEqual(set(archive.namelist()), set(imported['files']))
            self.assertEqual(archive.read('preview.glb'), GLB)

    def test_hash_mismatch_does_not_publish_an_import(self):
        self.workspace.select_source(self.store.root)
        (self.source / 'model.stl').write_bytes(b'altered')
        with self.assertRaisesRegex(ValueError, '校验失败'):
            self.workspace.import_job(self.job['id'])
        self.assertEqual(self.workspace.status()['imports'], [])
        self.assertEqual(list(self.workspace.root.iterdir()), [])
