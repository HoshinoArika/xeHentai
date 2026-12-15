"""Plans 1/2 acceptance: no-copy transactions, bounded cleanup, visible outcomes and names."""
from tests.manifest_test_support import read_manifest_json
import copy,hashlib,json,logging,os,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from xeHentai import image_names as names,integrity,gallery_cleanup as cleanup,naming,configuration,outcomes,verification
from xeHentai.check_engine import VerificationSession
from xeHentai.task import Task
from xeHentai.const import *

class PlanAcceptanceTests(unittest.TestCase):
 def options(self,**extra):
  result=configuration.defaults();result.update(verify_mode='serial',verify_cores=1,verify_io_threads=2,path_max_utf16_units=1000,image_name_mode='id-index-original',check_image_names=True,cleanup_temp_after_success=True,auto_update='off',**extra);return result
 def fixture(self,root,total=4):
  folder=root/'gallery';folder.mkdir();pages={}
  for n in range(1,total+1):
   path=folder/('%06d.png'%n);Image.new('RGB',(22+n,25),(n*7%256,70,80)).save(path)
   pages[str(n)]=dict(file=path.name,source_name='source%d.png'%n)
  data=dict(gid='990003',total=total,pages=pages);integrity.atomic_json(folder/integrity.MANIFEST,data);return folder,data
 def test_direct_move_is_once_per_file_zero_copy_and_reduces_state_queries(self):
  with tempfile.TemporaryDirectory() as value:
   folder,data=self.fixture(Path(value),32);options=self.options();counts=dict(rename=0,state=0)
   with VerificationSession(options,folder/'.xeh-check-cache.json') as session:
    good,errors=integrity.verify_manifest(folder,data,session);self.assertFalse(errors);data['pages']=good
    real_rename=os.rename;real_stat=os.stat;real_lstat=os.lstat
    def rename(a,b,*args,**kw):counts['rename']+=1;return real_rename(a,b,*args,**kw)
    def wrap(real):
     def query(path,*args,**kw):
      if isinstance(path,(str,os.PathLike)) and str(path).startswith(str(folder)):counts['state']+=1
      return real(path,*args,**kw)
     return query
    with patch.object(os,'rename',rename),patch.object(os,'stat',wrap(real_stat)),patch.object(os,'lstat',wrap(real_lstat)),patch('shutil.copyfile',side_effect=AssertionError('rename must never copy')):
     result=names.migrate(folder,data,good,options,session,logging.getLogger('plans'))
    self.assertEqual(result['strategy'],'direct');self.assertEqual(counts['rename'],32);self.assertLess(counts['state'],32*12)
    self.assertEqual(session.stats['checked'],32);self.assertFalse((folder/names.JOURNAL).exists())
    for key,item in data['pages'].items():self.assertEqual(integrity.inspect_image(folder/item['file'])['sha256'],good[key]['sha256'])
 def test_destination_appearing_during_direct_move_is_never_overwritten(self):
  with tempfile.TemporaryDirectory() as value:
   folder,data=self.fixture(Path(value),1);options=self.options()
   with VerificationSession(options) as session:
    good,_=integrity.verify_manifest(folder,data,session);real=names._move
    def collision(source,target,*a):target.write_bytes(b'external');return real(source,target,*a)
    with patch.object(names,'_move',collision),self.assertRaises(FileExistsError):names.migrate(folder,data,good,options,session,logging.getLogger('plans'))
    self.assertTrue((folder/'000001.png').exists());self.assertEqual((folder/'990003_000001_source1.png').read_bytes(),b'external')
 def test_changed_source_is_rejected_at_move_boundary(self):
  with tempfile.TemporaryDirectory() as value:
   folder,data=self.fixture(Path(value),1);options=self.options()
   with VerificationSession(options) as session:
    good,_=integrity.verify_manifest(folder,data,session);real=names._move
    def changed(source,target,*a):source.write_bytes(b'changed');return real(source,target,*a)
    with patch.object(names,'_move',changed),self.assertRaisesRegex(ValueError,'changed'):names.migrate(folder,data,good,options,session,logging.getLogger('plans'))
    self.assertFalse((folder/'990003_000001_source1.png').exists())
 def exercise_direct_restart(self,parent):
  folder,data=self.fixture(parent);options=self.options();expected={}
  with VerificationSession(options,folder/'.xeh-check-cache.json',resume=True) as session:
   good,_=integrity.verify_manifest(folder,data,session);data['pages']=good;expected={k:v['sha256'] for k,v in good.items()};real=names._move;count=0
   def cancel(*a):
    nonlocal count
    real(*a);count+=1
    if count==1:session.request_cancel();raise InterruptedError('after direct move')
   with patch.object(names,'_move',cancel),self.assertRaises(InterruptedError):names.migrate(folder,data,good,options,session,logging.getLogger('plans'))
  saved=read_manifest_json(folder/integrity.MANIFEST);self.assertEqual(json.loads((folder/names.JOURNAL).read_text(encoding='utf-8'))['version'],2)
  with VerificationSession(dict(options,check_image_names=False,rename_existing_images=False),folder/'.xeh-check-cache.json',resume=True) as session:
   names.recover(folder,saved,session,logging.getLogger('plans'));good,errors=integrity.verify_manifest(folder,saved,session)
   self.assertFalse(errors);self.assertEqual({k:v['sha256'] for k,v in good.items()},expected)
  self.assertFalse((folder/names.JOURNAL).exists());self.assertFalse(list(folder.glob('.xeh-rename-*')))
 def test_direct_cancel_resume_local(self):
  with tempfile.TemporaryDirectory() as value:self.exercise_direct_restart(Path(value))
 def test_direct_cancel_resume_real_smb(self):
  parent=os.environ.get('XEH_TEST_SMB_PARENT')
  if not parent:self.skipTest('real SMB not configured')
  with integrity.staging_directory(Path(parent),prefix='_plans-restart-') as value:self.exercise_direct_restart(Path(value))
 def test_cleanup_absent_private_dirs_never_probes_per_page_paths(self):
  with tempfile.TemporaryDirectory() as value:
   folder,data=self.fixture(Path(value),128);options=self.options()
   with VerificationSession(options) as session:
    good,_=integrity.verify_manifest(folder,data,session);data.update(pages=good,complete=True)
    with patch.object(cleanup,'_private',side_effect=AssertionError('no private directory means no per-page probes')):
     result=cleanup.clean(folder,data,good,options,session,logging.getLogger('plans'))
    self.assertEqual(result['removed_files'],0);self.assertEqual(session.stats.get('cleanup_bytes_read',0),0)
 def test_cleanup_hashes_owned_candidates_only_and_preserves_unknown(self):
  with tempfile.TemporaryDirectory() as value:
   folder,data=self.fixture(Path(value),4);options=self.options()
   with VerificationSession(options) as session:
    good,_=integrity.verify_manifest(folder,data,session)
    for private in ('.partials','.originals'):(folder/private).mkdir()
    for key,item in good.items():
     payload=(folder/item['file']).read_bytes()
     (folder/'.partials'/('%06d.part'%int(key))).write_bytes(payload)
     original='.originals/%06d.source'%int(key);(folder/original).write_bytes(payload);item.update(original=original,original_sha256=item['sha256'])
    (folder/'.partials/unknown.part').write_bytes(b'keep');data.update(pages=good,complete=True)
    seen=[];real=cleanup._digest
    def digest(path,*a):seen.append(path.name);return real(path,*a)
    with patch.object(cleanup,'_digest',digest):result=cleanup.clean(folder,data,good,options,session,logging.getLogger('plans'))
    self.assertEqual(result['removed_files'],8);self.assertNotIn('unknown.part',seen);self.assertTrue((folder/'.partials/unknown.part').exists());self.assertEqual(result['status'],'warning')
 def test_original_receive_auto_cleanup_uses_zero_content_copies(self):
  for policy in ('converted-only','never','always'):
   with self.subTest(policy=policy),tempfile.TemporaryDirectory() as value:
    options=self.options();options.update(dir=value,original_backup_policy=policy)
    task=Task('https://exhentai.org/g/990003/abcdef1234/',options,logging.getLogger('plans'));task.meta=dict(title='gallery',gnname='gallery',gjname='',total=1,finished=0)
    task.scan_downloaded();path=Path(verification.raw_path(task,1));Image.new('RGB',(30,31),'blue').save(path,format='PNG');expected=hashlib.sha256(path.read_bytes()).hexdigest();task.renamed_map[1]='source.png'
    import shutil
    real=shutil.copyfile;copies=[]
    def copy(a,b,*args,**kw):copies.append(str(b));return real(a,b,*args,**kw)
    try:
     with patch.object(shutil,'copyfile',copy):task.set_fid_finished(1)
     item=task._verification['pages']['1'];folder=Path(task.get_fpath());self.assertEqual(hashlib.sha256((folder/item['file']).read_bytes()).hexdigest(),expected)
     self.assertEqual(bool(copies),policy=='always');self.assertFalse(task._verification.get('pending_original_commits'))
    finally:verification.get_session(task).close()
 def test_category_language_and_title_survive_long_author_and_parody(self):
  with tempfile.TemporaryDirectory() as value:
   meta=dict(gid='990003',total=24,title='Important title',category='doujinshi',tags=['artist:'+'a'*400,'language:chinese','language:translated','parody:'+'b'*300])
   options=dict(gallery_name='{title_enriched} {compact_meta}',name_truncate=True,name_truncate_mode='keep-id',path_max_utf16_units=240)
   path,decision=naming.gallery_path(Path(value),meta,options)
   for text in ('Important title','[990003]','[DJ]','[zh-tr]','[24p]'):self.assertIn(text,path.name)
   self.assertLessEqual(len(path.name.encode('utf-8')),232);self.assertLessEqual(naming.units(str(path))+64,240)
   self.assertEqual(decision['field_budget']['complete']['credits'],['a'*400])
 def test_parody_keeps_partial_list_in_available_budget(self):
  root=Path(r'\\server\share\downloads\GalleryDownload')
  meta=dict(gid='9000061',total=1334,title='[DemoX] Demo² (000000000) [AI Generated]',category='misc',tags=['parody:'+v for v in ['series aa','series bbbbbbbbbbbbbbbbb','series cccc','series ddddd','series eeeeeeee']])
  # Budget-only fixture: do not resolve or connect to the fictional UNC host.
  with patch.object(Path,'resolve',lambda value,*a,**kw:value.absolute()):
   path,decision=naming.gallery_path(root,meta,dict(gallery_name='{title_enriched} {compact_meta}',name_truncate=True,name_truncate_mode='keep-id',path_max_utf16_units=240))
  self.assertIn('series ddddd +1',path.name);self.assertIn('[MISC]',path.name);self.assertNotIn('[zh]',path.name);self.assertLessEqual(naming.units(str(path))+64,240)
 def test_language_removed_from_clipped_title_returns_as_protected_suffix(self):
  with tempfile.TemporaryDirectory() as value:
   meta=dict(gid='990003',total=24,title='日'*200+' [中国翻訳]',category='manga',tags=['language:chinese','language:translated'])
   path,_=naming.gallery_path(Path(value),meta,dict(gallery_name='{title_enriched} {compact_meta}',name_truncate=True,name_truncate_mode='keep-id'))
   self.assertIn('[MG] [zh-tr]',path.name);self.assertNotIn('中国翻訳',path.name)
 def test_problem_summary_preserves_urls_reasons_and_distinguishes_warnings(self):
  from xeHentai.util.logger import Logger
  with tempfile.TemporaryDirectory() as value:
   path=Path(value)/'log';log=Logger(console=False);log.set_logfile(path)
   rows=[dict(status='failed',gid='1',url='https://example.test/1',error='HTTP 404'),dict(status='warning',gid='2',url='https://example.test/2',images_complete=True,error='清理中断'),dict(status='not-started',gid='3',url='https://example.test/3'),dict(status='partial',gid='4',url='https://example.test/4')]
   try:outcomes.print_summary(log,rows)
   finally:log.cleanup()
   text=path.read_text(encoding='utf-8');self.assertIn('HTTP 404',text);self.assertIn('图片已验证完整',text);self.assertIn('未执行',text);self.assertNotIn('https://example.test/4',text)
 def test_title_banner_is_visible_in_compact_log_without_ansi(self):
  from xeHentai.util.logger import Logger
  with tempfile.TemporaryDirectory() as value:
   path=Path(value)/'log';log=Logger(console=False);log.set_logfile(path)
   try:log.gallery_title('Complete title',gid='1',category='manga',language='chinese',total=3,url='https://example.test/1')
   finally:log.cleanup()
   text=path.read_text(encoding='utf-8');self.assertIn('作品：Complete title',text);self.assertIn('语言：chinese',text);self.assertNotIn('\x1b',text)

 def test_old_manifest_complete_does_not_claim_current_full_completed_after_cancel(self):
  with tempfile.TemporaryDirectory() as value:
   task=Task('https://exhentai.org/g/990003/abcdef1234/',self.options(),logging.getLogger('plans'))
   task._verification=dict(complete=True,pages={});task.meta=dict(title='old metadata');task.state=TASK_STATE_WAITING
   engine=SimpleNamespace(_all_tasks={task.guid:task})
   rows=outcomes.task_rows(engine,dict(dir=value),True)
   self.assertFalse(rows[0]['images_complete']);self.assertEqual(rows[0]['status'],'interrupted')
 def test_pending_original_commit_identifies_gallery_without_program_history(self):
  from xeHentai.local_adoption import identity
  with tempfile.TemporaryDirectory() as value:
   folder=Path(value)/'old title';folder.mkdir()
   integrity.atomic_json(folder/'.xeh-original-commit.json',dict(version=1,gid='990003',entries={}))
   self.assertEqual(identity(folder),'990003')

 def test_missing_or_corrupt_report_cannot_hide_failed_urls(self):
  with tempfile.TemporaryDirectory() as value:
   root=Path(value);(root/'check_report.json').write_text('{bad',encoding='utf-8')
   (root/'failed_urls.txt').write_text('https://example.test/missing\n',encoding='utf-8')
   rows=outcomes.reports_for_run(root,1)
   self.assertEqual(rows[0]['status'],'failed');self.assertEqual(rows[0]['url'],'https://example.test/missing')
   (root/'check_report.json').write_text('{"old_schema":true}',encoding='utf-8')
   task=Task('https://exhentai.org/g/990003/abcdef1234/',self.options(),logging.getLogger('plans'));task.state=TASK_STATE_FINISHED
   current=outcomes.task_rows(SimpleNamespace(_all_tasks={task.guid:task}),dict(dir=str(root)),False)
   self.assertEqual(current[0]['status'],'passed')
   (root/'failed_urls.txt').unlink();rows=outcomes.reports_for_run(root,1)
   self.assertEqual(rows[0]['status'],'failed');self.assertIn('不能据此确认全部成功',rows[0]['error'])

 def test_final_corrupt_page_is_reported_with_actual_verified_count(self):
  from xeHentai.cli import _write_task_outcome
  with tempfile.TemporaryDirectory() as value:
   root=Path(value);folder,data=self.fixture(root,3);options=self.options();options.update(dir=str(root),runtime_enabled=False)
   task=Task('https://exhentai.org/g/990003/abcdef1234/',options,logging.getLogger('plans'));task.meta=dict(title='gallery',gnname='gallery',gjname='',total=3,finished=3);task._verified_path=str(folder)
   with VerificationSession(options) as session:
    good,_=integrity.verify_manifest(folder,data,session);data.update(pages=good,complete=True);task._verification=data;task._verifier=session
    (folder/data['pages']['2']['file']).write_bytes(b'broken')
    with self.assertRaisesRegex(ValueError,'verification failed'):verification._finish(task)
    task.state=TASK_STATE_FAILED;engine=SimpleNamespace(_all_tasks={task.guid:task},_user_cancelled=False,_verification_runtime=SimpleNamespace(created=0))
    _write_task_outcome(engine,SimpleNamespace(**options),False)
   row=json.loads((root/'check_report.json').read_text(encoding='utf-8'))[0]
   self.assertEqual((row['valid'],row['total']),(2,3));self.assertIn('2',row['errors']);self.assertFalse(row['images_complete'])

 def test_post_move_change_never_installs_a_trusted_full_cache_entry(self):
  from xeHentai import file_ops
  with tempfile.TemporaryDirectory() as value:
   folder,data=self.fixture(Path(value),1);options=self.options()
   with VerificationSession(options) as session:
    good,_=integrity.verify_manifest(folder,data,session);real=file_ops.rename_no_replace
    def changed(source,target):real(source,target);target.write_bytes(b'changed after move')
    with patch.object(file_ops,'rename_no_replace',changed),self.assertRaisesRegex(ValueError,'identity changed'):
     names.migrate(folder,data,good,options,session,logging.getLogger('plans'))
    self.assertNotIn(session._key(folder/'990003_000001_source1.png'),session.cache)
