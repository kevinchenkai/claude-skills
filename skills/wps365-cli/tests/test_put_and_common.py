"""大请求体、分块回退，以及 airpage_put 失败时不留下说不清的空文档。"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import _airpage_common as common
import airpage_put
from test_native_title import FakeCloud


class CommonTest(unittest.TestCase):
    def run_cli(self, body):
        seen = {}

        def fake(args, **_):
            seen["args"] = args
            if "--file" in args:
                seen["path"] = Path(args[args.index("--file") + 1])
                seen["body"] = seen["path"].read_text(encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, '{"code":0}', "")

        with patch.object(common.subprocess, "run", side_effect=fake), patch.object(common, "cli_binary", return_value="x"):
            common.cli("api", "post", "/p", "--data", body, "-o", "json")
        return seen

    def test_large_body_goes_through_a_file_that_is_removed(self):
        body = json.dumps({"arg": "字" * 700_000}, ensure_ascii=False)
        seen = self.run_cli(body)
        self.assertEqual(seen["body"], body)
        self.assertNotIn("--data", seen["args"])
        self.assertEqual(seen["args"][-2:], ["-o", "json"])
        self.assertFalse(seen["path"].exists())

    def test_small_body_stays_inline(self):
        self.assertIn("--data", self.run_cli("{}")["args"])

    def test_split_falls_back_to_subheadings_then_paragraphs(self):
        for md in ("## A\n" + "".join(f"### {i}\n{'x' * 60}\n" for i in range(5)),
                   "## A\n\n" + "".join(f"{'y' * 60}\n\n" for _ in range(5))):
            chunks = common.split_markdown(md, limit=150)
            self.assertGreater(len(chunks), 1)
            self.assertEqual("".join(chunks), md)
            self.assertTrue(all(len(chunk.encode()) <= 150 for chunk in chunks))

    def test_split_never_cuts_tables_lists_or_fences(self):
        for unit in ("| a |\n|---|\n" + "| x |\n" * 40, "- a\n\n" * 40, "```\n" + "a\n\n" * 60 + "```\n"):
            with self.assertRaisesRegex(RuntimeError, "exceeds"):
                common.split_markdown(unit, limit=100)

    def test_delete_range_protects_title(self):
        for start, end in ((0, 2), (3, 3)):
            with self.assertRaises(ValueError):
                common.delete_range("f", start, end)


class PutFailureTest(unittest.TestCase):
    def run_put(self, cloud, md, fail_on=None, *flags):
        def cli(*args):
            if fail_on and any(fail_on in str(arg) for arg in args[:3]):
                raise SystemExit("boom")
            return cloud.cli(*args)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.md"
            path.write_text(md, encoding="utf-8")
            with patch.object(airpage_put, "cli", side_effect=cli), \
                    patch.object(sys, "argv", ["put", "folder", "标题", str(path), "--drive", "d", *flags]), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                airpage_put.main()

    def test_suspicious_or_unsplittable_source_creates_nothing(self):
        for md in ("约 1~2 到 3~4 天", "```\n" + "x" * 20_000 + "\n```\n"):
            cloud = FakeCloud()
            with self.assertRaises((SystemExit, RuntimeError)):
                self.run_put(cloud, md)
            self.assertFalse(cloud.created)

    def test_allow_suspicious_writes(self):
        cloud = FakeCloud()
        self.run_put(cloud, "约 1~2 到 3~4 天", None, "--allow-suspicious")
        self.assertTrue(cloud.body)

    def test_failure_before_body_deletes_the_shell(self):
        cloud = FakeCloud()
        with self.assertRaisesRegex(SystemExit, "已删除本次空文档"):
            self.run_put(cloud, "正文", "blocks/convert")
        self.assertTrue(cloud.deleted)

    def test_failure_while_writing_keeps_document_and_reports_id(self):
        cloud = FakeCloud()
        with self.assertRaisesRegex(SystemExit, "file_id=new-file https://example.test/new"):
            self.run_put(cloud, "正文", "blocks/create")
        self.assertFalse(cloud.deleted)

    def test_long_document_is_written_in_order(self):
        cloud = FakeCloud()
        self.run_put(cloud, "".join(f"## 节\n{'字' * 3000}\n" for _ in range(4)))
        self.assertGreater(len(cloud.body), 1)


if __name__ == "__main__":
    unittest.main()
