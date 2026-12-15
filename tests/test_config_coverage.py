"""Keep the complete personal and public configuration references in sync.

Run with py -m unittest tests.test_config_coverage -v. Never import the personal file
or include configuration values, paths or source lines in assertion messages.
"""
import ast
import io
import re
import tokenize
import unittest
from pathlib import Path

from xeHentai.configuration import ALIASES

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'xeHentai' / 'config.py'
EXAMPLE = ROOT / 'examples' / 'config.example.py'
PERSONAL = ROOT / 'User' / 'config.py'
PROTECTED = {
    'download_ori': '自动推导',
    'run_directory': '运行时',
    'launcher_joined': '运行时',
    'config_file': '运行时',
    'session_path': '运行时',
}
INHERITED = {'log_path'}
HAN = re.compile(r'[\u4e00-\u9fff]')
MARKER = re.compile(r'^\s*#\s*\[(自动推导|运行时|继承)\]\s+([a-zA-Z_]\w*)\s+(.+)$')


def fields(text, *, schema=False):
    """Use source positions to catch duplicates and associate notes with their group."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise ValueError(f'配置语法错误，第 {exc.lineno} 行') from None
    roots = [n.value for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == 'CONFIG' for t in n.targets)]
    if len(roots) != 1 or not isinstance(roots[0], ast.Dict):
        raise ValueError('需要一个分组的 CONFIG 字典')
    lines = text.splitlines()
    comments = {tok.start[0] for tok in tokenize.generate_tokens(io.StringIO(text).readline)
                if tok.type == tokenize.COMMENT}
    seen, entries, issues = set(), {}, []
    groups = set()

    def record(group, name, kind, has_note):
        key = name if schema else ALIASES.get(group, {}).get(name, name)
        if key in seen:
            issues.append(f'{group}.{key} 重复定义或别名冲突')
        seen.add(key)
        entries[group, key] = kind
        if not schema and not has_note:
            issues.append(f'{group}.{key} 缺少独立的中文说明')

    for section, block in zip(roots[0].keys, roots[0].values):
        if not isinstance(section, ast.Constant) or not isinstance(section.value, str) or not isinstance(block, ast.Dict):
            raise ValueError('配置分组应使用字符串键和字典')
        group = section.value
        if group in groups:
            issues.append(f'{group} 重复分组')
        groups.add(group)
        previous_line = None
        for node in block.keys:
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                raise ValueError(f'{group} 需要字符串字段名')
            notes = []
            for pos in range(node.lineno - 2, block.lineno - 1, -1):
                line = lines[pos].strip()
                if pos + 1 not in comments or not line.startswith('#') or MARKER.match(line):
                    break
                notes.append(line)
            own_line = lines[node.lineno - 1].lstrip().startswith(("'", '"'))
            has_note = own_line and previous_line != node.lineno and HAN.search(''.join(notes))
            record(group, node.value, '赋值', has_note)
            previous_line = node.lineno
        if not schema:
            for number in range(block.lineno + 1, block.end_lineno):
                if number not in comments:
                    continue
                match = MARKER.match(lines[number - 1])
                if match:
                    kind, name, note = match.groups()
                    record(group, name, kind, HAN.search(note))
    return entries, issues


def check(text, defaults):
    actual, issues = fields(text)
    for group, key in sorted(defaults.keys() - actual.keys()):
        issues.append(f'{group}.{key} 缺少字段或说明')
    for group, key in sorted(actual.keys() - defaults.keys()):
        issues.append(f'{group}.{key} 未知、已废弃或分组错误')
    for (group, key), kind in actual.items():
        allowed = {PROTECTED.get(key, '赋值')}
        if key in INHERITED:
            allowed.add('继承')
        if kind not in allowed:
            issues.append(f'{group}.{key} 应使用 {"或".join(sorted(allowed))}')
    return issues


class ConfigCoverageTests(unittest.TestCase):
    def assert_covered(self, path):
        defaults, issues = fields(DEFAULTS.read_text('utf-8-sig'), schema=True)
        self.assertFalse(issues, issues)
        problems = check(path.read_text('utf-8-sig'), defaults)
        self.assertFalse(problems, '\n'.join(problems))

    def test_public_example(self):
        self.assert_covered(EXAMPLE)
        entries, _ = fields(EXAMPLE.read_text('utf-8-sig'))
        # Explicit 'eh.log' would redirect foreground logging outside the run.
        self.assertEqual(entries['logging', 'log_path'], '继承')

    @unittest.skipUnless(PERSONAL.is_file(), '当前检出目录没有本地个人配置')
    def test_local_config(self):
        self.assert_covered(PERSONAL)

    def test_detects_omissions_duplicates_stale_names_and_unsafe_overrides(self):
        defaults = {('download', 'download_ori'): None, ('download', 'download_thread_cnt'): None}
        good = """CONFIG = {
    'download': {
        # [自动推导] download_ori 跟随画质选择
        # 下载线程数
        'download_thread_cnt': 4,
    },
}"""
        self.assertEqual(check(good, defaults), [])
        for bad in (good.replace('# 下载线程数', ''),
                    good.replace('下载线程数', 'threads'),
                    good.replace("'download_thread_cnt': 4,", ''),
                    good.replace('download_thread_cnt', 'old_option'),
                    good.replace("'download':", "'network':"),
                    good.replace('4,', "4,\n        # 重复\n        'threads': 2,"),
                    good.replace('4,', "4,\n        # 重复\n        'download_thread_cnt': 2,"),
                    good.replace('# [自动推导] download_ori 跟随画质选择', "# 直接写入\n        'download_ori': True,")):
            self.assertTrue(check(bad, defaults))
        self.assertTrue(check(good, {**defaults, ('download', 'future_option'): None}))

    def test_runtime_keys_are_notes_and_log_path_can_inherit(self):
        template = """CONFIG = {
    'advanced': {
        # [运行时] session_path 当轮会话路径
    },
    'logging': {
        # [继承] log_path 沿用每轮日志位置
    },
}"""
        defaults = {('advanced', 'session_path'): None, ('logging', 'log_path'): None}
        self.assertEqual(check(template, defaults), [])
        self.assertTrue(check(template.replace('[运行时]', '[继承]'), defaults))
        self.assertTrue(check(template.replace('当轮会话路径', 'session'), defaults))
        self.assertFalse(check(template.replace('# [继承] log_path 沿用每轮日志位置',
                                                "# 外部日志\n        'log_path': 'custom.log',"), defaults))


if __name__ == '__main__':
    unittest.main()
