"""Regression cases for foreground promotion and unavailable local galleries."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import check_engine as engine, configuration


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runtime = engine.VerificationRuntime()
        self.addCleanup(self.runtime.close)
        self.opts = dict(verify_mode='parallel', verify_cores=min(2, len(engine.allowed_cpus())),
                         verify_io_threads=2, verify_prefetch_mib=1, verify_level='full')
        self.jobs = []
        for page in range(9):
            path = self.root / ('%d.bmp' % page)
            Image.new('RGB', (240, 240), (page, 50, 70)).save(path)
            self.jobs.append((path, dict(bytes=path.stat().st_size)))

    def session(self):
        session = engine.VerificationSession(self.opts, runtime=self.runtime)
        self.addCleanup(session.close)
        session.background = True
        return session

    def test_promotion_does_not_keep_fixed_barriers(self):
        a = self.session()
        calls = []
        run = a._run_jobs
        def promote(jobs, error):
            calls.append(len(jobs))
            a.background = False
            run(jobs, error)
        with patch.object(a, '_run_jobs', promote):
            a.check_many(self.jobs)
        self.assertEqual(calls, [9])
        self.assertEqual(a.stats['checked'], 9)

    @unittest.skipIf(len(engine.allowed_cpus()) < 2, 'needs two CPUs')
    def test_second_gallery_finishes_during_blocked_promoted_reader(self):
        a, b = self.session(), self.session()
        blocked, release = Event(), Event()
        read = a._reader
        def hold(job, budget):
            blocked.set()
            release.wait(12)
            return read(job, budget)
        with ThreadPoolExecutor(2) as pool, patch.object(a, '_reader', hold):
            first = pool.submit(a.check_many, self.jobs[:1])
            try:
                self.assertTrue(blocked.wait(4))
                a.background = False
                second = pool.submit(b.check_many, self.jobs[1:])
                second.result(timeout=5)
                self.assertFalse(first.done())
                self.assertEqual(b.stats['checked'], 8)
                a.request_cancel()
            finally:
                release.set()
            with self.assertRaises(InterruptedError):
                first.result(timeout=5)
        self.assertEqual(self.runtime.created, 1)
        self.assertEqual(self.runtime.scheduler.budget.used, 0)
        self.assertLessEqual(self.runtime.scheduler.budget.peak, 1048576)
        self.assertEqual(b.inspect(self.jobs[0][0])['format'], 'BMP')
        self.assertEqual(self.runtime.created, 1)

    def test_memory_guard_recovers_and_frames_are_visible(self):
        from xeHentai import verify_scheduler
        a = self.session()
        with patch.object(verify_scheduler, 'low_memory', return_value=True):
            a.check_many(self.jobs[:4])
        self.assertTrue(self.runtime.scheduler.pressure)
        self.assertEqual(a.stats['reader_peak'], 1)
        self.runtime.scheduler.next_sample = 0
        with patch.object(verify_scheduler, 'low_memory', return_value=False):
            a.check_many(self.jobs[4:])
        self.assertFalse(self.runtime.scheduler.pressure)
        self.assertEqual(a.stats['frames_checked'], 9)
        self.assertIn('9 帧', a.resource_text(a.progress_snapshot()))
        self.assertEqual(self.runtime.scheduler.budget.used, 0)

    def test_share_measures_running_slots_not_number_of_finished_images(self):
        from xeHentai.verify_scheduler import Lane, Scheduler
        options = dict(self.session().options, cores=32)
        scheduler = Scheduler(options, None, engine._ReadBudget(1024))
        self.addCleanup(scheduler.close)
        a, b = self.session(), self.session()
        first, second = [Lane(s, {}, None, i+1) for i, s in enumerate([a,b])]
        scheduler.lanes.extend([first, second])
        a.background = False
        first.submitted, second.submitted = 27, 4
        for _ in range(12):
            self.assertIs(scheduler._choose(scheduler.lanes, 'cpu'), second)
        second.submitted += 1
        self.assertIs(scheduler._choose(scheduler.lanes, 'cpu'), first)
        self.assertIs(scheduler._choose([second], 'cpu'), second)

    def test_periodic_checkpoint_is_recoverable_until_clean_close(self):
        import json
        a = self.session()
        a.cache_path = self.root/'cache.json'
        a.resume_enabled = True
        a.checkpoint_interval = 0
        captured = []
        save = a.flush_cache
        def capture(**kwargs):
            save(**kwargs)
            captured.append(json.loads(a.cache_path.read_text('utf8')))
        with patch.object(a, 'flush_cache', capture):
            a.check_many(self.jobs)
        self.assertTrue(any(doc.get('interrupted', {}).get('files') for doc in captured))
        a.close()
        self.assertNotIn('interrupted', json.loads(a.cache_path.read_text('utf8')))

    def test_cli_and_task_settings_round_trip(self):
        from xeHentai.cli import parse_opt
        from xeHentai.core import xeHentai
        flags = dict(verify_scheduler='legacy', verify_background_share_percent=30,
                     verify_memory_pressure_guard=False, verify_workload_aware=False,
                     show_verification_resources=False, show_animation_progress=False,
                     unavailable_gallery_local_policy='check')
        argv = ['xeH.py', '--check-only']
        for key, value in flags.items():
            argv.extend(['--'+key.replace('_','-'), str(value)])
        with patch('sys.argv', argv):
            actual = vars(parse_opt())
        with patch.object(xeHentai, 'load_session', return_value=None):
            core = xeHentai()
        core.cfg.update(actual)
        _, guid = core.add_task('https://e-hentai.org/g/9000051/abcdef1234/')
        for key, value in flags.items():
            self.assertEqual(core._all_tasks[guid].config[key], value)
        self.assertEqual(engine.settings(actual)['scheduler'], 'legacy')

    def test_offline_policy_and_scheduler_are_validated(self):
        for key, value in [('unavailable_gallery_local_policy', 'complete'),
                           ('verify_scheduler', 'threads'), ('verify_background_share_percent', 101)]:
            with self.assertRaises(ValueError):
                configuration.validate(configuration.resolve({key: value}))
