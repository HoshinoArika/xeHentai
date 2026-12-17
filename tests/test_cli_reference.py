"""The manuals and terminal must cover the same public interface."""
import argparse
from pathlib import Path
import sys
from unittest import TestCase, mock

from xeHentai import cli, configuration


class ReferenceTests(TestCase):
    def test_help_covers_every_public_argument(self):
        parser = cli.build_parser(configuration.defaults())
        missing = [a.dest for a in parser._actions if not a.help]
        self.assertEqual(missing, [])
        output = parser.format_help()
        self.assertIn('512', output)
        self.assertNotIn('--run-directory', output)
        self.assertNotIn('1,2,3,4,5,6,7,8,9,10,11', output)

    def test_each_language_explains_limits_and_omits_private_defaults(self):
        from importlib import import_module
        from tools.cli_reference import PAGES
        profile = configuration.defaults()
        profile.update(dir='private-output-fixture', rpc_secret='private-key-fixture',
                       proxy=['http://private-proxy-fixture:1234'])
        for locale, *_ in PAGES:
            with self.subTest(locale=locale):
                lang = import_module('xeHentai.i18n.' + locale)
                parser = cli.build_parser(profile, lang)
                text = parser.format_help()
                for name in ('private-key-fixture','private-output-fixture','private-proxy-fixture'):
                    self.assertNotIn(name, text)
                for flag, term in (('--image-quality','JPEG'),('--runtime-enabled','BAT'),
                                   ('--check-only','unmapped'),('--background-precheck-enabled','verify_images')):
                    self.assertIn(term, parser._option_string_actions[flag].help)
                for action in parser._actions:
                    for flag in action.option_strings:
                        if action.help == argparse.SUPPRESS:
                            self.assertNotIn(flag, text)
                        else:
                            self.assertIn(flag, text)

    def test_profile_overrides_and_exclusive_groups(self):
        from contextlib import redirect_stderr
        from io import StringIO
        values = configuration.defaults()
        values.update(urls_file='unopened.txt', proxy=['http://old.example.test:9001'])
        profile = (argparse.Namespace(run_directory=None), values, {}, None)
        argv = ['xeH.py','--show-config','--no-urls-file','-p','http://new.example.test:8000',
                '--max-upgrade-images-per-run','unlimited','--max-upgrade-mib-per-run','None',
                '--max-quality-checks-per-run','0','--verify-images','yes','--archive','0']
        with mock.patch.object(sys, 'argv', argv):
            args = cli.parse_opt(profile)
        self.assertIsNone(args.urls_file)
        self.assertEqual(args.proxy, ['http://new.example.test:8000'])
        self.assertEqual((args.max_upgrade_images_per_run, args.max_upgrade_mib_per_run,
                          args.max_quality_checks_per_run), (None, None, 0))
        self.assertTrue(args.verify_images)
        self.assertFalse(args.make_archive)
        for pair in (['--proxy-image','--proxy-image-only'], ['--preview-image-names','--rename-existing']):
            with self.subTest(flags=pair), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as err:
                cli.build_parser(configuration.defaults()).parse_args(pair)
            self.assertEqual(err.exception.code, 2)

    def test_three_published_references_match_parser(self):
        from tools.cli_reference import documents
        root = Path(__file__).resolve().parents[1]
        for readme, path, content in documents():
            with self.subTest(page=path):
                self.assertIn(']('+path+')', (root/readme).read_text(encoding='utf8'))
                self.assertEqual((root/path).read_text(encoding='utf8'), content)

    def test_readme_commands_and_legacy_short_options(self):
        import shlex
        from tools.cli_reference import PAGES
        root = Path(__file__).resolve().parents[1]
        parser = cli.build_parser(configuration.defaults())
        aliases = {'-d':'--dir', '-i':'--interactive', '-a':'--archive', '-o':'--download-ori',
                   '-p':'--proxy', '-f':'--force', '-t':'--thread', '-j':'--jpn-title',
                   '-r':'--rename-ori', '-v':'--verbose', '-l':'--logpath', '-c':'--cookie',
                   '-u':'--username', '-k':'--key', '-h':'--help'}
        for short, long in aliases.items():
            self.assertIn(long, parser._option_string_actions[short].option_strings)
        for _, filename, *_ in PAGES:
            commands = [line for line in (root/filename).read_text(encoding='utf8').splitlines()
                        if line.startswith('python xeH.py ') and line not in ('python xeH.py --version', 'python xeH.py --help')]
            self.assertGreaterEqual(len(commands), 8)
            for command in commands:
                with self.subTest(filename=filename, command=command):
                    parser.parse_args(shlex.split(command)[2:])

    def test_manual_profile_setup_without_launcher(self):
        from tempfile import TemporaryDirectory
        from tools.cli_reference import PAGES
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as temp:
            folder = Path(temp) / 'User'
            folder.mkdir()
            for source, target in [('config.example.py', 'config.py'),
                                   ('naming_aliases.json', 'naming_aliases.local.json')]:
                for _, filename, *_ in PAGES:
                    guide = (root / filename).read_text(encoding='utf8')
                    self.assertIn('examples/' + source, guide)
                    self.assertIn('User/' + target, guide)
                (folder / target).write_bytes((root / 'examples' / source).read_bytes())
            for name in ('cookie.txt', 'urls.txt'):
                (folder / name).touch()
            argv = ['xeH.py', '--config', str(folder / 'config.py'), '--show-config']
            with mock.patch.object(sys, 'argv', argv):
                args = cli.parse_opt()
            self.assertEqual(Path(args.name_aliases_file).resolve(),
                             (folder / 'naming_aliases.local.json').resolve())

    def test_documented_default_switches(self):
        import runpy
        root = Path(__file__).resolve().parents[1]
        guide = (root/'docs/features/SAFE_DOWNLOAD.zh.md').read_text(encoding='utf8')
        template = runpy.run_path(str(root/'examples/config.example.py'))['CONFIG']
        defaults = configuration.defaults()
        self.assertIn('| 自动更新 | %s | %s |' % (defaults['auto_update'], template['advanced']['auto_update']), guide)
        def policy(values):
            return ('开启，' + values['original_backup_policy']) if values['cleanup_temp_after_success'] else '关闭'
        self.assertIn('| 成功后副本清理 | %s | %s |' % (policy(defaults),policy(template['cleanup'])),guide)

    def test_examples_and_defaults(self):
        profile = (argparse.Namespace(run_directory=None), configuration.defaults(), {}, None)
        argv = ['xeH.py','--show-config','--download-range','5-10,15','--verify-level','full',
                '--download-quality','prefer-original','--reencoded-image-policy','accept-standard',
                '--image-format','original','-a','False','--verify-mode','parallel','--verify-cores','4']
        with mock.patch.object(sys,'argv',argv):
            args = cli.parse_opt(profile)
        self.assertEqual(args.download_range, [(5,10),(15,15)])
        self.assertEqual((args.image_format,args.make_archive,args.verify_cores),('original',False,4))
        self.assertEqual(args.reencoded_image_policy,'accept-standard')
        self.assertTrue(args.download_ori)
        self.assertEqual(args.auto_update,'off')
