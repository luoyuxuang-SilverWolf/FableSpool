import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fablespool.artifacts import GLB_NAME, required_outputs
from fablespool.jobs import JobStore
from fablespool.model_catalog import LOCAL_TURBO
from fablespool.precision import SEEDS, generate
from fablespool.recipes import INCOMPATIBLE
from fablespool.workbench import RouteError, Workbench
from fablespool.workflow import Settings


class PrecisionTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.store = JobStore(root / 'workspace')
        self.settings = Settings({}, root)
        self.workbench = Workbench(self.store, self.settings)
        self.request = {'title': 'Precision', 'mode': 'local', 'kind': 'figurine', 'pipeline': 'asset',
                        'quality_preset': 'precision', 'delivery': 'print', 'source_views': {'front': 'refs/front.png'}}

    def make_job(self):
        return self.store.create(self.request, self.settings.models('local', 'figurine', local_model=LOCAL_TURBO),
                                 {'front': ('png', b'reference image')})

    def test_old_unfinished_jobs_remain_visible_with_incompatibility_and_are_never_claimed(self):
        job = self.make_job()
        identifier = job['id']
        with self.store.connection() as db:
            db.execute('UPDATE jobs SET request=? WHERE id=?', (json.dumps(self.request), identifier))
        recovered = self.workbench.request('/api/jobs/' + identifier)[0]
        self.assertEqual(recovered['compatibility_error'], INCOMPATIBLE)
        self.assertEqual(recovered['workflow'], [])
        self.assertFalse(recovered['bundle_available'])
        self.assertIsNone(self.store.claim())
        with self.assertRaisesRegex(RouteError, INCOMPATIBLE):
            self.workbench.request('/api/jobs/' + identifier + '/retry', {})
        live = self.workbench.request('/api/jobs/' + identifier + '/live')[0]
        self.assertEqual(live['status'], 'incompatible')
        self.assertEqual(live['events'], [])

    def test_progress_uses_eight_stages_and_print_uses_its_own_artifacts(self):
        job = self.make_job()
        self.store.update(job['id'], 'running', 'geometry', {'stage_results': {'plan': {}, 'references': {}}})
        live = self.workbench.request('/api/jobs/' + job['id'] + '/live')[0]
        self.assertEqual(live['percentage'], 25)
        self.assertEqual([row['id'] for row in live['workflow']],
                         ['plan', 'references', 'geometry', 'refine', 'repair', 'review', 'prepare', 'output'])
        self.assertIn('preview.glb', required_outputs(job['request']))
        self.assertNotIn('texture.png', required_outputs(job['request']))

    def test_candidates_keep_the_best_mesh_and_reuse_a_committed_selection(self):
        job = self.make_job()
        run = self.store.directory(job['id'])
        (run / '.pipeline' / 'candidates').mkdir(parents=True)

        def create(settings, job, directory, prepared, persist, key, seed, resolution, stage, progress):
            index = SEEDS.index(seed)
            content = b'glTF\x02\x00\x00\x00\x14\x00\x00\x00' + bytes([index]) * 8
            path = directory / '.pipeline' / 'candidates' / (key + '.glb')
            path.write_bytes(content)
            score = {'score': [.7, .9, .8][index], 'mean_iou': [.7, .9, .8][index], 'components': 1}
            job['details'].setdefault('precision_candidates', {})[key] = {'seed': seed, 'evaluation': score}
            return path, score

        with patch('fablespool.precision.candidate', side_effect=create) as create_mock, \
                patch('fablespool.precision.production_stage'):
            prepared = {'views': {'front': {}}}
            first = generate(self.settings, job, run, prepared, lambda: None)
            second = generate(self.settings, job, run, prepared, lambda: None)
        self.assertEqual(first, second)
        self.assertEqual(first['selected'], 'base-2')
        self.assertEqual(create_mock.call_count, 3)
        self.assertEqual((run / GLB_NAME).read_bytes()[-1], 1)
        self.assertEqual(list((run / '.pipeline' / 'candidates').glob('*.glb')), [])
