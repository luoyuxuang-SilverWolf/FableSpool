import hashlib
import io
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fablespool.jobs import JobStore, LOCAL_STANDARD, parse_request
from fablespool.local_models import MODEL_FILES, DownloadFailed, LocalModels, model_directory, partial_path
from fablespool.model_files import ModelFile
from fablespool.workflow import Settings

from test_asset_pipeline import asset_form


class RangeResponse(io.BytesIO):
    status = 206

    def __init__(self, payload, start, end):
        super().__init__(payload[start:end + 1])
        self.headers = {'Content-Range': 'bytes {}-{}/{}'.format(start, end, len(payload))}


class LocalModelDownloadTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = JobStore(self.root / 'production')
        self.settings = Settings({}, tools=self.root / 'tools')
        self.library = LocalModels(self.store)
        self.payload = b'pinned mesh weight test' * 31
        self.asset = ModelFile('shape.safetensors', len(self.payload), hashlib.sha256(self.payload).hexdigest(),
                               {key: 'https://' + key + '.example/file' for key in ('hub', 'modelscope', 'mirror')})
        manifest = patch.dict(MODEL_FILES, {LOCAL_STANDARD: (self.asset,)})
        manifest.start()
        self.addCleanup(manifest.stop)
        self.folder = model_directory(self.settings, LOCAL_STANDARD)
        self.folder.mkdir(parents=True)
        self.target = self.folder / self.asset.name
        self.part = partial_path(self.target, self.asset)

    def status(self):
        return next(row for row in self.library.status(self.settings)['models'] if row['id'] == LOCAL_STANDARD)

    def action(self, verb, **body):
        self.library.request(self.settings, LOCAL_STANDARD, verb, body)

    def idle(self):
        deadline = time.monotonic() + 5
        while self.library.busy() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.library.busy())

    @staticmethod
    def range_request(request):
        return tuple(map(int, request.get_header('Range').split('=', 1)[1].split('-')))

    def test_fetch_resumes_and_falls_back_to_the_third_source(self):
        self.part.write_bytes(self.payload[:13])
        observed = []

        def serve(request, timeout):
            start, end = self.range_request(request)
            observed.append((request.host, start))
            if request.host != 'mirror.example':
                raise DownloadFailed('Fixture source unavailable.')
            return RangeResponse(self.payload, start, end)

        with patch('fablespool.local_models.build_opener') as opener:
            opener.return_value.open.side_effect = serve
            self.action('download', source='auto')
            self.idle()
        self.assertEqual([host for host, _ in observed],
                         ['hub.example'] * 2 + ['modelscope.example'] * 2 + ['mirror.example'])
        self.assertTrue(all(offset == 13 for _, offset in observed))
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(self.status()['state'], 'ready')
        self.assertFalse(self.part.exists())

    def test_pause_and_resume_preserve_bytes(self):
        entered, released = Event(), Event()
        offsets = []
        self.part.write_bytes(self.payload[:5])

        def serve(request, timeout):
            start, end = self.range_request(request)
            offsets.append(start)
            entered.set()
            released.wait(3)
            return RangeResponse(self.payload, start, end)

        with patch('fablespool.local_models.build_opener') as opener:
            opener.return_value.open.side_effect = serve
            self.action('download', source='modelscope')
            self.assertTrue(entered.wait(3))
            try:
                with self.assertRaisesRegex(ValueError, '尚未完成下载'):
                    self.library.check_queue(self.settings, LOCAL_STANDARD)
                self.action('pause')
            finally:
                released.set()
            self.idle()
            self.assertEqual(self.status()['state'], 'paused')
            self.assertEqual(self.part.read_bytes(), self.payload[:5])
            self.action('download', source='hub')
            self.idle()
        self.assertEqual(offsets, [5, 5])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_bad_hash_leaves_a_model_uninstalled(self):
        with patch('fablespool.local_models.build_opener') as opener:
            opener.return_value.open.side_effect = lambda req, timeout: RangeResponse(
                b'x' * len(self.payload), *self.range_request(req))
            self.action('download', source='hub')
            self.idle()
        self.assertEqual(self.status()['state'], 'failed')
        self.assertFalse(self.target.exists())
        self.assertFalse(self.part.exists())

    def test_repair_keeps_corrupt_file_until_a_verified_replacement_is_ready(self):
        corrupt = b'x' * len(self.payload)
        self.target.write_bytes(corrupt)

        def serve(request, timeout):
            self.assertEqual(self.target.read_bytes(), corrupt)
            return RangeResponse(self.payload, *self.range_request(request))

        with patch('fablespool.local_models.build_opener') as opener:
            opener.return_value.open.side_effect = serve
            self.action('repair', source='hub')
            self.idle()
        self.assertEqual(self.status()['state'], 'ready')
        self.assertEqual(self.target.read_bytes(), self.payload)
        recovered, = self.folder.glob(self.asset.name + '.invalid-*')
        self.assertEqual(recovered.read_bytes(), corrupt)

    def test_delete_is_guarded_by_confirmation_and_queued_tasks(self):
        self.target.write_bytes(self.payload)
        unrelated = self.folder / 'another-model.ckpt'
        unrelated.write_bytes(b'other')
        plan = self.status()
        with self.assertRaisesRegex(ValueError, '重新确认'):
            self.action('delete', confirmation='old-display-token')
        request, images = parse_request(dict(asset_form(), local_model=LOCAL_STANDARD))
        models = self.settings.models('local', 'figurine', local_model=LOCAL_STANDARD)
        job = self.store.create(request, models, images)
        self.assertTrue(self.status()['used'])
        with self.assertRaisesRegex(ValueError, '使用此模型'):
            self.action('delete', confirmation=plan['remove_token'])
        self.store.update(job['id'], 'completed', 'output', {})
        self.action('delete', confirmation=plan['remove_token'])
        self.assertFalse(self.target.exists())
        self.assertEqual(unrelated.read_bytes(), b'other')
        self.assertEqual(self.store.get(job['id'])['status'], 'completed')
