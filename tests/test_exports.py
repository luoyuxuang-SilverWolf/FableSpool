import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fablespool.exports import ExportLocation, save_files


class ExportTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = (Path(temp.name) / 'workspace').absolute()
        self.production = self.workspace / 'production'
        self.production.mkdir(parents=True)
        self.location = ExportLocation(self.workspace)

    def test_default_relative_custom_folder_and_fallback(self):
        default = self.workspace / 'exports'
        self.assertEqual(Path(self.location.current()['path']), default)
        folder = self.workspace / '模型 文件'
        folder.mkdir()
        self.assertTrue(self.location.configure(str(folder))['custom'])
        self.assertEqual(json.loads(self.location.config.read_text(encoding='utf8')), {'folder': folder.name})
        self.assertEqual(Path(ExportLocation(self.workspace).current()['path']), folder)
        folder.rmdir()
        self.assertEqual(self.location.current(), {'path': str(default), 'custom': True, 'fallback': True})
        self.assertFalse(self.location.configure()['custom'])

    def test_rejected_changes_keep_previous_setting(self):
        choice = self.workspace.parent / 'custom exports'
        choice.mkdir()
        self.location.configure(str(choice))
        with self.assertRaisesRegex(ValueError, '任务数据目录以外'):
            self.location.configure(str(self.production))
        with patch('fablespool.exports.NamedTemporaryFile', side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, '可写'):
                self.location.configure(str(self.workspace))
        self.assertEqual(Path(self.location.current()['path']), choice)

    def test_save_to_chosen_folder_and_preserve_existing_file_on_replace_failure(self):
        folder = self.workspace.parent / '另存模型'
        folder.mkdir()
        source = self.production / 'model.stl'
        source.write_bytes(b'model')
        bundle = folder / '我的模型.zip'
        args = {'bundle': True, 'protected': self.location.protected}
        result = save_files(str(bundle), [('model.stl', source)], **args)
        self.assertEqual(result['name'], bundle.name)
        with ZipFile(bundle) as archive:
            self.assertEqual(archive.read('model.stl'), b'model')
        saved = bundle.read_bytes()
        with patch('fablespool.exports.Path.replace', side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, '另选可写目录'):
                save_files(str(bundle), [('model.stl', source)], **args)
        self.assertEqual(bundle.read_bytes(), saved)
        self.assertEqual(list(folder.iterdir()), [bundle])
        with self.assertRaisesRegex(ValueError, '任务数据目录以外'):
            save_files(str(self.production / 'unsafe.zip'), [('model.stl', source)], **args)
