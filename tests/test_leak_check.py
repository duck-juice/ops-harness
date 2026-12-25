"""유출 검사기(tools/leak_check.py) 시험.

양성 예시는 실행 중에 문자열을 이어 붙여 만든다. 그래야 이 파일 본문이 검사에 걸리지 않는다.
차단 목록 값도 이 파일 안의 합성 값(실제 개인 값 아님)이고 임시 폴더에만 쓴다.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / 'tools' / 'leak_check.py'
GIT = '/usr/bin/git'
PUBLIC_DIRS = ('bin', 'lib', 'tests', 'skills', 'templates', 'tools', 'evals', 'docs', 'plugins', '.claude-plugin', '.github')
PUBLIC_ROOT_FILES = ('README.md', 'README.ko.md', 'LICENSE', 'VERSION', '.gitignore', 'requirements.txt', 'requirements-dev.txt')
OWNED_DIRS = ('tools', 'evals', 'docs', 'templates/hub', 'plugins', '.claude-plugin', '.github')
OWNED_FILES = ('README.md', 'README.ko.md', 'LICENSE', 'VERSION', '.gitignore', 'requirements.txt', 'requirements-dev.txt', 'tests/test_leak_check.py', 'templates/registry.example.yaml')

# 검증 복사본처럼 tools/가 없는 곳에서는 이 파일의 시험을 건너뛴다(가져오기에서 실패하지 않는다).
needs_tool = unittest.skipUnless(TOOL.is_file() and (REPO / 'lib' / 'layout.defaults').is_file(), 'tools/leak_check.py is not part of this copy')
leak_check = None
if TOOL.is_file():
    spec = importlib.util.spec_from_file_location('leak_check_under_test', TOOL)
    leak_check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(leak_check)


def j(*parts):
    return ''.join(parts)


# 합성 양성 예시(모두 이어 붙여 만든다).
HOME_PATH = j('/Us', 'ers/', 'some', 'one-else/notes')
LINUX_HOME = j('/ho', 'me/', 'runner1/work')
LIBRARY_PATH = j('/Lib', 'rary/Logs/', 'SomeApp')
EMAIL = j('person', '@', 'corp', '.test')
IPV4 = '.'.join(('10', '1', '2', '3'))
IPV4_PUBLIC = '.'.join(('8', '8', '4', '4'))
IPV4_CGNAT = '.'.join(('100', '100', '1', '2'))
IPV6 = j('fd7a:115c', ':a1e0::1')
MAC = j('aa:bb:cc', ':dd:ee:ff')
HOST = j('my-box', '.lo', 'cal')
HOST_TS = j('node1', '.ts', '.net')
HOST_WORD = j('tail', 'net')
LABEL = j('com.', 'acme.', 'agent')
SECRET_SK = j('sk-', 'q7w8e9r0' * 3)
SECRET_GH = j('gh', 'p_', 'A' * 24)
SECRET_AWS = j('AK', 'IA', 'B' * 16)
SECRET_KEY = j('-----BEGIN ', 'RSA ', 'PRIVATE KEY-----')
SECRET_JWT = j('ey', 'J', 'a' * 12, '.', 'ey', 'J', 'b' * 12)
LONG_HEX = 'a1' * 20
TASK_ID = j('task', '_', 'deadbeef12')
UUID = j('00000000', '-1234-5678-9abc-', 'def012345678')
HASH_SAMPLE = j('fedc', 'ba9')
LAYOUT_REAL = j('workspace/', 'project/', 'realname')
DATE_SAMPLE = j('2025', '-01-', '01')
DECISION_SAMPLE = j('HUB-D', '-5001')
CHAT_ID = j('C0', 'ABC12345', 'X')
SPEC_NO = j('R-5', '.6.', '2')


def noreply(handle):
    return j('1234+', handle, '@users.', 'noreply.', 'github.com')


def run_tool(*args, env=None, cwd=None):
    environment = dict(os.environ)
    environment.pop('OPS_LEAK_BLOCKLIST', None)
    if env:
        environment.update(env)
    return subprocess.run([sys.executable, '-B', str(TOOL)] + [str(a) for a in args], capture_output=True, text=True,
                          env=environment, cwd=cwd, timeout=120)


def put(root, relative, text='', binary=False):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        path.write_bytes(text)
    else:
        path.write_text(text, encoding='utf-8')
    return path


def chunk(data):
    return bytes([len(data)]) + data


def gif(extra=b'', delay=8):
    """A 1x1 looping GIF, with extra blocks before its picture."""
    return (b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff\x21\xff' + chunk(b'NETSCAPE2.0') + b'\x03\x01\x00\x00\x00' + extra
            + b'\x21\xf9\x04\x00' + bytes([delay]) + b'\x00\x00\x00\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b')


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='leak-test-')
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.tree = self.base / 'tree'
        self.tree.mkdir()
        self.outside = self.base / 'outside'
        self.outside.mkdir()
        self.allow = put(self.outside, 'allow.txt', '# 빈 허용 목록\n')

    def scan(self, *extra, tree=None):
        return run_tool('--tree', tree or self.tree, '--allow-no-blocklist', '--allow-file', self.allow, *extra)

    def blocklist(self, *lines):
        return put(self.outside, 'blocklist.txt', '# 합성 차단 목록\n' + '\n'.join(lines) + '\n')

    def scan_blocked(self, *lines, tree=None, extra=()):
        path = self.blocklist(*lines)
        return run_tool('--tree', tree or self.tree, '--blocklist', path, '--require-blocklist', '--allow-file', self.allow, *extra)

    def assertFlags(self, result, level, rule, path=None):
        wanted = '%s %s ' % (level, rule)
        lines = [l for l in result.stdout.splitlines() if l.startswith(wanted) and (path is None or (' ' + path + ':') in l or (' ' + path + ' ') in l)]
        self.assertTrue(lines, 'missing %s%s in:\n%s' % (wanted, ' ' + path if path else '', result.stdout))
        return lines


@needs_tool
class ShapeRuleTests(Base):
    CASES = (
        ('home_path', HOME_PATH), ('home_path', LINUX_HOME), ('user_library_path', LIBRARY_PATH), ('email', EMAIL),
        ('ipv4', IPV4), ('ipv4', IPV4_PUBLIC), ('ipv4', IPV4_CGNAT), ('ipv6_mac', IPV6), ('ipv6_mac', MAC),
        ('host_shape', HOST), ('host_shape', HOST_TS), ('host_shape', HOST_WORD), ('launchd_label', LABEL),
        ('secret', SECRET_SK), ('secret', SECRET_GH), ('secret', SECRET_AWS), ('secret', SECRET_KEY), ('secret', SECRET_JWT),
        ('long_hex', LONG_HEX), ('orchestration_id', TASK_ID), ('orchestration_id', UUID),
        ('short_hash', j('commit ', HASH_SAMPLE)), ('short_hash', j('git:', HASH_SAMPLE)), ('short_hash', j('base@', HASH_SAMPLE)),
        ('real_layout_path', LAYOUT_REAL), ('real_decision_id', DECISION_SAMPLE),
    )

    def test_each_positive_fails_with_line_number_and_masked_sample(self):
        for index, (rule, sample) in enumerate(self.CASES):
            with self.subTest(rule=rule, sample=index):
                root = self.base / ('case%d' % index)
                root.mkdir()
                put(root, 'notes.md', 'first line\nvalue: %s end\n' % sample)
                result = self.scan(tree=root)
                self.assertEqual(result.returncode, 1, result.stdout)
                line = self.assertFlags(result, 'FAIL', rule, 'notes.md')[0]
                self.assertIn('notes.md:2 ', line)
                self.assertNotIn(sample, result.stdout)

    def test_synthetic_values_pass(self):
        ok = [
            j('/Us', 'ers/example-user/ops'), j('/Us', 'ers/user/x'), j('/Us', 'ers/<이름>/ops'), 'user@example.com', 'a@mail.example.org',
            'x@host.invalid', '192.0.2.10', '198.51.100.7', '203.0.113.9', '127.0.0.1', '0.0.0.0', '2001:db8::1',
            '00:00:5E:00:53:01', 'com.example.ops-scan', 'com.apple.python', 'commit abc1234', 'git:deadbeef', '@cafe123', 'git:1234567', 'commit 0123abc',
            'workspace/project/alpha', 'workspace/vault/beta/notes', 'workspace/project/<이름>', 'self.home', 'Path.home()',
            'HUB-D-0001', 'HUB-D-9999', '2030-01-01', 'a' * 39, 'version 6.0.3', 'sk-short', 'task_xyz',
        ]
        put(self.tree, 'ok.md', '\n'.join(ok) + '\n')
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('FAIL 0, WARN 0', result.stdout)

    def test_warn_rules_do_not_change_exit_code(self):
        put(self.tree, 'warn.md', '\n'.join((DATE_SAMPLE, CHAT_ID, SPEC_NO)) + '\n')
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stdout)
        for rule in ('real_date', 'chat_id_shape', 'spec_number'):
            self.assertFlags(result, 'WARN', rule, 'warn.md')
        self.assertIn('FAIL 0, WARN 3', result.stdout)

    def test_decision_number_outside_synthetic_set_fails(self):
        for number in ('5002', '5001', '7777'):
            with self.subTest(number=number):
                root = self.base / ('dec' + number)
                root.mkdir()
                put(root, 'a.md', j('see HUB-D', '-', number, '\n'))
                result = self.scan(tree=root)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertFlags(result, 'FAIL', 'real_decision_id', 'a.md')
                self.assertNotIn(number, result.stdout)

    def test_real_date_in_file_name_is_reported(self):
        put(self.tree, 'notes-%s.md' % DATE_SAMPLE, 'ok\n')
        result = self.scan()
        self.assertFlags(result, 'WARN', 'real_date', 'notes-%s.md' % DATE_SAMPLE)

    def test_path_strings_are_scanned(self):
        put(self.tree, 'dir/%s-x.md' % HOST_WORD, 'ok\n')
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'host_shape')

    def test_non_utf8_file_fails(self):
        put(self.tree, 'blob.dat', b'\xff\xfe\x00bad', binary=True)
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'binary-or-non-utf8', 'blob.dat')


@needs_tool
class JsonTests(Base):
    def test_unicode_escaped_value_is_decoded_and_rechecked(self):
        escaped = ''.join('\\u%04x' % ord(c) for c in HOME_PATH)
        put(self.tree, 'meta.json', '{"note": "%s"}\n' % escaped)
        raw = (self.tree / 'meta.json').read_text()
        self.assertNotIn('Us' + 'ers', raw)
        result = self.scan()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertFlags(result, 'FAIL', 'home_path', 'meta.json')

    def test_keys_and_nested_values_are_checked(self):
        escaped = ''.join('\\u%04x' % ord(c) for c in EMAIL)
        put(self.tree, 'meta.json', '{"%s": [{"a": ["x"]}], "k": {"v": "%s"}}\n' % (escaped, escaped))
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'email', 'meta.json')

    def test_clean_json_passes_and_bad_json_is_text_only(self):
        put(self.tree, 'a.json', '{"x": "ok"}\n')
        put(self.tree, 'b.json', '{broken\n')
        self.assertEqual(self.scan().returncode, 0)

    def test_escaped_blocklist_value_is_found(self):
        escaped = ''.join('\\u%04x' % ord(c) for c in 'zorgblat')
        put(self.tree, 'meta.json', '{"n": "%s"}\n' % escaped)
        result = self.scan_blocked('zorgblat')
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'blocklist', 'meta.json')


@needs_tool
class ForbiddenFileTests(Base):
    def test_names_anywhere(self):
        for relative in ('sub/x.plist', 'a/evidence/log.txt', 'sub/labels_observed.json', 'sub/labels_oracle.json',
                         'pkg/__pycache__/x.txt', 'sub/mod.pyc', 'sub/.DS_Store'):
            put(self.tree, relative, 'ok\n')
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        for relative in ('sub/x.plist', 'a/evidence', 'sub/labels_observed.json', 'sub/labels_oracle.json', 'pkg/__pycache__', 'sub/mod.pyc', 'sub/.DS_Store'):
            self.assertFlags(result, 'FAIL', 'forbidden_file', relative)

    def test_root_hub_files_fail_but_nested_same_names_do_not(self):
        defaults = leak_check.read_defaults()
        names = [defaults['executor'].replace('{state_dir}/', '').rsplit('/', 1)[-1],
                 defaults['registry'].rsplit('/', 1)[-1], defaults['config'].rsplit('/', 1)[-1]]
        for name in names:
            put(self.tree, name, 'x\n')
            put(self.tree, 'templates/' + name, 'x\n')
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        for name in names:
            self.assertFlags(result, 'FAIL', 'forbidden_file', name)
            self.assertEqual([l for l in result.stdout.splitlines() if ' templates/%s' % name in l], [])

    def test_state_folder_and_hub_data_path(self):
        defaults = leak_check.read_defaults()
        state = defaults['state_dir']
        put(self.tree, state + '/note.txt', 'x\n')
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'forbidden_file', state)

    def test_override_file_at_root(self):
        put(self.tree, '.ops-layout', 'tmp_dir=scratch\n')
        result = self.scan()
        self.assertFlags(result, 'FAIL', 'forbidden_file', '.ops-layout')

    def test_root_records_are_skipped_in_tree_mode_and_nested_ones_are_fine(self):
        for name in ('AGENTS.md', 'CONTEXT.md', 'CONTEXT.archive.md', 'DECISIONS.md', 'SESSION_LOG.md', 'SESSION_LOG-archive-x.md'):
            put(self.tree, name, 'value %s\n' % HOME_PATH)
        put(self.tree, '_private/secret.md', 'value %s\n' % HOME_PATH)
        put(self.tree, '.git/config', 'url = %s\n' % EMAIL)
        put(self.tree, 'templates/hub/AGENTS.md', 'plain\n')
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_nested_record_names_are_still_scanned(self):
        put(self.tree, 'docs/AGENTS.md', 'value %s\n' % HOME_PATH)
        self.assertEqual(self.scan().returncode, 1)


@needs_tool
class SymlinkTests(Base):
    def test_relative_symlink_fails(self):
        put(self.tree, 'real.md', 'ok\n')
        os.symlink('real.md', self.tree / 'link.md')
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'symlink', 'link.md')

    def test_absolute_target_and_directory_links_fail(self):
        os.symlink(HOME_PATH, self.tree / 'abs-link')
        (self.tree / 'sub').mkdir()
        os.symlink('sub', self.tree / 'dir-link')
        result = self.scan()
        self.assertEqual(result.returncode, 1)
        lines = self.assertFlags(result, 'FAIL', 'symlink', 'abs-link')
        self.assertTrue(any('absolute target' in l for l in lines))
        self.assertFlags(result, 'FAIL', 'symlink_target:home_path', 'abs-link')
        self.assertFlags(result, 'FAIL', 'symlink', 'dir-link')


@needs_tool
class BlocklistTests(Base):
    def test_plain_value_case_insensitive_word_boundary(self):
        put(self.tree, 'a.md', 'x Zorgblat y\nzorgblats\nprefix-zorgblat\nzorgblat_x\n(zorgblat).\n')
        result = self.scan_blocked('zorgblat')
        self.assertEqual(result.returncode, 1)
        hits = [l for l in result.stdout.splitlines() if l.startswith('FAIL blocklist')]
        self.assertEqual(len(hits), 2, result.stdout)
        self.assertTrue(any('a.md:1 ' in l for l in hits))
        self.assertTrue(any('a.md:5 ' in l for l in hits))

    def test_normalization_forms_both_match(self):
        value = unicodedata.normalize('NFC', 'café-term'.replace('é', 'é'))
        nfd = unicodedata.normalize('NFD', value)
        self.assertNotEqual(value, nfd)
        for index, text in enumerate((value, nfd)):
            root = self.base / ('norm%d' % index)
            root.mkdir()
            put(root, 'a.md', 'see %s now\n' % text)
            result = self.scan_blocked(value, tree=root)
            self.assertEqual(result.returncode, 1, (index, result.stdout))

    def test_korean_value_matches_inside_particles(self):
        put(self.tree, 'a.md', '이름은 가나다라는 사람\n')
        result = self.scan_blocked('가나다라')
        self.assertEqual(result.returncode, 1)

    def test_value_is_masked_in_output(self):
        put(self.tree, 'a.md', 'a Zorgblat b\n')
        result = self.scan_blocked('zorgblat')
        text = result.stdout + result.stderr
        self.assertNotIn('zorgblat', text.lower())
        self.assertIn('Z******t(8)', text)

    def test_ctx_value_matches_only_in_context(self):
        miss = ['the widget is fine', 'widgets everywhere', 'a widget-like thing', 'my_widget_x', 'widget.py', 'x = widget_count']
        put(self.tree, 'miss.md', '\n'.join(miss) + '\n')
        result = self.scan_blocked('ctx:widget')
        self.assertEqual(result.returncode, 0, result.stdout)
        hit = {
            'seg.md': 'see ' + j('workspace/', 'project/') + 'widget/notes\n',
            'seg2.md': 'run widget/bin now\n',
            'quote.md': 'units = [\'widget\']\n',
            'dq.md': 'x = "widget"\n',
            'name.md': 'name: widget\n',
            'unit.md': 'unit=widget extra\n',
            'cli.md': 'ops context widget --json\n',
            'flag.md': 'run --unit widget\n',
        }
        for name, text in hit.items():
            root = self.base / ('ctx-' + name)
            root.mkdir()
            put(root, name, text)
            with self.subTest(name=name):
                self.assertEqual(self.scan_blocked('ctx:widget', tree=root).returncode, 1, text)

    def test_ctx_match_in_path_segment_of_a_file_name(self):
        put(self.tree, 'widget/notes.md', 'ok\n')
        result = self.scan_blocked('ctx:widget')
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'blocklist')

    def test_comments_and_blank_lines_are_ignored(self):
        put(self.tree, 'a.md', 'zorgblat\n')
        result = self.scan_blocked('', '# zorgblat', '   ')
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_blocklist_inside_scanned_tree_is_rejected(self):
        inside = put(self.tree, 'blocklist.txt', 'zorgblat\n')
        result = run_tool('--tree', self.tree, '--blocklist', inside, '--require-blocklist', '--allow-file', self.allow)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn('zorgblat', result.stdout + result.stderr)

    def test_blocklist_from_environment(self):
        put(self.tree, 'a.md', 'zorgblat\n')
        path = self.blocklist('zorgblat')
        result = run_tool('--tree', self.tree, '--require-blocklist', '--allow-file', self.allow, env={'OPS_LEAK_BLOCKLIST': str(path)})
        self.assertEqual(result.returncode, 1)


@needs_tool
class ExitCodeTests(Base):
    def test_zero_one_two_three(self):
        put(self.tree, 'a.md', 'clean\n')
        self.assertEqual(self.scan().returncode, 0)
        put(self.tree, 'b.md', EMAIL + '\n')
        self.assertEqual(self.scan().returncode, 1)
        self.assertEqual(run_tool('--tree', self.base / 'missing', '--allow-no-blocklist').returncode, 2)
        self.assertEqual(run_tool().returncode, 2)
        missing = self.outside / 'nope.txt'
        self.assertEqual(run_tool('--tree', self.tree, '--blocklist', missing, '--require-blocklist', '--allow-file', self.allow).returncode, 3)

    def test_missing_blocklist_warns_and_never_looks_like_a_pass(self):
        put(self.tree, 'a.md', 'clean\n')
        result = run_tool('--tree', self.tree, '--allow-file', self.allow)
        self.assertEqual(result.returncode, 0)
        self.assertIn('개인 차단 목록 미적용', result.stderr)
        self.assertIn('차단 목록 not-applied', result.stdout)
        result = self.scan()
        self.assertIn('개인 차단 목록 미적용', result.stderr)

    def test_applied_blocklist_is_reported(self):
        put(self.tree, 'a.md', 'clean\n')
        result = self.scan_blocked('zorgblat', 'ctx:widget')
        self.assertEqual(result.returncode, 0)
        self.assertIn('차단 목록 applied(2)', result.stdout)
        self.assertEqual(result.stderr, '')

    def test_conflicting_blocklist_flags_are_a_usage_error(self):
        result = run_tool('--tree', self.tree, '--require-blocklist', '--allow-no-blocklist', '--allow-file', self.allow)
        self.assertEqual(result.returncode, 2)

    def test_json_output(self):
        put(self.tree, 'a.md', 'x ' + EMAIL + '\n')
        result = self.scan('--json')
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual(data['summary']['fail'], 1)
        self.assertEqual(data['findings'][0]['rule'], 'email')
        self.assertNotIn(EMAIL, result.stdout)


@needs_tool
class AllowListTests(Base):
    def test_allow_entry_suppresses_only_matching_path_and_rule(self):
        put(self.tree, 'docs/a.md', 'addr ' + IPV4 + '\n')
        put(self.tree, 'docs/b.md', 'mail ' + EMAIL + '\n')
        allow = put(self.outside, 'allow2.txt', '# 합성 값만\ndocs/*.md\tipv4\t합성 예시 주소\n')
        result = run_tool('--tree', self.tree, '--allow-no-blocklist', '--allow-file', allow)
        self.assertEqual(result.returncode, 1)
        self.assertIn('허용 1', result.stdout)
        self.assertFlags(result, 'FAIL', 'email', 'docs/b.md')
        self.assertEqual([l for l in result.stdout.splitlines() if l.startswith('FAIL ipv4')], [])

    def test_wildcard_rule_and_exit_zero(self):
        put(self.tree, 'docs/a.md', 'addr ' + IPV4 + ' ' + EMAIL + '\n')
        allow = put(self.outside, 'allow3.txt', 'docs/a.md\t*\t합성\n')
        result = run_tool('--tree', self.tree, '--allow-no-blocklist', '--allow-file', allow)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_malformed_allow_file_is_a_usage_error(self):
        put(self.tree, 'a.md', 'ok\n')
        for text in ('docs/a.md\tipv4\n', 'docs/a.md\tipv4\t\n', 'only one field\n'):
            allow = put(self.outside, 'bad.txt', text)
            result = run_tool('--tree', self.tree, '--allow-no-blocklist', '--allow-file', allow)
            self.assertEqual(result.returncode, 2, text)

    def test_an_allowed_address_is_that_address_in_that_file_only(self):
        # The second address has the same first letter, last letter and length, so both are masked alike.
        shown, twin = EMAIL, EMAIL.replace('person', 'parson')
        self.assertEqual(leak_check.mask(shown), leak_check.mask(twin))
        allow = put(self.outside, 'one.txt', ''.join('%s\temail=%s\t공개 연락처\n' % (path, leak_check.email_digest(shown))
                                                      for path in ('LICENSE', 'meta/plugin.json')))
        escaped = twin.replace('@', j('\\u00', '40'))
        cases = (('the address in its files', {'LICENSE': shown, 'meta/plugin.json': '{"email": "%s"}' % shown}, None),
                 ('the address in another file', {'LICENSE': shown, 'docs/a.md': shown}, 'docs/a.md'),
                 ('the same name in another folder', {'docs/LICENSE': shown}, 'docs/LICENSE'),
                 ('another address in the file', {'LICENSE': twin}, 'LICENSE'),
                 ('both on one line', {'LICENSE': shown + ' ' + twin}, 'LICENSE'),
                 ('a longer address around it', {'LICENSE': 'x' + shown}, 'LICENSE'),
                 ('another address in JSON', {'meta/plugin.json': '{"email": "%s", "x": "%s"}' % (shown, twin)}, 'meta/plugin.json'),
                 ('another address escaped in JSON', {'meta/plugin.json': '{"email": "%s", "x": "%s"}' % (shown, escaped)}, 'meta/plugin.json'))
        for number, (what, files, caught) in enumerate(cases):
            tree = self.base / ('case%d' % number)
            for path, text in files.items():
                put(tree, path, text + '\n')
            for extra in ((), ('--json',)):
                with self.subTest(what=what, extra=extra):
                    result = run_tool('--tree', tree, '--allow-no-blocklist', '--allow-file', allow, *extra)
                    self.assertEqual(result.returncode, 1 if caught else 0, result.stdout)
                    self.assertNotIn(leak_check.email_digest(twin), result.stdout)
                    if caught and not extra:
                        self.assertFlags(result, 'FAIL', 'email', caught)

    def test_an_address_entry_needs_an_exact_path_and_a_fingerprint(self):
        put(self.tree, 'a.md', 'ok\n')
        digest = leak_check.email_digest(EMAIL)
        for path, rule in (('*', 'email=' + digest), ('docs/?.md', 'email=' + digest), ('a.md', 'email=' + digest[:31]), ('a.md', 'email='),
                           ('a.md', 'ipv4=' + digest)):
            with self.subTest(path=path, rule=rule):
                allow = put(self.outside, 'bad-address.txt', '%s\t%s\t이유\n' % (path, rule))
                self.assertEqual(run_tool('--tree', self.tree, '--allow-no-blocklist', '--allow-file', allow).returncode, 2)

    def test_an_allowed_binary_is_those_bytes_at_that_path_only(self):
        data, changed = gif(), gif(delay=9)
        entry = 'docs/a.gif\tbinary=%s\t영상\n' % leak_check.binary_digest(data)
        cases = (('the same bytes at the path', {'docs/a.gif': data}, entry, None),
                 ('other bytes at the path', {'docs/a.gif': changed}, entry, 'docs/a.gif'),
                 ('the same bytes at another path', {'docs/a.gif': data, 'docs/b.gif': data}, entry, 'docs/b.gif'),
                 ('the same name in another folder', {'a.gif': data}, entry, 'a.gif'),
                 ('no entry', {'docs/a.gif': data}, '# 없음\n', 'docs/a.gif'),
                 ('an entry for every rule', {'docs/a.gif': data}, 'docs/a.gif\t*\t영상\n', 'docs/a.gif'))
        for number, (what, files, text, caught) in enumerate(cases):
            tree = self.base / ('binary%d' % number)
            for path, content in files.items():
                put(tree, path, content, binary=True)
            allow = put(self.outside, 'binary%d.txt' % number, text)
            with self.subTest(what=what):
                result = run_tool('--tree', tree, '--allow-no-blocklist', '--allow-file', allow)
                self.assertEqual(result.returncode, 1 if caught else 0, result.stdout)
                self.assertEqual([line.split()[1:3] for line in result.stdout.splitlines() if line.startswith('FAIL')],
                                 [['binary-or-non-utf8', caught]] if caught else [])

    def test_a_binary_entry_needs_an_exact_path_and_the_whole_fingerprint(self):
        put(self.tree, 'a.gif', gif(), binary=True)
        digest = leak_check.binary_digest(gif())
        for path, rule in (('a.gif', 'binary-or-non-utf8'), ('a.gif', 'binary='), ('a.gif', 'binary=' + digest[:32]),
                           ('a.gif', 'binary=' + digest[:-1]), ('*.gif', 'binary=' + digest), ('?.gif', 'binary=' + digest)):
            with self.subTest(path=path, rule=rule):
                allow = put(self.outside, 'bad-binary.txt', '%s\t%s\t이유\n' % (path, rule))
                self.assertEqual(run_tool('--tree', self.tree, '--allow-no-blocklist', '--allow-file', allow).returncode, 2)

    def test_text_inside_an_allowed_binary_is_still_checked(self):
        value = 'Secret-Unit'
        comment = b'\x21\xfe' + chunk(value.encode()) + b'\x00'
        application = b'\x21\xff' + chunk(b'XMP DataXMP') + chunk(b'by ' + value.encode()) + b'\x00'
        mail = b'\x21\xfe' + chunk(EMAIL.encode()) + b'\x00'
        cases = (('nothing', gif(), None), ('a comment', gif(comment), 'blocklist'), ('an application block', gif(application), 'blocklist'),
                 ('an address in a comment', gif(mail), 'email'), ('text after the end', gif() + b' ' + value.encode(), 'blocklist'),
                 ('a value right after the block header', gif(b'\x21\xff' + chunk(b'XMP DataXMP') + chunk(value.encode()) + b'\x00'), 'blocklist'),
                 ('a value cut after the block header', gif(b'\x21\xff' + chunk(b'XMP DataXMP') + chunk(b'Secret-') + chunk(b'Unit') + b'\x00'), 'blocklist'),
                 ('an address in a loop block', gif(b'\x21\xff' + chunk(b'NETSCAPE2.0') + b'\x03\x01\x00\x00' + chunk(EMAIL.encode()) + b'\x00'), 'email'),
                 ('an address in a timing block', gif(b'\x21\xf9' + chunk(EMAIL.encode()) + b'\x00'), 'email'),
                 ('a value cut by a block border', gif(b'\x21\xfe' + chunk(b'Secret-') + chunk(b'Unit') + b'\x00'), 'blocklist'),
                 ('a file cut short', gif()[:-3], 'gif_structure'), ('another kind of file', b'\xff\x00' + value.encode() + b'\x00', 'blocklist'))
        for number, (what, data, rule) in enumerate(cases):
            tree = self.base / ('inside%d' % number)
            put(tree, 'a.gif', data, binary=True)
            self.allow = put(self.outside, 'inside.txt', 'a.gif\tbinary=%s\t영상\n' % leak_check.binary_digest(data))
            with self.subTest(what=what):
                result = self.scan_blocked(value, tree=tree)
                self.assertEqual({line.split()[1] for line in result.stdout.splitlines() if line.startswith('FAIL')}, {rule} if rule else set())
                self.assertNotIn(value, result.stdout)

    def test_the_allow_file_in_the_tree_is_itself_checked(self):
        put(self.tree, 'tools/leak_allow.txt', '# 합성\ndocs/a.md\tipv4\t주소 ' + EMAIL + '\n')
        allow = self.tree / 'tools/leak_allow.txt'
        result = run_tool('--tree', self.tree, '--allow-no-blocklist', '--allow-file', allow)
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'email', 'tools/leak_allow.txt')


def git_available():
    return os.path.isfile(GIT)


@unittest.skipUnless(git_available(), 'git is unavailable')
@needs_tool
class GitModeTests(Base):
    def setUp(self):
        super().setUp()
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        put(self.repo, 'README.md', 'plain\n')

    def git(self, *args, name='Dev Name', email='dev@example.com', message=None, committer=None):
        committer = committer or (name, email)
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email,
                   GIT_COMMITTER_NAME=committer[0], GIT_COMMITTER_EMAIL=committer[1], GIT_TERMINAL_PROMPT='0')
        done = subprocess.run([GIT, '-C', str(self.repo)] + list(args), env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def commit(self, message='초기 커밋', **kwargs):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message, **kwargs)

    def check(self, *extra, blocklist_lines=None):
        args = ['--git', self.repo, '--allow-file', self.allow]
        if blocklist_lines is None:
            args.append('--allow-no-blocklist')
        else:
            args += ['--blocklist', self.blocklist(*blocklist_lines), '--require-blocklist']
        return run_tool(*args, *extra)

    def test_clean_single_commit(self):
        self.commit()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('INFO commit_count - 1', result.stdout)
        self.assertNotIn('WARN commit_count', result.stdout)
        self.assertIn('파일 1', result.stdout)

    def test_only_tracked_files_are_scanned(self):
        put(self.repo, 'ignored.txt', EMAIL + '\n')
        put(self.repo, '.gitignore', 'ignored.txt\n')
        self.commit()
        self.assertEqual(self.check().returncode, 0)

    def test_untracked_leak_is_not_in_git_mode_but_staged_content_is(self):
        put(self.repo, 'a.md', EMAIL + '\n')
        self.commit()
        self.assertEqual(self.check().returncode, 1)

    def test_committed_content_is_what_is_scanned(self):
        put(self.repo, 'a.md', 'clean\n')
        self.commit()
        put(self.repo, 'a.md', EMAIL + '\n')
        self.assertEqual(self.check().returncode, 0)

    def test_author_email_must_be_noreply_or_example(self):
        self.commit(email=EMAIL)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'git_email')

    def test_noreply_address_is_accepted(self):
        self.commit(email=noreply('somehandle'))
        self.assertEqual(self.check().returncode, 0)

    def test_merge_button_committer_is_accepted_only_as_the_committer(self):
        github = j('noreply', '@github.', 'com')
        self.commit(email=noreply('somehandle'), committer=('GitHub', github))
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        for author, committer in ((('GitHub', github), ('GitHub', github)),
                                  (('x', noreply('somehandle')), ('Someone', github))):
            with self.subTest(author=author[0], committer=committer[0]):
                self.git('commit', '-q', '--amend', '--reset-author', '-m', 'x', name=author[0], email=author[1],
                         committer=committer)
                result = self.check()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertFlags(result, 'FAIL', 'git_email')

    def test_owner_handle_is_excepted_only_in_email_and_remote(self):
        self.commit(email=noreply('ownerhandle'))
        lines = ('ownerhandle',)
        result = self.check(blocklist_lines=lines)
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'blocklist')
        self.assertEqual(self.check('--owner', 'ownerhandle', blocklist_lines=lines).returncode, 0)

    def test_owner_exception_covers_an_author_name_equal_to_the_handle(self):
        self.commit(name='OwnerHandle', email=noreply('ownerhandle'))
        lines = ('ownerhandle',)
        self.assertEqual(self.check(blocklist_lines=lines).returncode, 1)
        self.assertEqual(self.check('--owner', 'ownerhandle', blocklist_lines=lines).returncode, 0)

    def test_owner_exception_does_not_cover_a_longer_author_name(self):
        self.commit(name='ownerhandle person', email=noreply('ownerhandle'))
        result = self.check('--owner', 'ownerhandle', blocklist_lines=('ownerhandle',))
        self.assertEqual(result.returncode, 1)
        names = [l for l in result.stdout.splitlines() if l.startswith('FAIL blocklist') and '-name' in l]
        self.assertEqual(len(names), 2, result.stdout)

    def test_owner_exception_does_not_cover_the_message(self):
        self.commit(message='by ownerhandle', name='ownerhandle', email=noreply('ownerhandle'))
        result = self.check('--owner', 'ownerhandle', blocklist_lines=('ownerhandle',))
        self.assertEqual(result.returncode, 1)
        hits = [l for l in result.stdout.splitlines() if l.startswith('FAIL blocklist')]
        self.assertEqual(len(hits), 1, result.stdout)
        self.assertIn(':message', hits[0])

    def test_owner_exception_covers_only_the_repository_url_in_files(self):
        put(self.repo, 'README.md', 'git clone https://github.com/OwnerHandle/repo.git core\n')
        self.commit(email=noreply('ownerhandle'))
        lines = ('ownerhandle',)
        self.assertEqual(self.check(blocklist_lines=lines).returncode, 1)
        self.assertEqual(self.check('--owner', 'ownerhandle', blocklist_lines=lines).returncode, 0)

    def test_owner_exception_does_not_cover_other_places_in_files(self):
        put(self.repo, 'README.md', 'https://github.com/ownerhandle/repo\nmade by ownerhandle\n'
            'see github.com/ownerhandle\nhttps://notgithub.com/ownerhandle/repo\n')
        self.commit(email=noreply('ownerhandle'))
        result = self.check('--owner', 'ownerhandle', blocklist_lines=('ownerhandle',))
        self.assertEqual(result.returncode, 1)
        hits = sorted(l.split()[2] for l in result.stdout.splitlines() if l.startswith('FAIL blocklist'))
        self.assertEqual(hits, ['README.md:2', 'README.md:3', 'README.md:4'], result.stdout)

    def test_author_name_is_checked_against_blocklist(self):
        self.commit(name='Zorgblat Person')
        result = self.check(blocklist_lines=('zorgblat',))
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('zorgblat', result.stdout.lower())

    def test_commit_message_must_not_contain_an_email(self):
        self.commit(message='작업\n\nCo-Authored-By: Bot <bot@' + 'corp.test>')
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'email')

    def test_tracked_root_record_and_forbidden_names_fail(self):
        put(self.repo, 'AGENTS.md', 'x\n')
        put(self.repo, '_private/a.md', 'x\n')
        self.commit()
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'forbidden_file', 'AGENTS.md')
        self.assertFlags(result, 'FAIL', 'forbidden_file', '_private/a.md')

    def test_tracked_symlink_fails(self):
        os.symlink('README.md', self.repo / 'link.md')
        self.commit()
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'symlink', 'link.md')

    def test_branch_and_tag_names_are_scanned(self):
        self.commit()
        self.git('tag', HOST_WORD + '-1')
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertFlags(result, 'FAIL', 'host_shape')

    def test_remote_owner_is_warn_then_fail_with_public(self):
        self.commit()
        self.git('remote', 'add', 'origin', 'https://github.com/ownerhandle/example-repo.git')
        lines = ('ownerhandle',)
        result = self.check(blocklist_lines=lines)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFlags(result, 'WARN', 'remote_owner')
        public = self.check('--public', blocklist_lines=lines)
        self.assertEqual(public.returncode, 1)
        self.assertFlags(public, 'FAIL', 'remote_owner')
        self.assertEqual(self.check('--public', '--owner', 'ownerhandle', blocklist_lines=lines).returncode, 0)

    def test_remote_url_shape_rules_still_apply(self):
        self.commit()
        self.git('remote', 'add', 'origin', 'ssh://' + EMAIL + ':repo.git')
        self.assertEqual(self.check('--owner', 'ownerhandle').returncode, 1)

    def test_more_than_one_commit_warns(self):
        self.commit()
        put(self.repo, 'b.md', 'more\n')
        self.commit(message='둘째')
        result = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIn('INFO commit_count - 2', result.stdout)
        self.assertFlags(result, 'WARN', 'commit_count')

    def test_not_a_repository_is_a_usage_error(self):
        result = run_tool('--git', self.base / 'outside', '--allow-no-blocklist', '--allow-file', self.allow)
        self.assertEqual(result.returncode, 2)


@needs_tool
class UnitTests(unittest.TestCase):
    def test_mask_keeps_first_last_and_length_only(self):
        self.assertEqual(leak_check.mask('abcdef'), 'a****f(6)')
        self.assertEqual(leak_check.mask('ab'), '**(2)')
        self.assertNotIn('bcde', leak_check.mask('abcdef'))

    def test_ipv4_helpers(self):
        self.assertFalse(leak_check.ipv4_leaks('192.0.2.1'))
        self.assertFalse(leak_check.ipv4_leaks('300.1.1.1'))
        self.assertTrue(leak_check.ipv4_leaks(IPV4))

    def test_blocklist_parser_counts_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = put(directory, 'b.txt', '# c\nalpha-one\nctx:beta-two\n\n')
            block = leak_check.Blocklist(path)
            self.assertEqual(block.count, 2)
            self.assertEqual(block.matches('x alpha-one y'), ['alpha-one'])
            self.assertEqual(block.matches('alpha-one2'), [])


@needs_tool
class RepositoryTests(unittest.TestCase):
    """저장소 자체 검사: 공개 하위 폴더와 루트 공개 파일만 본다(복사본에서도 돈다)."""

    def copy_public(self, destination, directories, files):
        for name in directories:
            source = REPO / name
            if source.is_dir():
                shutil.copytree(source, Path(destination) / name, symlinks=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in files:
            source = REPO / name
            if source.is_file():
                target = Path(destination) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

    def run_self(self, directories, files):
        with tempfile.TemporaryDirectory(prefix='leak-self-') as directory:
            tree = Path(directory) / 'tree'
            tree.mkdir()
            self.copy_public(tree, directories, files)
            return run_tool('--tree', tree, '--allow-no-blocklist')

    def test_owned_files_are_clean(self):
        with tempfile.TemporaryDirectory(prefix='leak-self-') as directory:
            tree = Path(directory) / 'tree'
            tree.mkdir()
            for name in OWNED_DIRS:
                source = REPO / name
                if source.is_dir():
                    shutil.copytree(source, tree / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            self.copy_public(tree, [], OWNED_FILES)
            result = run_tool('--tree', tree, '--allow-no-blocklist')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('FAIL 0', result.stdout)

    def test_public_tree_is_clean(self):
        # 모양 규칙만으로 공개 하위 폴더 전체를 본다. 차단 목록을 쓰는 전체 검사는 공개 전에 도구로 따로 돌린다.
        result = self.run_self(PUBLIC_DIRS, PUBLIC_ROOT_FILES)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('FAIL 0', result.stdout)

    @unittest.skipUnless((REPO / 'LICENSE').is_file() and (REPO / '.claude-plugin').is_dir(), 'the root files are not part of this copy')
    def test_the_published_address_passes_only_where_it_is_published(self):
        published = ('LICENSE', '.claude-plugin/marketplace.json', 'plugins/ops-harness-hub/.claude-plugin/plugin.json')
        allowed = [(path, rule) for path, rule in leak_check.load_allow(leak_check.DEFAULT_ALLOW) if rule.startswith('email=')]
        self.assertEqual(sorted(path for path, _ in allowed), sorted(published))
        address = re.search(r'<([^<>]+@[^<>]+)>', (REPO / 'LICENSE').read_text(encoding='utf-8')).group(1)
        self.assertEqual({rule for _, rule in allowed}, {'email=' + leak_check.email_digest(address)})
        with tempfile.TemporaryDirectory(prefix='leak-self-') as directory:
            self.copy_public(directory, [], published)
            self.assertEqual(run_tool('--tree', directory, '--allow-no-blocklist').returncode, 0)
            put(directory, 'README.md', address + '\n')
            result = run_tool('--tree', directory, '--allow-no-blocklist')
            self.assertEqual([line.split()[:3] for line in result.stdout.splitlines() if line.startswith('FAIL')], [['FAIL', 'email', 'README.md:1']])
            (Path(directory) / 'README.md').unlink()
            for path in published:
                target = Path(directory) / path
                text = target.read_text(encoding='utf-8')
                target.write_text(text.replace(address, EMAIL), encoding='utf-8')
                with self.subTest(path=path):
                    self.assertEqual(run_tool('--tree', directory, '--allow-no-blocklist').returncode, 1)
                target.write_text(text, encoding='utf-8')

    @unittest.skipUnless((REPO / 'tools' / 'check_layout_literals.py').is_file(), 'check_layout_literals is not part of this copy')
    def test_tool_spells_no_layout_default_names(self):
        done = subprocess.run([sys.executable, '-B', str(REPO / 'tools' / 'check_layout_literals.py'), str(TOOL)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_public_files_do_not_depend_on_a_blocklist_inside_the_repo(self):
        self.assertEqual([p for p in REPO.rglob('blocklist*') if '__pycache__' not in p.parts], [])

    @unittest.skipUnless((REPO / 'docs' / 'layout.md').is_file() and (REPO / 'README.md').is_file(), 'docs are not part of this copy')
    def test_docs_state_the_layout_defaults(self):
        defaults = leak_check.read_defaults()
        state = defaults['state_dir']
        # 두 언어 모두 같은 기본값을 적는다(X.ko.md가 정본, X.md가 번역).
        for suffix in ('.ko.md', '.md'):
            text = (REPO / 'docs' / ('layout' + suffix)).read_text(encoding='utf-8')
            readme = (REPO / ('README' + suffix)).read_text(encoding='utf-8')
            for key, value in defaults.items():
                expanded = value.replace('{state_dir}', state)
                with self.subTest(suffix=suffix, key=key):
                    self.assertIn('| `%s` | `%s` |' % (key, expanded), text)
                    if key != 'allow_core_writes':
                        self.assertIn(expanded.rsplit('/', 1)[-1], readme)

    @unittest.skipUnless((REPO / '.gitignore').is_file(), '.gitignore is not part of this copy')
    def test_gitignore_keeps_root_records_private(self):
        lines = set((REPO / '.gitignore').read_text(encoding='utf-8').split('\n'))
        for pattern in ('/AGENTS.md', '/CONTEXT*.md', '/DECISIONS*.md', '/SESSION_LOG*.md', '/_private/', '__pycache__/', '*.pyc', '.DS_Store'):
            self.assertIn(pattern, lines)

    @unittest.skipUnless((REPO / 'requirements.txt').is_file() and (REPO / 'requirements-dev.txt').is_file(), 'requirements are not part of this copy')
    def test_requirements_files(self):
        self.assertEqual((REPO / 'requirements.txt').read_text(encoding='utf-8').split('\n')[1].strip(), 'PyYAML>=6.0')
        self.assertIn('PyYAML==', (REPO / 'requirements-dev.txt').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
