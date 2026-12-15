"""Compact library records: migration boundaries, runtime state and native recovery."""
import copy,hashlib,io,json,lzma,os,subprocess,sys,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from xeHentai import manifest as m,integrity,configuration
from xeHentai.check_engine import VerificationSession

REPO=Path(__file__).resolve().parents[1]
class ManifestTests(unittest.TestCase):
    def fixture(self,root,total=3):
        pages={}
        for n in range(1,total+1):
            path=root/('%06d.png'%n);Image.new('RGB',(20+n,23),(n*30,50,70)).save(path)
            info=integrity.inspect_image(path);info['validation']=dict(full=True,level='full',signature=[path.stat().st_size,1,2,3,4],checked_at='2000-01-01T00:00:00Z')
            pages[str(n)]=dict(info,file=path.name,source_name='remote%d.png'%n,source_name_origin='remote',download_ori=False,conversion=dict(target='original',quality=95),original=path.name,original_sha256=info['sha256'],original_info=copy.deepcopy(info),original_retention='same-as-final')
        return dict(gid='123',url='https://example.test/g/123/abcdef1234/',title='example',total=total,pages=pages,metadata=dict(gid='123',total=total,url='https://example.test/g/123/abcdef1234/',title_main='example',title_jpn='example',title_selected='example',tags={'artist':['example artist'],'custom':['custom tag']},tags_raw=['artist:example artist']),known_files={k:v['file'] for k,v in pages.items()},naming={'actual_path':str(root),'field_budget':{'displayed':{'title':'example'}}},complete=True,selected_complete=True,errors={},source_errors={},image_naming={'matched':total},last_verification={'status':'passed'},cleanup={'status':'completed','removed_files':5})

    def test_every_long_term_field_and_transient_exclusion(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root);raw=m.encode(data);stored=json.loads(lzma.decompress(raw));text=lzma.decompress(raw).decode()
            for name in ('signature','validation','quality','known_files','last_verification','actual_path','field_budget','image_naming','removed_files'):
                self.assertNotIn('"'+name+'"',text)
            self.assertLess(len(raw),len(json.dumps(data).encode())/2)
            result=m.decode(raw)
            self.assertEqual(result['metadata']['tags'],data['metadata']['tags'])
            self.assertEqual(result['metadata']['title_main'],result['metadata']['title_jpn'])
            for key,row in data['pages'].items():
                current=result['pages'][key]
                for field in ('file','source_name','source_name_origin','sha256','bytes','size','format','frames','download_ori','original','original_sha256','original_retention'):self.assertEqual(current[field],row[field])
            self.assertEqual(m.encode(result),raw)
            self.assertEqual(set(stored['d']),{'e','a','k','q','o'})

    def test_source_name_omission_is_not_fabricated_remote_name(self):
        with tempfile.TemporaryDirectory() as value:
            data=self.fixture(Path(value),1);row=data['pages']['1'];row['file']='123_000001_original.png';row.pop('source_name');row.pop('source_name_origin')
            result=m.decode(m.encode(data))
            from xeHentai.image_names import source_name
            self.assertEqual(source_name(result['pages']['1'],'123','1'),('original.png','local-fallback'))

    def test_conversion_original_resolution_and_source_retention_exceptions(self):
        with tempfile.TemporaryDirectory() as value:
            data=self.fixture(Path(value));a=data['pages']['1'];a.update(original='.originals/000001.source',original_sha256='b'*64,original_retention='retained',download_ori=True,conversion=dict(target='jpg',quality=80))
            data['pages']['2'].update(original=None,original_sha256='c'*64,original_retention='discarded',conversion=dict(target='png',quality=90))
            result=m.decode(m.encode(data))
            self.assertEqual(result['pages']['1']['conversion'],{'target':'jpg','quality':80});self.assertTrue(result['pages']['1']['download_ori'])
            self.assertEqual(result['pages']['1']['original_info'],{'sha256':'b'*64})
            self.assertEqual(result['pages']['2']['conversion'],{'target':'png'});self.assertEqual(result['pages']['2']['original_retention'],'discarded')
            self.assertFalse(result['pages']['3']['download_ori'])

    def test_page_ranges_custom_titles_legacy_ownership_and_missing_baselines(self):
        with tempfile.TemporaryDirectory() as value:
            data=self.fixture(Path(value));data['download_range']=[(2,2)];data['metadata']['title_selected']='custom title';data['known_files']['9']='legacy.png';del data['pages']['3']
            data['pages']['2'].pop('sha256');data['pages']['2'].pop('original_sha256');data['pages']['2'].pop('original_info')
            result=m.decode(m.encode(data));self.assertEqual(result['title'],'custom title');self.assertEqual(result['download_range'],[[2,2]])
            self.assertFalse(result['complete']);self.assertEqual(result['known_files']['9'],'legacy.png');self.assertNotIn('sha256',result['pages']['2'])

    def test_unknown_library_fields_are_not_silently_lost(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root);legacy=root/m.LEGACY;data['user_note']='keep';legacy.write_text(json.dumps(data))
            before=legacy.read_bytes()
            with self.assertRaisesRegex(ValueError,'unregistered'):m.save(root,data)
            self.assertEqual(legacy.read_bytes(),before);self.assertFalse((root/m.NAME).exists())
            data.pop('user_note');data['pages']['1']['new_field']=1
            with self.assertRaises(ValueError):m.encode(data)

    def test_recursive_original_payload_does_not_regrow_through_cache(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root,1);page=data['pages']['1'];page['original_info']['original_info']=copy.deepcopy(page['original_info'])
            decoded=m.decode(m.encode(data));self.assertEqual(decoded['pages']['1']['original_info'],{'sha256':page['sha256']})
            with VerificationSession(dict(configuration.defaults(),verify_mode='serial',verify_cores=1),None) as session:
                verified=session.remember(root/page['file'],page)
                self.assertEqual(set(verified),set(m.INFO_FIELDS));self.assertNotIn('original_info',session.result(root/page['file']))
                verified['validation']['level']='changed'
                self.assertNotEqual(session.result(root/page['file'])['validation']['level'],'changed')

    def test_crc_truncation_trailing_data_and_decompression_limits(self):
        with tempfile.TemporaryDirectory() as value:
            raw=m.encode(self.fixture(Path(value)));bad=bytearray(raw);bad[len(bad)//2]^=1
            for payload in (bytes(bad),raw[:-5],raw+b'junk'):
                with self.assertRaises((ValueError,lzma.LZMAError)):m.decode(payload)
            bomb=lzma.compress(b' '*((1024*1024)+1))
            with self.assertRaises(ValueError):m.decode(bomb,dict(manifest_max_decoded_mib=1))
            with self.assertRaises(ValueError):m.decode(b'{"v":999}')

    def migration_case(self,root,boundary):
        data=self.fixture(root);legacy=root/m.LEGACY;legacy.write_text(json.dumps(data),encoding='utf-8');expected={k:v['sha256'] for k,v in data['pages'].items()}
        real=m.atomic_bytes
        def interrupted(path,raw):
            if boundary=='before-new' and path.name==m.NAME:raise KeyboardInterrupt()
            real(path,raw)
            if boundary=='after-new' and path.name==m.NAME:raise KeyboardInterrupt()
        with patch.object(m,'atomic_bytes',side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):m.save(root,data)
        loaded=m.load(root);self.assertEqual({k:v['sha256'] for k,v in loaded['pages'].items()},expected)
        m.save(root,loaded);self.assertTrue((root/m.NAME).exists());self.assertFalse(legacy.exists());self.assertFalse((root/m.MIGRATION).exists())
        self.assertFalse(any(p.name.endswith('.tmp') for p in root.iterdir()))
        for row in loaded['pages'].values():self.assertEqual(hashlib.sha256((root/row['file']).read_bytes()).hexdigest(),row['sha256'])

    def test_migration_cancel_before_new_file_preserves_legacy(self):
        with tempfile.TemporaryDirectory() as value:self.migration_case(Path(value),'before-new')

    def test_migration_cancel_after_publish_recovers_both_files(self):
        with tempfile.TemporaryDirectory() as value:self.migration_case(Path(value),'after-new')

    def test_migration_rejects_external_change_and_ambiguous_snapshots(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root);(root/m.LEGACY).write_text(json.dumps(data));(root/m.NAME).write_bytes(m.encode(data))
            with self.assertRaisesRegex(ValueError,'ambiguous'):m.load(root)
            (root/m.NAME).unlink();marker={'version':1,'old':'0'*64,'new':'0'*64};(root/m.MIGRATION).write_text(json.dumps(marker))
            with self.assertRaisesRegex(ValueError,'changed'):m.load(root)

    def test_pending_recovery_state_stays_in_gallery_and_is_removed_on_commit(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root);data['cleanup']={'status':'pending','policy':'converted-only','pending':[dict(path='.originals/000001.source',sha256='a'*64,signature=[1,2,3,4,5],page='1',owners=['1'])],'warnings':['diagnostic']}
            data['pending_original_commits']={'1':{'target':'one.png'}};m.save(root,data)
            self.assertTrue((root/m.STATE).exists());self.assertEqual(m.load(root)['cleanup']['pending'],data['cleanup']['pending'])
            self.assertNotIn('cleanup',json.loads(lzma.decompress((root/m.NAME).read_bytes())))
            data.pop('pending_original_commits');data['cleanup']={'status':'completed'};m.save(root,data)
            self.assertFalse((root/m.STATE).exists());self.assertNotIn('cleanup',m.load(root))

    def test_archives_accept_legacy_and_compressed_but_reject_ambiguity(self):
        with tempfile.TemporaryDirectory() as value:
            data=self.fixture(Path(value))
            for name,raw in ((m.LEGACY,json.dumps(data).encode()),(m.NAME,m.encode(data))):
                stream=io.BytesIO()
                with zipfile.ZipFile(stream,'w') as z:z.writestr(name,raw)
                with zipfile.ZipFile(stream) as z:self.assertEqual(m.load_archive(z)['gid'],'123')
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,'w') as z:z.writestr(m.LEGACY,json.dumps(data));z.writestr(m.NAME,m.encode(data))
            with zipfile.ZipFile(stream) as z:
                with self.assertRaises(ValueError):m.load_archive(z)

    def test_metadata_maintenance_dry_run_is_read_only_and_skips_active_transactions(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root);legacy=root/m.LEGACY;legacy.write_text(json.dumps(data));before={p.name:p.read_bytes() for p in root.iterdir()}
            with patch('PIL.Image.open',side_effect=AssertionError('image read forbidden')),patch('requests.sessions.Session.request',side_effect=AssertionError('HTTP forbidden')):
                rows=m.compact_tree(root,dry_run=True);self.assertEqual(rows[0]['status'],'preview')
                self.assertEqual(before,{p.name:p.read_bytes() for p in root.iterdir()})
                (root/'.xeh-name-migration.json').write_text('{}')
                self.assertEqual(m.compact_tree(root)[0]['status'],'deferred');self.assertEqual(legacy.read_bytes(),before[m.LEGACY])

    def test_old_manifest_real_entry_cancel_then_new_process_uses_local_files(self):
        with tempfile.TemporaryDirectory() as value:self.native_recovery(Path(value))

    def native_recovery(self,root):
        from tests.test_local_priority import LocalPriorityTests
        helper=LocalPriorityTests();folder,hashes=helper.fixture(root);pages={}
        for n in range(1,5):
            name='990001_000001_source1.png' if n==1 else '%06d.png'%n;pages[str(n)]=dict(integrity.inspect_image(folder/name),file=name,source_name='source%d.png'%n)
        (folder/m.LEGACY).write_text(json.dumps(dict(gid='990001',title='old title',total=4,pages=pages)),encoding='utf-8')
        opts=dict(gallery_naming=dict(gallery_name='{title_enriched} {compact_meta}'),name_limits=dict(name_truncate=True,path_max_utf16_units=1000))
        first,events=helper.invoke(root,cancel_directory=True,**opts);self.assertEqual(first.returncode,130,first.stdout+first.stderr)
        self.assertFalse(any('images.example' in e['url'] for e in events))
        second,events=helper.invoke(root,**opts);self.assertEqual(second.returncode,0,second.stdout+second.stderr);self.assertFalse(any('images.example' in e['url'] for e in events))
        files=list(root.glob('*/'+m.NAME));self.assertEqual(len(files),1);loaded=m.load(files[0])
        for key,item in loaded['pages'].items():self.assertEqual(hashlib.sha256((files[0].parent/item['file']).read_bytes()).hexdigest(),hashes[key])
        self.assertFalse(list(root.glob('*/'+m.LEGACY)))

    def test_smb_migration_interrupt_and_native_process_recovery(self):
        parent=os.environ.get('XEH_TEST_SMB_PARENT')
        if not parent:self.skipTest('real SMB parent not provided')
        with integrity.staging_directory(Path(parent),prefix='_manifest-contract-') as value:
            root=Path(value);self.assertEqual(root.resolve().parent,Path(parent).resolve())
            for boundary in ('before-new','after-new'):
                folder=root/boundary;folder.mkdir();self.migration_case(folder,boundary)
            gallery=root/'native';gallery.mkdir();self.native_recovery(gallery)

    def test_original_task_receives_manifest_preferences(self):
        from xeHentai.core import xeHentai
        with patch.object(xeHentai,'load_session',return_value=None):engine=xeHentai()
        engine.cfg.update(manifest_compression_level=0,manifest_max_decoded_mib=32)
        _,guid=engine.add_task('https://e-hentai.org/g/123/abcdef1234/')
        self.assertEqual(engine._all_tasks[guid].config['manifest_compression_level'],0)
        self.assertEqual(engine._all_tasks[guid].config['manifest_max_decoded_mib'],32)
        engine.logger.cleanup()

    def test_corrupt_recovery_state_and_unsafe_paths_are_preserved(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);data=self.fixture(root);m.save(root,data);before=(root/m.NAME).read_bytes()
            (root/m.STATE).write_bytes(b'invalid')
            with self.assertRaises(ValueError):m.save(root,data)
            self.assertEqual((root/m.NAME).read_bytes(),before);self.assertEqual((root/m.STATE).read_bytes(),b'invalid')
            for name in ('../outside.png','C:/outside.png','/outside.png'):
                data['pages']['1']['file']=name
                with self.assertRaises(ValueError):m.encode(data)

    def test_original_cli_compaction_reads_no_images_and_no_credentials(self):
        with tempfile.TemporaryDirectory() as value:
            parent=Path(value);root=parent/'gallery';root.mkdir();data=self.fixture(root);legacy=root/m.LEGACY;legacy.write_text(json.dumps(data),encoding='utf-8')
            config=parent/'profile.py';config.write_text('CONFIG='+repr(dict(paths=dict(dir=str(root),cookie_file='missing-cookie.txt',urls_file='missing-urls.txt'),advanced=dict(runtime_enabled=False,auto_update='off'))),encoding='utf-8')
            wrapper=parent/'entry.py'
            guard="""import io,builtins,socket,requests,runpy,sys
from pathlib import Path

def denied(*args,**kw):raise AssertionError('HTTP forbidden')
requests.sessions.Session.request=denied
socket.socket.connect=denied
real_builtin=builtins.open;real_io=io.open

def guarded(real,file,*args,**kw):
 if isinstance(file,(str,bytes,Path)) and Path(file).suffix.lower() in ('.png','.jpg','.jpeg','.webp','.gif'):raise AssertionError('image reads forbidden')
 return real(file,*args,**kw)
builtins.open=lambda file,*a,**kw:guarded(real_builtin,file,*a,**kw)
io.open=lambda file,*a,**kw:guarded(real_io,file,*a,**kw)
AUDIT_HTTP_BLOCKED=True
assert AUDIT_HTTP_BLOCKED
if __name__=='__main__':runpy.run_path(ENTRY,run_name='__main__')
""".replace('ENTRY',repr(str(REPO/'xeH.py')))
            compile(guard,'HTTP and image guard','exec');wrapper.write_text(guard,encoding='utf-8')
            def invoke(*extra):
                return subprocess.run([sys.executable,str(wrapper),'--config',str(config),'--compact-manifests',*extra],cwd=parent,env=dict(os.environ,PYTHONPATH=str(REPO),PYTHONUTF8='1'),capture_output=True,text=True,encoding='utf-8',timeout=20)
            before={p.name:p.read_bytes() for p in root.iterdir()};preview=invoke('--dry-run');self.assertEqual(preview.returncode,0,preview.stderr)
            self.assertEqual(before,{p.name:p.read_bytes() for p in root.iterdir()})
            result=invoke();self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertFalse(legacy.exists());self.assertTrue((root/m.NAME).exists())
            for name,raw in before.items():
                if name!=m.LEGACY:self.assertEqual((root/name).read_bytes(),raw)

    def test_noop_target_does_not_persist_unapplied_quality(self):
        with tempfile.TemporaryDirectory() as value:
            data=self.fixture(Path(value),1);data['pages']['1']['conversion']={'target':'jpg','quality':95}
            stored=m.pack(data)
            self.assertNotIn('c',stored['p']['1']);self.assertNotIn('c',stored.get('d',{}))
            loaded=m.decode(m.encode(data));self.assertEqual(loaded['pages']['1']['conversion'],{'target':'original'})

    def test_metadata_migration_shares_original_download_root_lock(self):
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);folder=root/'gallery';folder.mkdir();data=self.fixture(folder);legacy=folder/m.LEGACY;legacy.write_text(json.dumps(data));before=legacy.read_bytes()
            with integrity.output_lock(root):
                with self.assertRaises(RuntimeError):m.compact_tree(root)
            self.assertEqual(legacy.read_bytes(),before);self.assertFalse((folder/m.NAME).exists())

    def test_normal_entry_preserves_unknown_legacy_metadata_before_rename(self):
        from tests.test_local_priority import LocalPriorityTests
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);helper=LocalPriorityTests();folder,hashes=helper.fixture(root);pages={}
            for n in range(1,5):
                name='990001_000001_source1.png' if n==1 else '%06d.png'%n
                pages[str(n)]=dict(integrity.inspect_image(folder/name),file=name)
            legacy=folder/m.LEGACY;legacy.write_text(json.dumps(dict(gid='990001',title='old title',total=4,pages=pages,metadata={'user_note':'preserve'})),encoding='utf-8')
            before={p.name:p.read_bytes() for p in folder.iterdir()}
            result,events=helper.invoke(root)
            self.assertNotEqual(result.returncode,0);self.assertFalse(any('images.example' in e['url'] for e in events))
            self.assertEqual(before,{p.name:p.read_bytes() for p in folder.iterdir()})

    def test_update_assembly_and_original_loader_require_manifest_codec(self):
        import importlib.util
        from types import SimpleNamespace
        from xeHentai.updater import updater
        with tempfile.TemporaryDirectory() as value:
            root=Path(value);old=root/'old.zip'
            with zipfile.ZipFile(old,'w') as archive:
                for name in ('integrity.py','verification.py','check_engine.py','naming.py'):archive.writestr('old/xeHentai/'+name,'# old extension')
            with zipfile.ZipFile(old) as archive,patch.object(updater,'SRC_UPDATE_FILE',str(root/'update.zip')):
                with self.assertRaisesRegex(ValueError,'verification extensions'):updater.make_src_update_file(archive,'old/xeHentai',SimpleNamespace(update_id='test'))
            spec=importlib.util.spec_from_file_location('manifest_update_loader',REPO/'xeH.py');loader=importlib.util.module_from_spec(spec);spec.loader.exec_module(loader)
            staged=root/'staged.zip'
            with zipfile.ZipFile(staged,'w') as archive:
                for name in ('integrity.py','verification.py','check_engine.py'):archive.writestr('xeHentai/'+name,'# old extension')
                archive.writestr('info.json',json.dumps({'v':loader.const.SRC_UPDATE_VERSION,'update_id':'test'}))
            before=list(sys.path);stderr=io.StringIO()
            with patch.object(loader,'SRC_UPDATE_FILE',str(staged)),patch('sys.stderr',stderr):loader.load_update()
            self.assertIn('incompatible',stderr.getvalue());self.assertEqual(sys.path,before);self.assertTrue(staged.exists())
