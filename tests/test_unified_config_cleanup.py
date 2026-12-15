"""Behavioral acceptance for configuration, bounded records and portable cleanup."""
from tests.manifest_test_support import read_manifest_json
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from xeHentai import configuration as cfg, integrity, gallery_cleanup as gc, run_history as rh, verification
from xeHentai.check_engine import VerificationSession

REPO=Path(__file__).resolve().parents[1]
class Log:
    def __init__(self):self.messages=[]
    def info(self,*args):self.messages.append(args)
    warning=info

class UnifiedConfigurationTests(unittest.TestCase):
    def test_default_grouped_legacy_paths_types_and_unknown_fields(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);file=root/'config.py'
            file.write_text("CONFIG={'paths':{'download_dir':'data'},'verification':{'prefetch_mib':2048},'logging':{'keep_recent_runs':10}}")
            options,origins,selected=cfg.load(file)
            self.assertEqual(options['dir'],str(root/'data'));self.assertEqual(options['verify_prefetch_mib'],2048)
            self.assertEqual(origins['verify_prefetch_mib'],str(file));self.assertEqual(origins['verify_level'],'project-default')
            file.write_text('verify_prefetch_mib=1024\nmake_archive=False')
            self.assertEqual(cfg.load(file)[0]['verify_prefetch_mib'],1024)
            for text in ("CONFIG={'logging':{'keep_recent_rnus':10}}","CONFIG={'cleanup':{'after_success':'False'}}","CONFIG={'verification':{'cores':0}}"):
                file.write_text(text)
                if 'cores' in text:
                    from xeHentai.check_engine import settings
                    with self.assertRaises(ValueError):settings(cfg.load(file)[0])
                else:
                    with self.assertRaises(ValueError):cfg.load(file)

    def test_cli_override_replaces_proxy_and_does_not_read_cookie_or_urls(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);file=root/'config.py'
            file.write_text("CONFIG="+repr(dict(paths=dict(dir='data',runtime_dir='records',cookie_file='missing-cookie',urls_file='missing-urls'),verification=dict(verify_prefetch_mib=2048),network=dict(proxy=['http://secret:password@old:1234']))))
            result=subprocess.run([sys.executable,str(REPO/'xeH.py'),'--config',str(file),'--show-config','--verify-prefetch-mib','1024','--proxy','http://new:55'],capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),cwd=root,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            payload=json.loads(result.stdout);self.assertEqual(payload['config']['verification']['verify_prefetch_mib'],1024)
            self.assertEqual(payload['config']['network']['proxy'],['http://new:55'])
            self.assertEqual(payload['sources']['verify_prefetch_mib'],'command-line')
            self.assertFalse((root/'records').exists());self.assertFalse((root/'data').exists())
            result=subprocess.run([sys.executable,str(REPO/'xeH.py'),'--config',str(file),'--show-config'],capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),cwd=root,timeout=15)
            self.assertNotIn('secret:password',result.stdout)

    def test_help_ignores_broken_user_config_without_writes(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);file=root/'config.py';file.write_text('invalid syntax here')
            result=subprocess.run([sys.executable,str(REPO/'xeH.py'),'--config',str(file),'--help'],capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),cwd=root,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(list(root.iterdir()),[file])

