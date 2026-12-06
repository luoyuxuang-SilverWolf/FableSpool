import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fablespool.cloud_settings import CloudSettings, protect
from fablespool.jobs import JobStore
from fablespool.workbench import Workbench
from fablespool.workflow import MESHY_URL, TOKENHUB_URL, TRIPO_URL, Settings


class CloudSettingsTest(unittest.TestCase):
    def test_tripo_probe_reuses_saved_key_and_only_queries_china_balance(self):
        with tempfile.TemporaryDirectory() as temporary:
            cloud = CloudSettings(Path(temporary), Settings({}))
            key = 'test-only-tripo-key'
            public = cloud.save('tripo', {'tripo_key': key})
            self.assertEqual(public['providers']['tripo'], {'tripo_key': True})
            self.assertNotIn(key, json.dumps(cloud.records()))
            record = cloud.record_detail(cloud.records()[0]['id'])
            self.assertEqual(record['values']['tripo_key'], key)
            if os.name == 'nt':
                self.assertNotIn(key.encode(), cloud.path.read_bytes())
                cloud = CloudSettings(Path(temporary), Settings({}))
            with patch('fablespool.workflow.json_api', return_value={'code': 0, 'data': {'balance': 50.25}}) as query:
                status = cloud.probe('tripo', {})
                self.assertEqual(status['status'], 'connected')
                self.assertIn('50.25', status['message'])
                query.assert_called_once_with(TRIPO_URL + '/account/balance', None,
                                              headers={'Authorization': 'Bearer ' + key}, timeout=10)

    def test_meshy_connection_test_reads_balance_and_reuses_saved_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            cloud = CloudSettings(Path(temporary), Settings({}))
            key = 'test-only-meshy-key'
            public = cloud.save('meshy', {'meshy_key': key})
            self.assertEqual(public['providers']['meshy'], {'meshy_key': True})
            self.assertNotIn(key, json.dumps(cloud.records()))
            if os.name == 'nt':
                self.assertNotIn(key.encode(), cloud.path.read_bytes())
                cloud = CloudSettings(Path(temporary), Settings({}))
            with patch('fablespool.workflow.json_api', return_value={'balance': 50}) as query:
                self.assertEqual(cloud.probe('meshy', {})['status'], 'connected')
                query.assert_called_once_with(MESHY_URL + '/balance', None,
                                              headers={'Authorization': 'Bearer ' + key}, timeout=10)

    def test_tokenhub_key_is_encrypted_and_probe_only_reads_models(self):
        with tempfile.TemporaryDirectory() as temporary:
            cloud = CloudSettings(Path(temporary), Settings({}))
            fake_key = 'test-only-tokenhub-key'
            data = cloud.save('tokenhub', {'tokenhub_key': fake_key, 'tokenhub_model': 'hy-3d-3.0',
                                           'tokenhub_face_count': 80000})
            self.assertIs(data['providers']['tokenhub']['tokenhub_key'], True)
            self.assertNotIn(fake_key, json.dumps(cloud.records()))
            record_id = cloud.records()[0]['id']
            self.assertEqual(cloud.record_detail(record_id)['values']['tokenhub_key'], fake_key)
            if os.name == 'nt':
                self.assertNotIn(fake_key.encode(), cloud.path.read_bytes())
            with patch('fablespool.workflow.json_api', return_value={'data': [{'id': 'hy-3d-3.0'}]}) as query:
                self.assertEqual(cloud.probe('tokenhub', {})['status'], 'connected')
                query.assert_called_once_with(TOKENHUB_URL + '/models', None,
                                              headers={'Authorization': 'Bearer ' + fake_key}, timeout=10)

    def test_workbench_saves_snapshots_and_only_reveals_secrets_in_explicit_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = JobStore(temporary)
            base = Settings({})
            cloud = CloudSettings(store.root, base)
            workbench = Workbench(store, base, cloud)

            def request(path, body=None):
                value, _ = workbench.request(path, body)
                return value

            def dashscope(values, path=''):
                return request('/api/cloud-settings' + path, {'provider': 'dashscope', 'values': values})

            endpoint = '/api/cloud-settings'
            history = endpoint + '/history'
            fake_key = 'test-only-key-first-save'
            saved = dashscope({'ali_key': fake_key, 'ali_model': 'qwen-test'})
            self.assertIs(saved['providers']['dashscope']['ali_key'], True)
            self.assertNotIn(fake_key, json.dumps(request(endpoint)))
            self.assertEqual(request('/api/config')['cloud_api']['planning'], 'qwen-test')
            self.assertIsNone(base.ali_key)

            unchanged = dashscope({'ali_key': '', 'ali_model': 'qwen-edited'})
            self.assertIs(unchanged['providers']['dashscope']['ali_key'], True)
            new_key = 'test-only-key-after-rotation'
            dashscope({'ali_key': new_key})
            tencent = {'tencent_id': 'test-only-tencent-id', 'tencent_key': 'test-only-tencent-key',
                       'tencent_region': 'ap-guangzhou', 'tencent_model': '3.0', 'face_count': 100000}
            request(endpoint, {'provider': 'tencent', 'values': tencent})
            records = request(history)
            self.assertEqual([entry['provider'] for entry in records], ['tencent', 'dashscope', 'dashscope', 'dashscope'])
            self.assertTrue(all(entry['saved_at'] and set(entry) == {'id', 'provider', 'saved_at'} for entry in records))
            self.assertNotIn('test-only-', json.dumps(records))

            old = {'id': records[-1]['id']}
            original = request(history + '/detail', old)
            self.assertEqual(original['values'], {'ali_key': fake_key, 'ali_url': base.ali_url, 'ali_model': 'qwen-test'})
            latest_tencent = request(history + '/detail', {'id': records[0]['id']})
            self.assertEqual(latest_tencent['values'], tencent)
            kept_key = request(history + '/detail', {'id': records[2]['id']})
            self.assertEqual(kept_key['values']['ali_key'], fake_key)

            if os.name == 'nt':
                encrypted = cloud.path.read_bytes()
                self.assertNotIn(fake_key.encode(), encrypted)
                self.assertNotIn(new_key.encode(), encrypted)
                self.assertNotIn(tencent['tencent_key'].encode(), encrypted)
                restored = CloudSettings(store.root, base)
                self.assertEqual(restored.effective().ali_key, new_key)
                self.assertEqual(restored.effective().ali_model, 'qwen-edited')
                self.assertEqual(restored.records(), records)
                self.assertEqual(restored.record_detail(old['id']), original)

            with patch('fablespool.cloud_settings.json_api', return_value={'data': [{'id': 'qwen-edited'}]}) as query:
                probe = dashscope({'ali_key': 'test-only-candidate'}, '/test')
            self.assertEqual(probe['status'], 'connected')
            query.assert_called_once_with(base.ali_url + '/models',
                                        headers={'Authorization': 'Bearer test-only-candidate'}, timeout=10)
            self.assertEqual(cloud.effective().ali_key, new_key)
            self.assertEqual(request(history), records)

    @unittest.skipUnless(os.name == 'nt', 'The stored configuration uses Windows DPAPI')
    def test_existing_encrypted_configuration_appears_in_history_without_inventing_save_times(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base = Settings({})
            legacy = {'ali_key': 'test-only-existing-ali-key', 'tencent_id': 'test-only-existing-id',
                      'tencent_key': 'test-only-existing-tencent-key', 'tencent_region': 'ap-guangzhou'}
            (root / 'cloud-settings.dpapi').write_bytes(protect(json.dumps(legacy).encode(), encrypt=True))
            cloud = CloudSettings(root, base)
            self.assertFalse(cloud.load_error)
            records = cloud.records()
            self.assertEqual([(entry['provider'], entry['saved_at']) for entry in records],
                             [('dashscope', None), ('tencent', None)])
            self.assertEqual(cloud.record_detail(records[0]['id'])['values']['ali_key'], legacy['ali_key'])
            self.assertEqual(cloud.record_detail(records[1]['id'])['values']['tencent_key'], legacy['tencent_key'])
            cloud.save('dashscope', {'ali_model': 'qwen-test'})
            self.assertEqual(CloudSettings(root, base).records()[1:], records)

    def test_rejects_untrusted_dashscope_endpoint_before_contacting_it(self):
        cloud = CloudSettings(Path('.'), Settings({}))
        with patch('fablespool.cloud_settings.json_api') as query:
            for url in ('http://dashscope.aliyuncs.com/compatible-mode/v1',
                        'https://dashscope.aliyuncs.com.example.test/compatible-mode/v1',
                        'https://external.example@dashscope.aliyuncs.com/compatible-mode/v1'):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    cloud.probe('dashscope', {'ali_key': 'test-only-key', 'ali_url': url})
            query.assert_not_called()
