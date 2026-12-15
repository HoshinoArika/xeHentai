from tests.manifest_test_support import read_manifest_json
import io
import json
import logging
from pathlib import Path
from queue import Queue
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from xeHentai import config, integrity, naming, verification
from xeHentai.task import Task


class NamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.tasks=[]
        self.alias=self.root/'aliases.json'
        self.alias.write_text(json.dumps({'artist':{'artist a':['作者甲']},'group':{'circle a':['社团甲']},
            'parody':{'series a':['系列甲']}}),encoding='utf-8')
        self.opts=dict(gallery_name='{title_enriched} {compact_meta}',name_truncate=True,
            name_truncate_mode='keep-id',name_aliases_file=str(self.alias))

    def tearDown(self):
        for task in self.tasks:
            if hasattr(task,'_verifier'):task._verifier.close()
        naming.invalidate_index(self.root);self.tmp.cleanup()

    def meta(self,**kwargs):
        result=dict(gid='123',title='[社团甲 (作者甲)] 标题 (系列甲) [中国翻訳]',
            gnname='Main title',gjname='Japanese title',tags=['group:circle a','artist:artist a',
            'parody:series a','language:chinese','language:translated'],category='doujinshi',total=3)
        result.update(kwargs);return result

    def make_task(self,meta=None,**overrides):
        cfg={k:v for k,v in vars(config).items() if not k.startswith('_')}
        cfg.update(self.opts);cfg.update(dir=str(self.root));cfg.update(overrides)
        task=Task('https://e-hentai.org/g/123/abcdef1234/',cfg,logging.getLogger('naming'))
        task.meta=self.meta() if meta is None else meta;task.meta['finished']=0
        task._monitor=SimpleNamespace(_exit=lambda unused:False);task.img_q=Queue();task.page_q=Queue()
        self.tasks.append(task);return task

    def test_default_is_exact_original_selected_title(self):
        meta=self.meta();path,decision=naming.gallery_path(self.root,meta)
        self.assertEqual(path.name,meta['title']);self.assertFalse(decision['truncated'])
        self.assertEqual(config.gallery_name,'{title}')

    def test_compact_avoids_confirmed_aliases_and_translation(self):
        fields,ambiguous=naming.values(self.meta(),self.opts)
        self.assertEqual(fields['title_enriched'],self.meta()['title'])
        self.assertEqual(fields['compact_meta'],'[123] [DJ] [3p]');self.assertFalse(ambiguous)

    def test_missing_author_is_added_and_language_is_kept(self):
        fields,_=naming.values(self.meta(title='标题',tags=['artist:artist a','language:japanese','parody:original']),self.opts)
        self.assertEqual(fields['title_enriched'],'[artist a] 标题')
        self.assertEqual(fields['compact_meta'],'[123] [DJ] [ja] [orig] [3p]')

    def test_uncertain_native_credit_is_not_guessed(self):
        fields,unknown=naming.values(self.meta(title='[别名未核对] 标题'),self.opts)
        self.assertEqual(fields['title_enriched'],'[别名未核对] 标题')
        self.assertIn('artist:artist a',unknown)

    def test_multiple_authors_deduplicate_sort_and_preserve_metadata(self):
        meta=self.meta(title='Title',tags=['artist:B','artist:a','artist:A','group:g'])
        fields,_=naming.values(meta,self.opts)
        self.assertEqual(fields['artist'],'a、B');self.assertEqual(fields['artist_count'],'2')
        saved=naming.metadata(meta,'123');self.assertEqual(saved['tags']['artist'],['a','B'])
        self.assertEqual(len(saved['tags_raw']),4)

    def test_multiple_authors_display_limit_does_not_truncate_metadata(self):
        meta=self.meta(title='Title',tags=['artist:a','artist:b','artist:c'])
        fields,_=naming.values(meta,dict(self.opts,name_max_values=1))
        self.assertEqual(fields['artist'],'a 等3人')
        self.assertEqual(naming.metadata(meta,'123')['tags']['artist'],['a','b','c'])

    def test_all_namespaces_and_unknown_namespace_are_retained(self):
        meta=self.meta(tags=[ns+':value' for ns in naming.NAMESPACES]+['future:something'])
        saved=naming.metadata(meta,'123');self.assertEqual(saved['tags']['future'],['something'])
        fields,_=naming.values(meta,self.opts)
        self.assertIn('future:something',fields['tags'])

    def test_metadata_parser_handles_new_and_old_handlers(self):
        body='''<div id="gdc"><a><div>Game CG</div></a></div><div id="gdn"><a>A &amp; B</a></div>
        <td>Posted:</td><td class="gdt2">2026-12-10 12:00</td>
        <a id="ta_artist:one" onclick="return toggle_tagmenu(7,'artist:one',this)">one</a>
        <a id="ta_artist:two" onclick="return toggle_tagmenu('artist:two')">two</a>
        <a id="ta_group:circle_a">circle a</a>'''
        meta=naming.parse_page_metadata(body)
        self.assertEqual(meta['category'],'game cg');self.assertEqual(meta['uploader'],'A & B')
        self.assertEqual(naming.tag_lists(meta)['artist'],['one','two'])
        self.assertEqual(meta['posted'],'2026-12-10 12:00')

    def test_metadata_parser_fallback_numeric_and_legacy(self):
        meta=naming.parse_page_metadata("toggle_tagmenu(77,'artist:a',this);toggle_tagmenu('group:b')")
        self.assertEqual(meta['tags'],['artist:a','group:b'])

    def test_title_language_selection_and_japanese_fallback(self):
        fields,_=naming.values(self.meta(gjname=''),self.opts)
        self.assertEqual(fields['title_jpn'],'Main title')
        task=self.make_task();task.update_meta(dict(gnname='Main',gjname='日本語'))
        self.assertEqual(task.meta['title'],'日本語')
        task.config['jpn_title']=False;task.update_meta(dict(gnname='Main',gjname='日本語'))
        self.assertEqual(task.meta['title'],'Main')

    def test_optional_segment_and_empty_author_directory(self):
        meta=self.meta(title='Title',tags=[])
        path,_=naming.gallery_path(self.root,meta,dict(self.opts,gallery_name='[{artist} - ]{title}'))
        self.assertEqual(path.name,'Title')
        path,_=naming.gallery_path(self.root,meta,dict(self.opts,gallery_name='{artist}/{title}'))
        self.assertEqual(path.relative_to(self.root).as_posix(),'未知作者/Title')

    def test_invalid_templates_and_options_rejected(self):
        for rule in ('{oops}','{title.x}','{title!r}','{title:>10}','../{title}','C:\\{title}','/{title}','a//b'):
            with self.subTest(rule=rule),self.assertRaises(ValueError):naming.settings({'gallery_name':rule})
        for options in ({'name_truncate':'False'},{'name_max_values':-1},{'dir_name_max_utf8_bytes':1},{'gallery_name_conflict':'overwrite'}):
            with self.assertRaises(ValueError):naming.settings(options)

    def test_tag_slashes_do_not_create_directories(self):
        path,_=naming.gallery_path(self.root,self.meta(title='a/b\\c'),{'gallery_name':'{title}'})
        self.assertEqual(path.parent,self.root)

    def test_reserved_windows_names_and_trailing_dots(self):
        for title,expected in (('CON','_CON'),('NUL.txt','_NUL.txt'),('Title. ','Title')):
            path,_=naming.gallery_path(self.root,self.meta(title=title))
            self.assertEqual(path.name,expected)

    def test_long_utf8_name_clips_front_preserving_compact_identity(self):
        path,decision=naming.gallery_path(self.root,self.meta(title='日'*200),self.opts)
        self.assertTrue(decision['truncated']);self.assertNotIn('circle a',path.name)
        self.assertEqual(path.name,'日'*((232-len('… [123] [DJ] [zh-tr] [3p]'.encode()))//3)+'… [123] [DJ] [zh-tr] [3p]')
        self.assertTrue(path.name.endswith('[123] [DJ] [zh-tr] [3p]'))
        self.assertLessEqual(len(path.name.encode('utf-8')),240)
        self.assertLessEqual(naming.units(str(path))+64,240)
        self.assertLessEqual(len((path.name+'.zip.tmp').encode('utf-8')),240)

    def test_prefix_mode_does_not_force_id(self):
        path,_=naming.gallery_path(self.root,self.meta(title='日'*200),dict(self.opts,gallery_name='{title}',name_truncate_mode='prefix'))
        self.assertNotIn('123',path.name);self.assertTrue(path.name.endswith('…'))

    def test_disabled_truncation_errors_instead_of_silent_rename(self):
        with self.assertRaises(ValueError):naming.gallery_path(self.root,self.meta(title='日'*200))

    def test_extreme_suffix_falls_back_to_id(self):
        meta=self.meta(title='日'*200,tags=['parody:'+'x'*400])
        path,_=naming.gallery_path(self.root,meta,self.opts)
        self.assertTrue(path.name.endswith('[123] [DJ] [3p]'));self.assertNotIn('x'*20,path.name);self.assertLessEqual(len(path.name.encode('utf-8')),240)

    def test_filename_extension_and_collision_are_protected(self):
        one=naming.file_name('日'*200+'.webp',self.root,self.opts)
        two=naming.file_name('日'*200+'.webp',self.root,self.opts,collision='-000002-1')
        self.assertTrue(one.endswith('.webp'));self.assertTrue(two.endswith('-000002-1.webp'))
        self.assertNotEqual(one,two)
        for name in (one,two):self.assertLessEqual(len(name.encode('utf-8')),240)

    def test_same_id_in_renamed_nested_folder_is_reused(self):
        folder=self.root/'分类'/'自定义旧名';folder.mkdir(parents=True)
        integrity.atomic_json(folder/integrity.MANIFEST,{'gid':'123','pages':{},'total':3})
        self.assertEqual(integrity.find_gallery(self.root,self.meta(),self.opts),folder)
        self.assertEqual(integrity.find_gallery(self.root,self.meta(),{'gallery_name':'{id}'}),folder)

    def test_name_collision_different_id_and_suffix_strategy(self):
        first=self.root/'constant';first.mkdir()
        integrity.atomic_json(first/integrity.MANIFEST,{'gid':'999'})
        opts=dict(self.opts,gallery_name='constant')
        with self.assertRaises(ValueError):integrity.find_gallery(self.root,self.meta(),opts)
        target=integrity.find_gallery(self.root,self.meta(),dict(opts,gallery_name_conflict='suffix-id'))
        self.assertEqual(target.name,'constant [123]')
        task=self.make_task(gallery_name='constant',gallery_name_conflict='suffix-id')
        self.assertEqual(Path(task.get_fpath()),target)
        self.assertFalse(task._naming_decision['reused'])

    def test_duplicate_identity_is_rejected(self):
        for name in ('one','two'):
            folder=self.root/name;folder.mkdir();integrity.atomic_json(folder/integrity.MANIFEST,{'gid':'123'})
        with self.assertRaises(ValueError):integrity.find_gallery(self.root,self.meta(),self.opts)

    def test_cli_new_options_and_default(self):
        from xeHentai.cli import parse_opt
        with patch.object(sys,'argv',['xeH.py']):self.assertEqual(parse_opt().gallery_name,'{title}')
        with patch.object(sys,'argv',['xeH.py','--gallery-name','{id}','--name-truncate','True','--name-truncate-mode','keep-id']):
            args=parse_opt();self.assertEqual(args.gallery_name,'{id}');self.assertTrue(args.name_truncate)

    def test_invalid_rpc_naming_config_keeps_previous_config(self):
        from xeHentai.core import xeHentai
        core=xeHentai();old=core.cfg['gallery_name']
        with self.assertRaises(ValueError):core.update_config(gallery_name='{oops}')
        self.assertEqual(core.cfg['gallery_name'],old)

    def test_naming_applies_with_verification_disabled(self):
        task=self.make_task(verify_images=False,gallery_name='{id}')
        self.assertEqual(Path(task.get_fpath()).name,'123')

    def test_manifest_preserves_metadata_and_actual_naming(self):
        task=self.make_task();task.scan_downloaded()
        raw=Path(verification.raw_path(task,1));Image.new('RGB',(20,20)).save(raw,format='PNG')
        task.renamed_map[1]='source.png';task.set_fid_finished(1)
        data=read_manifest_json(Path(task.get_fpath())/integrity.MANIFEST)
        self.assertEqual(data['metadata']['tags']['artist'],['artist a'])
        self.assertEqual(data['metadata']['title_selected'],task.meta['title'])
        self.assertNotIn('naming',data)
        self.assertEqual(task._naming_decision['actual_path'],task.get_fpath())

    def test_truncated_original_names_do_not_overwrite_each_other(self):
        task=self.make_task(rename_ori=True);task.scan_downloaded()
        for fid in (1,2):
            raw=Path(verification.raw_path(task,fid));Image.new('RGB',(20,20),(fid,0,0)).save(raw,format='PNG')
            task.renamed_map[fid]='日'*180+str(fid)+'.png';task.set_fid_finished(fid)
        pages=task._verification['pages']
        self.assertNotEqual(pages['1']['file'],pages['2']['file'])
        self.assertEqual(len(integrity.verify_manifest(Path(task.get_fpath()),dict(task._verification,total=2))[0]),2)

    def test_legacy_rename_collision_with_truncation_keeps_two_files(self):
        task=self.make_task(meta=self.meta(total=2),verify_images=False,rename_ori=True)
        folder=Path(task.get_fpath());folder.mkdir(parents=True)
        for fid in (1,2):
            Image.new('RGB',(20,20),(fid,0,0)).save(folder/task.get_fidpad(fid))
            task.renamed_map[fid]='日'*180+str(fid)+'.png'
        task.rename_fname()
        files=list(folder.glob('*.png'))
        self.assertEqual(len(files),2)
        self.assertNotEqual(files[0].name,files[1].name)
        self.assertTrue(any('(1).png' in file.name for file in files))

    def test_nested_gallery_archiving_and_restore(self):
        task=self.make_task(meta=self.meta(total=1),gallery_name='分类/{title_enriched} {compact_meta}')
        task.scan_downloaded();raw=Path(verification.raw_path(task,1));Image.new('RGB',(20,20)).save(raw,format='PNG')
        task.renamed_map[1]='source.png';task.set_fid_finished(1);task.rename_fname()
        archive=Path(task.make_archive(remove=True));self.assertTrue(archive.exists())
        self.assertFalse(Path(task.get_fpath()).exists())
        resumed=self.make_task(meta=self.meta(total=1),gallery_name='{id}',make_archive=True);resumed.scan_downloaded()
        self.assertEqual(resumed.get_fid_unfinished(),[])


if __name__=='__main__':unittest.main()