class RunHistoryTests(unittest.TestCase):
    def options(self,root):return dict(cfg.defaults(),runtime_dir=str(root/'runtime'),config_file=None)

    def test_ten_ended_runs_active_protection_and_owned_only(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);options=self.options(root)
            active=rh.Run(copy.deepcopy(options),'download')
            for n in range(13):
                run=rh.Run(copy.deepcopy(options),'check');(run.path/'work').mkdir();(run.path/'work'/'temporary').write_text('temporary');run.finish()
            runs=list((root/'runtime'/'runs').glob('run-*'))
            self.assertEqual(len(runs),11);self.assertTrue(active.path.exists())
            unknown=root/'runtime'/'runs'/'user-data';unknown.mkdir();(unknown/'precious').write_text('keep')
            forged=root/'runtime'/'runs'/'run-20000101T000000000000Z-000000000000';forged.mkdir();(forged/'run.json').write_text(json.dumps(dict(format=rh.FORMAT)))
            active.finish();self.assertEqual(len([p for p in (root/'runtime'/'runs').glob('run-*') if rh._owned(p,p.parent)]),10)
            self.assertTrue(active.path.exists());self.assertTrue(unknown.exists());self.assertTrue(forged.exists());self.assertFalse(any(p.name=='work' for p in (root/'runtime'/'runs').rglob('*')))

    def test_launcher_one_group_snapshot_freezes_preferences_and_work_is_ephemeral(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);options=self.options(root);options.update(urls_file=str(root/'urls'),cookie_file=str(root/'cookie'),proxy=['http://name:pass@host:8'])
            bridge=root/'bridge.env';directory=rh.prepare_launcher(options,bridge)
            snapshot,origins,file=rh.load_snapshot(directory);self.assertEqual(snapshot['verify_prefetch_mib'],512)
            self.assertNotIn('name:pass',(directory/'configuration.json').read_text(encoding='utf-8'))
            self.assertNotIn('name:pass',bridge.read_text(encoding='utf-8'))
            for n in range(3):
                joined=dict(snapshot,run_directory=str(directory));run=rh.Run(joined);self.assertTrue(run.joined);run.finish()
            self.assertEqual(len(list(directory.parent.glob('run-*'))),1)
            rh.finish_launcher(options,directory,1);self.assertFalse((directory/'work').exists())
            self.assertEqual(json.loads((directory/'run.json').read_text(encoding='utf-8'))['status'],'failed')

    def test_cli_joins_and_finishes_pre_upgrade_snapshot(self):
        # A BAT can keep running across an upgrade. Its last Python process sees new defaults.
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            profile = root / 'config.py'
            profile.write_text("CONFIG={'paths':{'runtime_dir':'records','urls_file':'urls','cookie_file':'cookie'},"
                               "'logging':{'log_console_details':True,'live_download_status':False}}", encoding='utf-8')

            def cli(*args):
                return subprocess.run([sys.executable, str(REPO/'xeH.py'), *map(str,args)], cwd=root,
                                      env=dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8'),
                                      capture_output=True, text=True, encoding='utf-8', timeout=15)

            prepared = cli('--config', profile, '--prepare-launcher', root/'bridge.env')
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            directory, = (root/'records'/'runs').glob('run-*')
            path = directory/'work'/'effective_config.json'
            snap = json.loads(path.read_text(encoding='utf-8'))
            self.assertIs(rh.load_snapshot(directory)[0]['live_download_status'], False)
            snap['values'].pop('live_download_status')
            snap['origins'].pop('live_download_status')
            integrity.atomic_json(path, snap)
            before = path.read_bytes()
            profile.write_text("raise AssertionError('must not reload a changed profile')", encoding='utf-8')
            joined = cli('--run-directory', directory, '--show-config')
            self.assertEqual(joined.returncode, 0, joined.stderr[-250:])
            effective = json.loads(joined.stdout)
            self.assertIs(effective['config']['logging']['live_download_status'], True)
            self.assertIs(effective['config']['logging']['log_console_details'], True)
            self.assertEqual(effective['sources']['live_download_status'], 'project-default')
            self.assertEqual(path.read_bytes(), before)
            integrity.atomic_json(directory/'check_report.json', [dict(status='failed', gid='42', error='offline fixture')])
            finished = cli('--finish-launcher', directory, '--run-exit-code', '1')
            self.assertEqual(finished.returncode, 0, finished.stderr[-250:])
            self.assertNotIn('usage:', finished.stderr)
            self.assertFalse(path.parent.exists())
            self.assertEqual(json.loads((directory/'run.json').read_text(encoding='utf-8'))['status'], 'failed')
            result = json.loads((directory/'outcome_summary.json').read_text(encoding='utf-8'))
            self.assertEqual([row['gid'] for row in result['problems']], ['42'])

    def test_explicit_invalid_snapshot_switch_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            options = dict(self.options(root), urls_file=str(root/'urls'), cookie_file=str(root/'cookie'))
            directory = rh.prepare_launcher(options, root/'bridge.env')
            path = directory/'work'/'effective_config.json'
            snap = json.loads(path.read_text(encoding='utf-8'))
            for bad in (None, 'False', 1):
                snap['values']['live_download_status'] = bad
                integrity.atomic_json(path, snap)
                with self.assertRaisesRegex(ValueError, 'live_download_status must be True or False'):
                    rh.load_snapshot(directory)

    def test_stale_owner_releases_temporary_work(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);options=self.options(root);run=rh.Run(dict(options));run.finish()
            meta=json.loads((run.path/'run.json').read_text(encoding='utf-8'));meta.update(status='running',owner_pid=99999999,owner_token=0)
            integrity.atomic_json(run.path/'run.json',meta);(run.path/'work').mkdir();(run.path/'work'/'secret').write_text('temporary')
            rh.prune(options);self.assertEqual(json.loads((run.path/'run.json').read_text(encoding='utf-8'))['status'],'aborted');self.assertFalse((run.path/'work').exists())

