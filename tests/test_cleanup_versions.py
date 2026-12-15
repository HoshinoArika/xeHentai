"""Offline upgrade, old-copy review, and interrupted cleanup on real files."""
import csv
import hashlib
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import (configuration, gallery_cleanup, integrity, manifest,
                     outcomes, quality_upgrade)
from xeHentai.check_engine import VerificationSession


class Log:
    def __init__(self):self.lines=[]
    def info(self,fmt,*args,**kw):self.lines.append(fmt%args if args else fmt)
    warning=error=info


class CleanupVersions(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.log=Log()
        self.opts=dict(configuration.defaults(),verify_level='full',verify_mode='serial',
                       cleanup_temp_after_success=True,keep_previous_image=False,
                       legacy_cleanup_policy='verified',cleanup_superseded_images=True)
        guard=patch('requests.sessions.Session.request',side_effect=AssertionError('unexpected HTTP'))
        guard.start()
        self.addCleanup(guard.stop)

    def build(self,upgrade=True,count=2):
        folder=self.root/'book'
        folder.mkdir()
        self.folder=folder
        for sub in ('.partials','.originals'):(folder/sub).mkdir()
        data=dict(gid='123',pages={},total=count,complete=True)
        task=SimpleNamespace(gid='123',config=self.opts,_verification=data,get_fpath=lambda:str(folder))
        self.audit=self.root/'evidence.csv'
        rows=[]
        for n in range(1,count+1):
            p=folder/('%06d.webp'%n)
            Image.new('RGB',(24,30),(n*30,120,44)).save(p,'WEBP')
            part,source=self.pair(n)
            part.write_bytes(p.read_bytes())
            source.write_bytes(p.read_bytes())
            old=integrity.inspect_image(p)
            data['pages'][str(n)]=dict(old,file=p.name,original=source.relative_to(folder).as_posix(),
                                        original_sha256=old['sha256'])
        manifest.save(folder,data)
        with VerificationSession(self.opts) as sess:
            for n in range(1,count+1):
                raw=quality_upgrade.scratch(folder,n)
                Image.new('RGB',(48,60),(n*30,120,44)).save(raw,'PNG')
                old=data['pages'][str(n)]['sha256']
                rows.append(['123',n,old,old,integrity.inspect_image(raw)['sha256']])
                if upgrade:
                    quality_upgrade.commit(task,n,'x.png',dict(s='o',e='endpoint'),sess)
                else:
                    item=integrity.inspect_image(raw)
                    name='%06d.png'%n
                    raw.rename(folder/name)
                    (folder/('%06d.webp'%n)).unlink()
                    data['pages'][str(n)]=dict(item,file=name,original=name,original_sha256=item['sha256'],
                                                 source_quality=dict(s='o',e='endpoint'))
        if not upgrade:manifest.save(folder,data)
        with self.audit.open('w',encoding='utf-8-sig',newline='') as stream:
            w=csv.writer(stream)
            w.writerow(['画廊ID','页码','旧暂存SHA256','旧备份SHA256','正式SHA256'])
            w.writerows(rows)

    def pair(self,n):
        return self.folder/'.partials'/('%06d.part'%n),self.folder/'.originals'/('%06d.source'%n)

    def clean(self,preview=False,audit=False):
        opts=dict(self.opts,legacy_cleanup_audit=str(self.audit) if audit else None)
        return gallery_cleanup.cleanup_existing(self.root,opts,self.log,{'123'},preview)[0]['cleanup']

    def snapshot(self):
        return {p.relative_to(self.folder):(hashlib.sha256(p.read_bytes()).digest(),p.stat().st_mtime_ns)
                for p in self.folder.rglob('*') if p.is_file()}

    def test_automatic_handoff_survives_reload(self):
        self.build()
        self.assertEqual(self.clean()['removed_files'],4)
        self.assertEqual(self.clean()['removed_files'],0)
        self.assertFalse((self.folder/manifest.STATE).exists())
        self.assertTrue((self.folder/'000001.png').is_file())

    def test_legacy_needs_explicit_review_and_dry_run_is_readonly(self):
        self.build(False)
        before=self.snapshot()
        self.assertEqual(self.clean(True)['files'],0)
        self.assertEqual(self.clean(True,True)['files'],4)
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.clean(audit=True)['removed_files'],4)

    def test_interruption_and_resume(self):
        self.build()
        remove=Path.unlink
        def cancel(p,*args,**kwargs):
            if p==self.pair(1)[1]:raise KeyboardInterrupt()
            return remove(p,*args,**kwargs)
        with patch.object(Path,'unlink',cancel),self.assertRaises(KeyboardInterrupt):self.clean()
        self.assertFalse(self.pair(1)[0].exists())
        self.assertEqual(self.clean()['removed_files'],3)

    def test_policies_ranges_and_active_transfer(self):
        self.build(False)
        for key,value in [('cleanup_superseded_images',False),('keep_previous_image',True),
                          ('original_backup_policy','always'),('legacy_cleanup_policy','report')]:
            with patch.dict(self.opts,{key:value}):
                self.assertEqual(self.clean(True,True)['files'],0)
        marker=self.folder/'.partials/quality-000001.resume'
        marker.write_bytes(b'active')
        self.opts['download_range']=[(1,1)]
        self.assertEqual(self.clean(True,True)['files'],0)
        marker.unlink()
        self.opts['legacy_cleanup_policy']='duplicates'
        result=self.clean(audit=True)
        self.assertEqual(result['removed_files'],1)
        self.assertTrue(self.pair(1)[1].exists())
        self.assertTrue(all(p.exists() for p in self.pair(2)))
        self.assertEqual(self.clean(audit=True)['removed_files'],0)
        self.assertIn('retained_source_sha256',manifest.load(self.folder)['pages']['1'])
        self.opts['legacy_cleanup_policy']='verified'
        self.assertEqual(self.clean(audit=True)['removed_files'],1)

    def test_changed_final_or_old_file_preserved(self):
        self.build(False)
        self.pair(1)[0].write_bytes(b'changed')
        (self.folder/'000002.png').write_bytes(b'wrong')
        self.assertEqual(self.clean(audit=True)['removed_files'],0)
        self.assertTrue(all(p.exists() for i in (1,2) for p in self.pair(i)))

    def test_unrelated_files_and_unknown_pairs(self):
        self.build(False)
        unknown=self.folder/'.originals/user.bin'
        unknown.write_bytes(b'unowned')
        self.assertEqual(self.clean()['removed_files'],0)
        self.assertTrue(all(p.exists() for i in (1,2) for p in self.pair(i)))
        self.assertEqual(self.clean(audit=True)['removed_files'],4)
        self.assertEqual(unknown.read_bytes(),b'unowned')

    def test_disconnect_lost_ack_and_retry(self):
        self.build(False)
        remove=Path.unlink
        def disconnect(p,*args,**kwargs):
            remove(p,*args,**kwargs)
            if p==self.pair(1)[0]:raise OSError('lost SMB acknowledgement')
        with patch.object(Path,'unlink',disconnect):
            result=self.clean(audit=True)
        self.assertEqual(result['failed_files'],1)
        self.assertEqual(result['removed_files'],2)
        self.assertTrue(self.pair(1)[1].exists())
        self.assertEqual(self.clean()['removed_files'],0,'normal launch may not complete a reviewed migration')
        self.assertEqual(self.clean(audit=True)['removed_files'],1)
        self.assertEqual(self.clean(audit=True)['removed_files'],0)

    def test_upgrade_crash_between_move_and_manifest(self):
        save=quality_upgrade.atomic_json
        def stop(path,doc):
            if path.name==manifest.NAME:raise InterruptedError('injected')
            save(path,doc)
        with patch.object(quality_upgrade,'atomic_json',stop),self.assertRaises(InterruptedError):
            self.build(True,1)
        data=manifest.load(self.folder)
        with VerificationSession(self.opts) as sess:quality_upgrade.recover(self.folder,data,sess)
        self.assertEqual(self.clean()['removed_files'],2)

    def test_avoid_deleting_changed_partner(self):
        self.build()
        self.pair(1)[1].write_bytes(b'changed')
        self.assertEqual(self.clean()['removed_files'],2)
        self.assertTrue(all(p.exists() for p in self.pair(1)))

    def test_checked_page_is_protected_during_unlink(self):
        self.build()
        from xeHentai import cleanup_versions as cv
        execute=cv.execute
        def change(*args):
            (self.folder/'000001.png').write_bytes(b'changed')
            return execute(*args)
        with patch.object(cv,'execute',change):
            self.assertEqual(self.clean()['removed_files'],2)
        self.assertTrue(all(p.exists() for p in self.pair(1)))

    def test_cleanup_summary_bounded_and_precise(self):
        self.build(False)
        self.opts['cleanup_log_examples']=1
        result=self.clean()
        self.assertEqual(result['retained_files'],4)
        self.assertEqual(len(result['warnings']),4)
        log=Log()
        outcomes.print_summary(log,[dict(status='warning',cleanup=result,images_complete=True)])
        text='\n'.join(log.lines)
        self.assertIn('已保留 4 个',text)
        self.assertEqual(text.count('[未删除]'),2)
        self.assertNotIn('000002',text)
        self.assertNotIn('剩余步骤仍需恢复',text)

    def test_bad_audit_rejected_before_write(self):
        self.build(False)
        before=self.snapshot()
        self.audit.write_text('bad audit',encoding='utf8')
        with self.assertRaises(ValueError):self.clean(audit=True)
        self.assertEqual(before,self.snapshot())

    def test_cli_cancel_and_fresh_process_restore(self):
        self.cancel_and_restore(False)

    def test_complete_cancel_fresh_process(self):
        self.cancel_and_restore(True)

    def cancel_and_restore(self,complete):
        self.build(False)
        profile=self.root/'profile.py'
        profile.write_text("CONFIG={'advanced':{'runtime_enabled':False,'auto_update':'off'},"
                           "'cleanup':{'cleanup_temp_after_success':True,'legacy_cleanup_policy':'verified'}}",
                           encoding='utf8')
        repo=Path(__file__).resolve().parents[1]
        # Only touch the isolated fixture. Never send an HTTP request.
        script="""
import os,runpy,sys,requests
from pathlib import Path
def offline(*args,**kwargs):
    raise AssertionError('external HTTP forbidden')
requests.sessions.Session.request=requests.sessions.Session.send=offline
original=Path.unlink
def cancel(path,*a,**kw):
    if path.name=='000001.source' and os.environ.get('XEH_CANCEL_CLEAN')=='1':
        raise KeyboardInterrupt
    return original(path,*a,**kw)
Path.unlink=cancel
sys.argv=sys.argv[1:]
runpy.run_path(sys.argv[0],run_name='__main__')
"""
        args=[sys.executable,'-B','-c',script,str(repo/'xeH.py'),'--config',str(profile),
              '-d',str(self.root),'--gallery-id','123','--cleanup-existing',
              '--legacy-cleanup-audit',str(self.audit),'--verify-mode','serial']
        if complete:
            profile.write_text("CONFIG={'advanced':{'runtime_enabled':False,'auto_update':'off'}}",encoding='utf8')
            args=args[:args.index('--gallery-id')]+['--cleanup-existing','--verify-mode','serial']
        def run(value):
            env=dict(os.environ,PYTHONPATH=str(repo),PYTHONUTF8='1',XEH_CANCEL_CLEAN=value)
            return subprocess.run(args,cwd=self.root,env=env,timeout=60,capture_output=True,
                                  text=True,encoding='utf8')
        interrupted=run('1')
        self.assertEqual(interrupted.returncode,130,interrupted.stdout+interrupted.stderr)
        self.assertFalse(self.pair(1)[0].exists())
        self.assertTrue(self.pair(1)[1].exists())
        remaining=sum(p.exists() for i in (1,2) for p in self.pair(i))
        again=run('0')
        self.assertEqual(again.returncode,0,again.stdout+again.stderr)
        self.assertFalse((self.folder/manifest.STATE).exists())
        report=json.loads((self.root/'check_report.json').read_text(encoding='utf8'))
        self.assertEqual(report[0]['cleanup']['removed_files'],remaining if complete else 3)
        self.assertFalse(any(p.exists() for i in (1,2) for p in self.pair(i)))
        self.assertEqual(report[0]['valid'],2)
        self.assertIn('已删除',(self.root/'check_report.html').read_text(encoding='utf8'))
        self.assertIn('已删除',again.stdout)

    def test_duplicate_legacy_hash_never_merges_pages(self):
        self.build(False)
        old=self.pair(1)[0].read_bytes()
        digest=hashlib.sha256(self.pair(2)[0].read_bytes()).hexdigest()
        for target in self.pair(2):
            target.write_bytes(old)
            os.utime(target,(1_700_000_000,1_700_000_000))
        text=self.audit.read_text(encoding='utf-8-sig')
        self.audit.write_text(text.replace(digest,hashlib.sha256(old).hexdigest()),encoding='utf-8-sig')
        self.assertEqual(self.clean(audit=True)['removed_files'],4)
        self.assertNotEqual((self.folder/'000001.png').read_bytes(),(self.folder/'000002.png').read_bytes())

    def test_review_skips_unselected_stage_and_does_not_trust_paths(self):
        self.build(False)
        note=self.folder/'.partials/note.txt'
        note.write_bytes(b'unowned')
        stage=self.folder/'.convert-retained'
        stage.mkdir()
        (stage/'000001.png').write_bytes(b'no audit permission')
        (stage/'.xeh-stage.json').write_text(json.dumps(dict(format='xeHentai-stage-v1',pages=['1'],files=['000001.png'])))
        before=self.audit.read_text(encoding='utf-8-sig').splitlines()
        self.audit.write_text('\n'.join([before[0]+',path',before[1]+',../../note.txt']),encoding='utf8')
        self.assertEqual(self.clean(audit=True)['removed_files'],2)
        self.assertTrue((stage/'000001.png').exists())
        self.assertTrue(all(p.exists() for p in self.pair(2)))
        self.assertEqual(note.read_bytes(),b'unowned')

    def test_complete_defaults(self):
        self.assertTrue(configuration.defaults()['cleanup_temp_after_success'])
        self.assertEqual(configuration.defaults()['legacy_cleanup_policy'],'complete')

    def test_complete_no_review_or_ids(self):
        self.build(False)
        self.opts['legacy_cleanup_policy']='complete'
        self.pair(2)[0].unlink()
        extra=self.folder/'.originals/000999.source'
        extra.write_bytes(b'orphan')
        note=self.folder/'.partials/notes.txt'
        note.write_bytes(b'private')
        old=self.snapshot()
        with patch.object(gallery_cleanup,'_digest',side_effect=AssertionError('unneeded history read')):
            row=gallery_cleanup.cleanup_existing(self.root,self.opts,self.log,dry_run=True)[0]
            self.assertEqual(row['cleanup']['files'],4)
            self.assertEqual(old,self.snapshot())
            self.assertEqual(gallery_cleanup.cleanup_existing(self.root,self.opts,self.log)[0]['cleanup']['removed_files'],4)
        self.assertEqual(note.read_bytes(),b'private')
        self.assertFalse(extra.exists())
        self.assertFalse((self.folder/'.originals').exists())
        self.assertEqual(self.clean()['removed_files'],0)

    def test_complete_guards_quality_range_and_active_transfer(self):
        self.build(False)
        self.opts['legacy_cleanup_policy']='complete'
        for k,v in [('download_range',[(1,1)]),('original_backup_policy','always'),
                    ('keep_previous_image',True),('cleanup_superseded_images',False),
                    ('cleanup_temp_after_success',False),('_current_quality',{'issues':{'1':'retry'}}),
                    ('_expected_total',3)]:
            with self.subTest(k=k),patch.dict(self.opts,{k:v}):
                self.assertEqual(self.clean()['removed_files'],0)
        record=self.folder/'.partials/quality-000001.resume'
        raw=record.with_suffix('.part')
        record.write_text(json.dumps(dict(version=1,identity=['123',1,'original'])))
        raw.write_bytes(b'in progress')
        self.assertEqual(self.clean()['removed_files'],0)
        self.assertTrue(raw.exists())
        raw.unlink()
        self.assertEqual(self.clean()['removed_files'],5)
        self.assertFalse(record.exists())

    def test_complete_requires_full_and_accepted_version(self):
        self.build(False)
        self.opts.update(legacy_cleanup_policy='complete',download_quality='prefer-original')
        data=manifest.load(self.folder)
        item=data['pages']['1']
        item.pop('source_quality')
        manifest.save(self.folder,data)
        self.assertEqual(self.clean()['removed_files'],0)
        from xeHentai import quality_policy
        item['source_quality']=dict(s='e',v=quality_policy.VERSION)
        manifest.save(self.folder,data)
        self.assertEqual(self.clean()['removed_files'],0)
        self.opts['reencoded_image_policy']='accept-standard'
        with VerificationSession(dict(self.opts,verify_level='hash')) as session:
            good,_=integrity.verify_manifest(self.folder,data,session)
            self.assertEqual(gallery_cleanup.clean(self.folder,data,good,self.opts,session,self.log)['status'],'deferred')
        self.assertEqual(self.clean()['removed_files'],4)

    def test_complete_only_removes_canonical_upgrade_backups(self):
        self.build(False)
        self.opts['legacy_cleanup_policy']='complete'
        scratch=self.folder/'.partials'
        backup=scratch/('000003-'+'e'*64+'.jpg')
        note=scratch/'000003-vacation.jpg'
        backup.write_bytes(b'stale')
        note.write_bytes(b'private')
        self.assertEqual(self.clean()['removed_files'],5)
        self.assertFalse(backup.exists())
        self.assertEqual(note.read_bytes(),b'private')

    def test_complete_corrupt_page_protects_all_unmapped_files(self):
        self.build(False)
        self.opts['legacy_cleanup_policy']='complete'
        (self.folder/'000002.png').write_bytes(b'')
        self.assertEqual(self.clean()['removed_files'],0)
        self.assertTrue(all(p.exists() for i in (1,2) for p in self.pair(i)))

    def test_review_known_files_never_fall_through_to_digest_cleanup(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        data=manifest.load(self.folder)
        raw,_=self.pair(1)
        raw.write_bytes((self.folder/'000001.png').read_bytes())
        data['known_files']['2']='.partials/000001.part'
        manifest.save(self.folder,data)
        self.assertNotIn('.partials/000001.part',
                         [d['path'] for d in self.clean(True)['details'] if d['state']=='candidate'])
        self.clean()
        self.assertTrue(raw.exists())

    def test_review_preserve_disabled_checkpoint_cleanup(self):
        self.build(False,1)
        self.opts.update(legacy_cleanup_policy='complete',cleanup_invalid_owned_partials=False)
        marker=self.folder/'.partials/quality-000001.resume'
        marker.write_text(json.dumps(dict(version=1,identity=['123',1,'original'])))
        self.clean()
        self.assertTrue(marker.exists())

    def test_review_transfer_begins_after_plan(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        real=gallery_cleanup.atomic_json
        marker=self.folder/'.partials/quality-000001.resume'
        def start(path,data):
            real(path,data)
            marker.write_bytes(b'new transfer')
        with patch.object(gallery_cleanup,'atomic_json',start):
            result=self.clean()
        self.assertEqual(result['removed_files'],0)
        self.assertTrue(all(p.exists() for p in self.pair(1)))
        self.assertTrue(marker.exists())

    def test_review_changed_final_blocks_unmapped_and_regular_plan(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        data=manifest.load(self.folder)
        final=self.folder/'000001.png'
        part,source=self.pair(1)
        part.unlink()
        source.write_bytes(final.read_bytes())
        data['pages']['1']['original']='.originals/000001.source'
        manifest.save(self.folder,data)
        orphan=self.folder/'.partials/000999.part'
        orphan.write_bytes(b'old')
        real=gallery_cleanup.atomic_json
        def change(path,data):
            real(path,data)
            final.write_bytes(b'invalid')
        with patch.object(gallery_cleanup,'atomic_json',change):
            result=self.clean()
        self.assertEqual(result['removed_files'],0)
        self.assertTrue(source.exists() and orphan.exists())

    def test_review_stale_pending_must_not_delete_private_file(self):
        self.build(False,1)
        data=manifest.load(self.folder)
        note=self.folder/'.partials/notes.txt'
        note.write_bytes((self.folder/'000001.png').read_bytes())
        data['cleanup']=dict(policy='converted-only',pending=[
            dict(page='1',owners=['1'],path='.partials/notes.txt',sha256=data['pages']['1']['sha256'])])
        manifest.save(self.folder,data)
        self.clean()
        self.assertTrue(note.exists())

    def test_review_partial_cancel_preserves_new_marker_then_restarts(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        marker=self.folder/'.partials/quality-000001.resume'
        real=Path.unlink
        def interrupt(path,*args,**kwargs):
            if path==self.pair(1)[0]:
                real(path,*args,**kwargs)
                marker.write_bytes(b'new checkpoint')
                raise KeyboardInterrupt()
            return real(path,*args,**kwargs)
        with patch.object(Path,'unlink',interrupt), self.assertRaises(KeyboardInterrupt):
            self.clean()
        self.assertEqual(self.clean()['removed_files'],0)
        self.assertTrue(self.pair(1)[1].exists())
        marker.unlink()
        self.assertEqual(self.clean()['removed_files'],1)

    def test_review_cancel_after_first_source_keeps_replacement(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        original=Path.unlink
        part,source=self.pair(1)
        def swap(path,*args,**kwargs):
            result=original(path,*args,**kwargs)
            if path==part:
                source.write_bytes(b'changed after planning')
            return result
        with patch.object(Path,'unlink',swap):
            result=self.clean()
        self.assertEqual(result['removed_files'],1)
        self.assertEqual(source.read_bytes(),b'changed after planning')
        self.assertEqual(result['retained_files'],1)

    def test_review_foreign_resume_and_malformed_metadata_block_cleanup(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        marker=self.folder/'.partials/quality-000001.resume'
        for value in ('{',json.dumps(dict(version=1,identity=['567',1,'original']))):
            with self.subTest(value=value):
                marker.write_text(value)
                self.assertEqual(self.clean()['removed_files'],0)
                self.assertEqual(marker.read_text(),value)
                self.assertTrue(all(p.exists() for p in self.pair(1)))

    def test_review_preserve_source_referenced_by_another_page(self):
        self.build(False)
        self.opts.update(legacy_cleanup_policy='complete')
        _,source=self.pair(1)
        old=source.read_bytes()
        data=manifest.load(self.folder)
        data['pages']['2'].update(original='.originals/000001.source',
                                  original_sha256=hashlib.sha256(old).hexdigest(),
                                  conversion=dict(target='png'))
        manifest.save(self.folder,data)
        self.clean()
        self.assertEqual(source.read_bytes(),old)
        self.assertEqual(manifest.load(self.folder)['pages']['2']['original'],'.originals/000001.source')

    def test_review_cancel_signal_at_last_unlink_is_not_success(self):
        self.build(False,1)
        self.opts['legacy_cleanup_policy']='complete'
        data=manifest.load(self.folder)
        original=Path.unlink
        with VerificationSession(self.opts) as session:
            good,errors=integrity.verify_manifest(self.folder,data,session)
            self.assertFalse(errors)
            def cancel(path,*args,**kw):
                result=original(path,*args,**kw)
                if path==self.pair(1)[1]:session.request_cancel()
                return result
            with patch.object(Path,'unlink',cancel),self.assertRaises(InterruptedError):
                gallery_cleanup.clean(self.folder,data,good,self.opts,session,self.log)
        self.assertEqual(self.clean()['removed_files'],0)
        self.assertTrue((self.folder/'000001.png').exists())

    def test_review_mixed_separators_preserve_shared_conversion_source(self):
        self.build(False)
        self.opts['legacy_cleanup_policy']='complete'
        data=manifest.load(self.folder)
        source=self.pair(1)[1]
        source.write_bytes((self.folder/'000001.png').read_bytes())
        digest=hashlib.sha256(source.read_bytes()).hexdigest()
        data['pages']['1'].update(original='.originals/000001.source',original_sha256=digest)
        data['pages']['2'].update(original=r'.originals\000001.source',original_sha256=digest,
                                  conversion=dict(target='png'))
        manifest.save(self.folder,data)
        self.clean()
        self.assertTrue(source.exists())
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),digest)

    def test_policy_validation(self):
        for k,v in [('cleanup_log_examples',-1),('cleanup_log_examples',True),
                    ('legacy_cleanup_policy','force'),('cleanup_superseded_images','yes')]:
            with self.assertRaises(ValueError):
                configuration.validate(dict(self.opts,**{k:v}))

    @unittest.skipUnless(os.getenv('XEH_TEST_SMB_PARENT'),'requires isolated SMB parent')
    def test_real_smb(self):
        for case in ('test_review_mixed_separators_preserve_shared_conversion_source',
                     'test_review_partial_cancel_preserves_new_marker_then_restarts',
                     'test_review_changed_final_blocks_unmapped_and_regular_plan',
                     'test_review_transfer_begins_after_plan',
                     'test_review_preserve_source_referenced_by_another_page',
                     'test_complete_cancel_fresh_process','test_complete_no_review_or_ids',
                     'test_complete_guards_quality_range_and_active_transfer','test_cli_cancel_and_fresh_process_restore','test_interruption_and_resume','test_disconnect_lost_ack_and_retry',
                     'test_upgrade_crash_between_move_and_manifest','test_legacy_needs_explicit_review_and_dry_run_is_readonly'):
            with self.subTest(case=case),integrity.staging_directory(Path(os.environ['XEH_TEST_SMB_PARENT']),prefix='_xeh-clean-') as directory:
                self.root=Path(directory)
                with patch.dict(self.opts,clear=False):
                    getattr(self,case)()
