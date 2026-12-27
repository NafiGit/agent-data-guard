import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
ROW = '{"id":"a","sequence":"MKT","label":"x"}\n'
ROW2 = '{"id":"b","sequence":"MKV","label":"y"}\n'


def run_guard(before, after, *args):
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, data in (("before.jsonl", before), ("after.jsonl", after)):
            path = pathlib.Path(tmp, name)
            path.write_bytes(data.encode() if isinstance(data, str) else data)
            paths.append(str(path))
        return subprocess.run([sys.executable, str(ROOT / "guard.py"), *paths, *args],
                              capture_output=True, text=True)


class GuardTest(unittest.TestCase):
    def assert_diff(self, before, after, *expected, args=()):
        done = run_guard(before, after, *args)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        for text in expected:
            self.assertIn(text, done.stdout)
        return done.stdout

    def assert_error(self, before, after, message, *args):
        done = run_guard(before, after, *args)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn(message, done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_identical(self):
        done = run_guard(ROW + ROW2, ROW + ROW2)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("VERDICT: PASS", done.stdout)
        self.assertRegex(done.stdout, r"sha256 [0-9a-f]{64}")

    def test_row_and_key_order_ignored(self):
        swapped = ROW2 + '{"label":"x","sequence":"MKT","id":"a"}\n'
        done = run_guard(ROW + ROW2, swapped)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("bytes differ", done.stdout)

    def test_removed_field(self):
        self.assert_diff(ROW, '{"id":"a","label":"x"}', "Fields removed: 1",
                         'FAIL id="a" field="sequence"', "1 protected-field FAIL",
                         args=("--fail-on", "sequence"))

    def test_emptied_field(self):
        for empty in ('""', '"  "', "null", "[]", "{}"):
            with self.subTest(empty=empty):
                self.assert_diff(ROW, '{"id":"a","sequence":%s,"label":"x"}' % empty,
                                 "Fields emptied: 1", "Fields changed: 0", "FAIL id=",
                                 args=("--fail-on", "sequence"))

    def test_removed_and_added_rows(self):
        self.assert_diff(ROW + ROW2, ROW, "Rows removed: 1", 'id="b"')
        self.assert_diff(ROW, ROW + ROW2, "Rows added: 1")
        self.assert_diff(ROW, "", "Rows removed: 1")

    def test_changed_value_and_added_field(self):
        self.assert_diff(ROW, ROW.replace('"x"', '"z"'), "Fields changed: 1", '"x" -> "z"')
        self.assert_diff(ROW, ROW.replace("}", ',"w":1}'), "Fields added: 1")

    def test_type_and_precision_changes(self):
        for old, new in (("1", "true"), ("1", "1.0"), ("1", '"1"'), ("0", "false"),
                         ("9007199254740993", "9007199254740992"),
                         ("0.1000000000000000000001", "0.1")):
            with self.subTest(old=old, new=new):
                self.assert_diff('{"id":1,"v":%s}' % old, '{"id":1,"v":%s}' % new, "Fields changed: 1")

    def test_custom_id_field(self):
        self.assert_diff('{"uid":1,"v":2}', '{"uid":1,"v":3}', "Fields changed: 1",
                         args=("--id-field", "uid"))

    def test_malformed_input(self):
        self.assert_error(ROW, ROW + "{oops\n", "line 2: malformed JSON")
        self.assert_error(ROW, "[1]", "not a JSON object")
        self.assert_error(ROW, '{"id":"a","v":NaN}', "not valid JSON")
        self.assert_error(ROW, '{"id":"a","v":1,"v":2}', "duplicate key")
        self.assert_error(ROW, b"\xff\xfe", "not valid UTF-8")
        self.assert_error(ROW, '{"id":"a","v":' + "[" * 100000, "nested too deeply")

    def test_bad_ids_and_usage(self):
        self.assert_error(ROW + ROW, ROW, 'duplicate id "a" (first seen on line 1)')
        self.assert_error(ROW, ROW + ROW, "duplicate id")
        self.assert_error(ROW, '{"label":"x"}', "missing id field")
        self.assert_error(ROW, '{"id":null}', "id must be")
        self.assert_error("", "", "no rows")
        self.assert_error(ROW, ROW, "typo", "--fail-on", "sequnce")
        done = subprocess.run([sys.executable, str(ROOT / "guard.py"), "nope", "nope"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("cannot read", done.stderr)


class DemoTest(unittest.TestCase):
    page = (ROOT / "index.html").read_text(encoding="utf-8")

    def example(self, name):
        return (ROOT / "examples" / (name + ".jsonl")).read_text(encoding="utf-8")

    def test_page_demo_matches_examples(self):
        for name in ("before", "after"):
            box = re.search(r'<textarea id="%s"[^>]*>\n(.*?)</textarea>' % name, self.page, re.S)
            self.assertEqual(box.group(1), self.example(name))

    def test_page_has_no_external_resources(self):
        self.assertNotRegex(self.page, r"https?://|<link|\ssrc=|@import")

    @unittest.skipUnless(shutil.which("node"), "node not installed; browser logic not checked")
    def test_browser_logic_agrees_with_cli(self):
        core = re.search(r'<script id="core">(.*?)</script>', self.page, re.S).group(1)
        script = core + """
const [a, b] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
try {
  const r = check(a, b, 'id', []);
  console.log(JSON.stringify([r.pass ? 0 : 1, [r.rowsAdded, r.rowsRemoved, r.removed,
    r.emptied, r.changed, r.added].map(x => x.length)]));
} catch (e) { console.log('[2, null]'); }
"""
        cases = [(self.example("before"), self.example("after")), (ROW, ROW),
                 (ROW + ROW2, ROW2 + ROW), (ROW, ROW + ROW), (ROW, "{oops"),
                 (ROW, '{"id":"a","v":1,"v":2}'), (ROW, '{"id":"a","v":NaN}'),
                 ('{"id":1,"v":9007199254740993}', '{"id":1,"v":9007199254740992}'),
                 ('{"id":1,"__proto__":1}', '{"id":1}')]
        titles = ("Rows added", "Rows removed", "Fields removed", "Fields emptied",
                  "Fields changed", "Fields added")
        for before, after in cases:
            with self.subTest(after=after[:60]):
                node = subprocess.run(["node", "-e", script], input=json.dumps([before, after]),
                                      capture_output=True, text=True, check=True)
                code, counts = json.loads(node.stdout)
                cli = run_guard(before, after)
                self.assertEqual(code, cli.returncode, cli.stdout + cli.stderr)
                if counts is not None:
                    for title, count in zip(titles, counts):
                        self.assertIn("%s: %d" % (title, count), cli.stdout)


if __name__ == "__main__":
    unittest.main()
