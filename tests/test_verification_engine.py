import ctypes
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import check_engine as engine, integrity, verification

_real_job = engine._job


def fatal_job(job):
    if Path(job[0]).name == 'crash.png':
        os._exit(7)
    return _real_job(job)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cache = self.root / 'cache.json'

    def tearDown(self):
        self.temp.cleanup()

    def image(self, name='image.png', color='red'):
        path = self.root / name
        Image.new('RGB', (40, 30), color).save(path)
        return path

    def test_one_deep_check_per_file_per_round(self):
        path = self.image()
        with engine.VerificationSession() as session:
            first = session.inspect(path)
            for _ in range(5): self.assertEqual(session.inspect(path)['sha256'], first['sha256'])
            self.assertEqual(session.stats['checked'], 1)
        with engine.VerificationSession() as new_round:
            new_round.inspect(path)
            self.assertEqual(new_round.stats['checked'], 1)

    def test_hash_uses_trusted_baseline_without_decoder(self):
        path = self.image(); baseline = integrity.inspect_image(path)
        with engine.VerificationSession({'verify_level':'hash'}) as session, \
             patch.object(engine, 'inspect_image', side_effect=AssertionError('decoder called')):
            self.assertEqual(session.inspect(path, baseline)['sha256'], baseline['sha256'])
            self.assertEqual(session.stats['decode'],0)
        data = path.read_bytes(); path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with engine.VerificationSession({'verify_level':'hash'}) as session:
            with self.assertRaises(ValueError): session.inspect(path, baseline)

    def test_hash_without_baseline_falls_back_to_full(self):
        path = self.image()
        with engine.VerificationSession({'verify_level':'hash'}) as session:
            info = session.inspect(path)
            self.assertEqual(info['validation']['level'], 'full')

    def test_quick_requires_prior_full_signature(self):
        path = self.image(); baseline = integrity.inspect_image(path)
        with engine.VerificationSession({'verify_level':'quick'}, self.cache) as session:
            session.inspect(path, baseline)
            self.assertEqual(session.stats['checked'], 1)
        with engine.VerificationSession({'verify_level':'quick'}, self.cache) as session, \
             patch.object(engine, 'inspect_image', side_effect=AssertionError('decoder called')):
            session.inspect(path, baseline)
            self.assertEqual(session.stats['quick_reused'], 1)
        path.write_bytes(b'bad')
        with engine.VerificationSession({'verify_level':'quick'}, self.cache) as session:
            with self.assertRaises(ValueError): session.inspect(path, baseline)

    def test_file_change_invalidates_same_round_cache(self):
        path = self.image()
        with engine.VerificationSession() as session:
            first = session.inspect(path)['sha256']
            self.image(color='blue')
            self.assertNotEqual(session.inspect(path)['sha256'], first)
            self.assertEqual(session.stats['checked'], 2)

    def test_change_during_decode_is_retried(self):
        path = self.image(); calls = [0]
        def changed(data, **kwargs):
            info = integrity.inspect_image(data, **kwargs)
            calls[0] += 1
            if calls[0] == 1: self.image(color='blue')
            return info
        with patch.object(engine, 'inspect_image', side_effect=changed):
            info = _real_job((str(path),None,{},'full'))['info']
        self.assertEqual(calls[0], 2)
        self.assertEqual(info['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_parallel_matches_serial_with_corrupt_file(self):
        paths = [self.image('a.png'), self.image('b.webp'), self.image('c.jpg')]
        bad = self.root/'bad.png'; bad.write_bytes(b''); paths.append(bad)
        snapshots = []
        for mode in ('serial', 'parallel'):
            cores = min(2, len(engine.allowed_cpus())) if mode == 'parallel' else 1
            with engine.VerificationSession({'verify_mode':mode, 'verify_cores':cores}) as session:
                session.check_many([(p,None) for p in paths])
                result = {}
                for path in paths:
                    try: result[path.name] = session.inspect(path)['sha256']
                    except ValueError: result[path.name] = 'invalid'
                self.assertTrue(set(session.summary()['observed_cpus']).issubset(session.options['cpus']))
                snapshots.append(result)
        self.assertEqual(snapshots[0], snapshots[1])

    def test_core_settings_reject_invalid_combinations(self):
        for options in ({'verify_mode':'serial','verify_cores':2},
                        {'verify_mode':'parallel','verify_cores':len(engine.allowed_cpus())+1},
                        {'verify_mode':'parallel','verify_cores':2,'verify_cpu_list':'0,0'}):
            with self.assertRaises(ValueError): engine.settings(options)

    def test_parent_affinity_is_unchanged_by_serial_worker(self):
        cpu = engine.allowed_cpus()[-1]
        if os.name == 'nt':
            from ctypes import wintypes
            class Group(ctypes.Structure):
                _fields_ = [('mask',ctypes.c_size_t),('group',wintypes.WORD),('reserved',wintypes.WORD*3)]
            kernel=ctypes.WinDLL('kernel32');kernel.GetCurrentThread.restype=wintypes.HANDLE
            kernel.GetThreadGroupAffinity.argtypes=[wintypes.HANDLE,ctypes.POINTER(Group)]
            def current():
                value=Group();self.assertTrue(kernel.GetThreadGroupAffinity(kernel.GetCurrentThread(),ctypes.byref(value)))
                return value.mask
            before=current()
            with engine.VerificationSession({'verify_cpu_list':str(cpu)}) as session:
                session.inspect(self.image())
                self.assertEqual(session.summary()['observed_cpus'],[cpu])
            self.assertEqual(current(),before)
        elif hasattr(os,'sched_getaffinity'):
            before=os.sched_getaffinity(0)
            with engine.VerificationSession({'verify_cpu_list':str(cpu)}) as session:
                session.inspect(self.image())
                self.assertEqual(session.summary()['observed_cpus'],[cpu])
            self.assertEqual(os.sched_getaffinity(0),before)

    def test_report_writer_never_opens_images(self):
        self.image()
        integrity.atomic_json(self.root/'check_report.json',['broken',None,{}])
        with patch.object(verification,'inspect_image',side_effect=AssertionError('image opened')), \
             patch.object(integrity,'inspect_image',side_effect=AssertionError('image opened')):
            rows=verification.write_report(self.root,[{'gid':'1','status':'passed'}],merge=True)
            self.assertEqual(rows,[{'gid':'1','status':'passed'}])

    def test_final_only_checks_once_and_originals_are_explicit(self):
        folder=self.root/'gallery';folder.mkdir()
        final=folder/'000001.png';Image.new('RGB',(20,20)).save(final)
        original=folder/'backup.source';original.write_bytes(final.read_bytes())
        baseline=integrity.inspect_image(final)
        item=dict(baseline,file=final.name,original=original.name,
                  original_sha256=baseline['sha256'],original_info=baseline)
        integrity.atomic_json(folder/integrity.MANIFEST,dict(gid='1',total=1,pages={'1':item}))
        for originals,expected in ((False,1),(True,2)):
            rows=verification.check_directory(self.root,{'verify_originals':originals})
            timing=json.loads((self.root/'check_timing.json').read_text())
            self.assertEqual(timing['checked'],expected)
            self.assertEqual(rows[0]['status'],'passed')
        original.write_bytes(b'broken backup')
        rows=verification.check_directory(self.root,{'verify_originals':True})
        self.assertEqual(rows[0]['status'],'warning')
        self.assertEqual(integrity.inspect_image(final)['sha256'],baseline['sha256'])

    def test_optional_cache_write_failure_does_not_fail_valid_images(self):
        path=self.image()
        session=engine.VerificationSession(cache_path=self.cache)
        session.inspect(path)
        with patch.object(engine,'atomic_json',side_effect=PermissionError('cache locked')):
            session.close()
        self.assertIsNone(session._pool)
        self.assertIn('cache_write_error',session.stats)

    def test_corrupt_history_falls_back_to_full(self):
        path=self.image()
        key=json.dumps([os.path.normcase(os.path.abspath(path)),None],ensure_ascii=False)
        malformed=json.dumps(dict(version=2,files={key:dict(integrity.inspect_image(path),validation='broken')},
            interrupted=dict(level='quick',originals=False,files=None)))
        for content in ('[]','null','{"version":2,"files":[]}','not JSON',malformed):
            self.cache.write_text(content)
            with engine.VerificationSession({'verify_level':'quick'},self.cache,resume=True) as session:
                session.inspect(path)
                self.assertEqual(session.stats['checked'],1)

    def test_graceful_interrupt_resumes_completed_files(self):
        paths=[self.image('%d.png'%n) for n in range(5)]
        with engine.VerificationSession(cache_path=self.cache,resume=True) as session:
            accept=session._accept
            def interrupt(key,result):
                accept(key,result);session.request_cancel()
            session._accept=interrupt
            with self.assertRaises(InterruptedError): session.check_many([(p,None) for p in paths])
            completed=session.stats['checked']
        with engine.VerificationSession(cache_path=self.cache,resume=True) as session:
            session.check_many([(p,None) for p in paths])
            self.assertEqual(session.stats['resumed'],completed)
            self.assertEqual(session.stats['checked'],len(paths)-completed)
        self.assertNotIn('interrupted',json.loads(self.cache.read_text()))

    def test_parallel_cancel_stops_pool(self):
        paths=[self.image('%d.png'%n) for n in range(24)]
        with engine.VerificationSession({'verify_mode':'parallel','verify_cores':min(2,len(engine.allowed_cpus()))},self.cache,resume=True) as session:
            accept=session._accept
            def interrupt(key,result):
                accept(key,result);session.request_cancel()
            session._accept=interrupt
            with self.assertRaises(InterruptedError): session.check_many([(p,None) for p in paths])
            self.assertIsNone(session._pool)
            self.assertGreater(session.stats['checked'],0)
            self.assertLess(session.stats['checked'],len(paths))

    def test_worker_crash_is_not_success(self):
        paths=[self.image('crash.png'),self.image('good.png')]
        with engine.VerificationSession({'verify_mode':'parallel','verify_cores':min(2,len(engine.allowed_cpus()))}) as session, \
             patch.object(engine,'_job',fatal_job):
            session.check_many([(p,None) for p in paths])
            with self.assertRaises(ValueError):session.inspect(paths[0])
            self.assertGreater(session.stats['errors'],0)


if __name__ == '__main__': unittest.main()