class GalleryCleanupTests(unittest.TestCase):
    def fixture(self,root,total=3,converted=False):
        folder=root/'gallery';folder.mkdir();pages={};hashes={}
        (folder/'.partials').mkdir();(folder/'.originals').mkdir()
        for n in range(1,total+1):
            source=folder/'.originals'/('%06d.source'%n)
            Image.new('RGB',(24,27),(n*35,50,80)).save(source,format='PNG')
            partial=folder/'.partials'/('%06d.part'%n);partial.write_bytes(source.read_bytes())
            target=folder/('%06d.jpg'%n if converted else '%06d.png'%n)
            if converted:
                with Image.open(source) as image:image.save(target,format='JPEG')
            else:target.write_bytes(source.read_bytes())
            info=integrity.inspect_image(target);original=integrity.inspect_image(source)
            pages[str(n)]=dict(info,file=target.name,source_name='source%d.png'%n,original=str(source.relative_to(folder)),original_info=original,original_sha256=original['sha256'],conversion=dict(target='jpg' if converted else 'original',quality=95))
            hashes[target.name]=info['sha256']
        data=dict(gid='123',total=total,pages=pages,complete=True,title='fixture')
        integrity.atomic_json(folder/integrity.MANIFEST,data)
        return folder,data,hashes

    def options(self,root,**kw):return dict(cfg.defaults(),cleanup_temp_after_success=True,dir=str(root),**kw)

    def check(self,folder,data,options,dry=False,session=None):
        if session is not None:
            good,errors=integrity.verify_manifest(folder,data,session);return gc.clean(folder,data,good,options,session,Log(),dry)
        with VerificationSession(options,folder/'.xeh-check-cache.json',resume=True) as session:
            good,errors=integrity.verify_manifest(folder,data,session);return gc.clean(folder,data,good,options,session,Log(),dry)

    def test_dry_then_cleanup_is_byte_preserving_portable_and_idempotent(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root)
            before={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob('*') if p.is_file()}
            with VerificationSession(opts) as session:preview=self.check(folder,data,opts,True,session)
            self.assertEqual(preview['files'],6)
            self.assertEqual(before,{str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob('*') if p.is_file()})
            result=self.check(folder,data,opts);self.assertEqual(result['removed_files'],6)
            self.assertFalse((folder/'.partials').exists());self.assertFalse((folder/'.originals').exists());self.assertFalse((folder/'.xeh-check-cache.json').exists())
            for key,item in data['pages'].items():
                self.assertEqual(item['original'],item['file']);self.assertEqual(item['original_retention'],'same-as-final')
                self.assertEqual(hashlib.sha256((folder/item['file']).read_bytes()).hexdigest(),hashes[item['file']])
            self.assertEqual(self.check(folder,data,opts)['removed_files'],0)
            archive=integrity.archive_gallery(folder,data)
            import zipfile
            with zipfile.ZipFile(archive) as z:self.assertEqual(len(z.namelist()),len(set(z.namelist())))
            self.assertEqual(integrity.check_zip(Path(archive))['status'],'passed')
            moved=root/'relocated';folder.rename(moved)
            with VerificationSession(opts) as session:
                good,errors=integrity.verify_manifest(moved,data,session);self.assertFalse(errors);self.assertEqual(len(good),3)

    def test_converted_sources_retained_or_explicitly_discarded(self):
        for policy in ('converted-only','always','never'):
            with self.subTest(policy=policy),tempfile.TemporaryDirectory() as value:
                root=Path(value);folder,data,hashes=self.fixture(root,converted=True);opts=self.options(root,original_backup_policy=policy)
                result=self.check(folder,data,opts);self.assertEqual(result['removed_files'],6 if policy=='never' else 3)
                self.assertEqual((folder/'.originals').exists(),policy!='never')
                self.assertFalse((folder/'.partials').exists())
                if policy=='never':self.assertTrue(all(item['original'] is None for item in data['pages'].values()))

    def test_corrupt_empty_unowned_and_changed_copies_are_preserved(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root)
            (folder/data['pages']['1']['file']).write_bytes(b'')
            (folder/data['pages']['2']['file']).write_bytes(b'garbled-image')
            (folder/'.partials/000003.part').write_bytes(b'unexpected-change')
            (folder/'.originals/precious.txt').write_text('user file')
            result=self.check(folder,data,opts)
            self.assertTrue((folder/'.originals/000001.source').exists());self.assertTrue((folder/'.originals/000002.source').exists())
            self.assertTrue((folder/'.partials/000003.part').exists());self.assertTrue((folder/'.originals/precious.txt').exists())
            self.assertEqual(result['status'],'warning');self.assertTrue(result['warnings'])

    def test_cancel_after_first_delete_then_reload_revalidate_resume(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root);real=Path.unlink;deleted=[]
            def cancel(path,*a,**kw):
                if path.suffix in ('.source','.part'):
                    if deleted:raise KeyboardInterrupt()
                    deleted.append(str(path))
                return real(path,*a,**kw)
            with self.assertRaises(KeyboardInterrupt),patch.object(Path,'unlink',cancel):self.check(folder,data,opts)
            data=read_manifest_json(folder/integrity.MANIFEST);self.assertTrue(data['cleanup']['pending'])
            # A formerly good page becoming bad must protect its pending originals on restart.
            (folder/data['pages']['2']['file']).write_bytes(b'')
            result=self.check(folder,data,opts)
            self.assertTrue((folder/'.originals/000002.source').exists());self.assertTrue(result['pending'])
            (folder/data['pages']['2']['file']).write_bytes((folder/'.originals/000002.source').read_bytes())
            data=read_manifest_json(folder/integrity.MANIFEST);result=self.check(folder,data,opts)
            self.assertFalse(result['pending']);self.assertFalse((folder/'.originals').exists());self.assertFalse((folder/'.partials').exists())
            for name,digest in hashes.items():self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),digest)

    def test_partial_range_and_unknown_stage_are_not_removed(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root,download_range=[(1,1)])
            unknown=folder/'.convert-old';unknown.mkdir();(unknown/'precious').write_text('user')
            result=self.check(folder,data,opts)
            self.assertTrue((folder/'.partials/000002.part').exists());self.assertTrue((unknown/'precious').exists())
            self.assertEqual(result['removed_files'],2);self.assertEqual(result['status'],'warning')

    def test_owned_crash_conversion_stage_removed_only_for_valid_pages(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root)
            stage=folder/'.convert-crash';stage.mkdir();(stage/'000001.png.tmp').write_bytes(b'partial conversion')
            integrity.atomic_json(stage/'.xeh-stage.json',dict(format='xeHentai-stage-v1',pages=['1'],files=['000001.png','000001.png.tmp']))
            self.check(folder,data,opts);self.assertFalse(stage.exists())

    def test_cleanup_forces_full_even_when_hash_requested_and_skips_name_journal(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root,verify_level='hash')
            rows=gc.cleanup_existing(root,opts,Log());self.assertEqual(rows[0]['verification']['level'],'full')
            (folder/'.xeh-name-migration.json').write_text('{}')
            rows=gc.cleanup_existing(root,opts,Log());self.assertEqual(rows[0]['status'],'deferred')

    def test_managed_check_does_not_leave_root_reports_or_success_cache(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root)
            opts['runtime_dir']=str(root/'runtime');run=rh.Run(opts,'check')
            rows=verification.check_directory(root,opts)
            self.assertEqual(rows[0]['status'],'passed');self.assertTrue((run.path/'check_report.json').exists())
            self.assertFalse((root/'check_report.json').exists());self.assertFalse((root/'.xeh-check-cache.json').exists());self.assertFalse((folder/'.xeh-check-cache.json').exists());run.finish()

    def test_managed_offline_check_cancel_then_resume_uses_gallery_checkpoint(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root)
            opts['runtime_dir']=str(root/'runtime');run=rh.Run(opts,'check')
            original=VerificationSession._run_jobs
            def cancel(session,jobs,error):
                original(session,dict(list(jobs.items())[:1]),error)
                raise KeyboardInterrupt()
            # Serial jobs execute elsewhere; use the actual bounded parallel path.
            opts.update(verify_mode='parallel',verify_cores=1)
            with self.assertRaises(KeyboardInterrupt),patch.object(VerificationSession,'_run_jobs',cancel):verification.check_directory(root,opts)
            run.finish(130)
            cache=json.loads((folder/'.xeh-check-cache.json').read_text(encoding='utf-8'));self.assertEqual(len(cache['interrupted']['files']),1)
            self.assertFalse((root/'.xeh-check-cache.json').exists())
            opts['run_directory']=None;run=rh.Run(opts,'check');verification.check_directory(root,opts)
            timing=json.loads((run.path/'check_timing.json').read_text(encoding='utf-8'));self.assertEqual(timing['resumed'],1);self.assertEqual(timing['checked'],2)
            self.assertFalse((folder/'.xeh-check-cache.json').exists());run.finish()
            opts['run_directory']=None;run=rh.Run(opts,'check');verification.check_directory(root,opts)
            timing=json.loads((run.path/'check_timing.json').read_text(encoding='utf-8'));self.assertEqual(timing['resumed'],0);self.assertEqual(timing['checked'],3);run.finish()

    def test_shared_original_updates_all_owners_before_deletion(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root,total=2);opts=self.options(root)
            first=data['pages']['1'];second=data['pages']['2'];target=folder/second['file']
            target.write_bytes((folder/first['file']).read_bytes())
            second.update(integrity.inspect_image(target));second.update(original=first['original'],original_sha256=first['sha256'])
            (folder/'.originals/000002.source').unlink()
            (folder/'.partials/000002.part').write_bytes(target.read_bytes())
            self.check(folder,data,opts)
            self.assertTrue(all(item['original']==item['file'] for item in data['pages'].values()))
            self.assertFalse((folder/'.originals').exists())

    def test_original_cli_dry_run_creates_no_directory_lock_or_runtime(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder,data,hashes=self.fixture(root)
            profile=root/'config.py';profile.write_text("CONFIG="+repr(dict(paths=dict(runtime_dir=str(root/'runtime'),urls_file='missing-urls',cookie_file='missing-cookie'))),encoding='utf-8')
            args=[sys.executable,str(REPO/'xeH.py'),'--config',str(profile),'--cleanup-existing','--dry-run','--gallery-id','123','-d',str(root)]
            result=subprocess.run(args,capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),cwd=root,timeout=20)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse((root/'.xeh.lock').exists());self.assertFalse((root/'runtime').exists());self.assertFalse((folder/'.xeh-check-cache.json').exists())
            missing=root/'missing-download-directory';args[-1]=str(missing)
            result=subprocess.run(args,capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),cwd=root,timeout=20)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr);self.assertFalse(missing.exists());self.assertFalse((root/'runtime').exists())
            # Maintenance flags alone must never fall through into the configured download batch.
            for flag in (['--dry-run'],['--gallery-id','123']):
                result=subprocess.run([sys.executable,str(REPO/'xeH.py'),'--config',str(profile)]+flag,capture_output=True,text=True,encoding='utf-8',env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8'),cwd=root,timeout=20)
                self.assertEqual(result.returncode,2,result.stdout+result.stderr);self.assertIn('require --cleanup-existing',result.stderr)
            self.assertFalse((root/'runtime').exists())


    def test_existing_smb_full_cleanup_and_cancellation(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('SMB parent not provided')
        with integrity.staging_directory(Path(parent),prefix='_config-cleanup-') as value:
            root=Path(value);folder,data,hashes=self.fixture(root);opts=self.options(root)
            self.assertEqual(self.check(folder,data,opts)['removed_files'],6)
            self.assertFalse((folder/'.partials').exists());self.assertFalse((folder/'.originals').exists())
            for name,digest in hashes.items():self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),digest)

if __name__=='__main__':unittest.main()
