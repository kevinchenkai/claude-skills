"""整篇 / 单章替换：先插后删；在任何一步中断，旧内容都不丢，重跑能接着完成。"""
import contextlib
import copy
import io
import itertools
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _airpage_common as common
try:
    import airpage_insert_markdown as insert
    import airpage_replace_body as replace
except SystemExit:  # Pillow missing
    insert = replace = None


def heading(text, level=2):
    return {"type": "heading", "attrs": {"level": level}, "content": [{"type": "text", "content": text}]}


def paragraph(text):
    return {"type": "paragraph", "attrs": {}, "content": [{"type": "text", "content": text}]}


def convert(markdown):
    blocks = []
    for line in filter(str.strip, markdown.splitlines()):
        level = len(line) - len(line.lstrip("#"))
        blocks.append(heading(line[level:].strip(), level) if level else paragraph(line))
    return blocks


class FakeDoc:
    def __init__(self, blocks):
        self.ids = itertools.count()
        self.top = [{"type": "title", "id": "title", "content": []}] + [self.stamp(b) for b in blocks]
        self.fail = None      # (operation, "before" | "after")
        self.on_delete = None

    def stamp(self, block):
        return {**copy.deepcopy(block), "id": f"b{next(self.ids)}"}

    def step(self, name, action):
        if self.fail == (name, "before"):
            raise RuntimeError(f"{name} failed")
        action()
        if self.fail == (name, "after"):
            raise RuntimeError(f"{name} response lost")

    def read_top(self, _):
        return {"blocks": []}, copy.deepcopy(self.top)

    def create(self, _, index, blocks):
        self.step("create", lambda: self.top.__setitem__(slice(index, index), [self.stamp(b) for b in blocks]))

    def delete(self, _, start, end):
        self.step("delete", lambda: self.top.__delitem__(slice(start, end)))

    def cli(self, *args):
        payload = common.unb64(__import__("json").loads(args[args.index("--data") + 1])["arg"])
        return {"data": {"result": common.b64({"blocks": convert(payload["content"])})}}

    def texts(self):
        return [common.collect_text(b) for b in self.top[1:]]


OLD = [heading("一"), paragraph("旧一"), heading("二"), paragraph("旧二"), heading("二点一", 3), paragraph("旧三"),
       heading("三"), paragraph("旧四")]


@unittest.skipIf(replace is None, "Pillow not installed")
class ReplaceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.doc = FakeDoc(OLD)

    def run_main(self, markdown, *flags):
        path = Path(self.dir.name) / "new.md"
        path.write_text(markdown, encoding="utf-8")
        with contextlib.ExitStack() as stack:
            for module in (insert, replace):
                stack.enter_context(patch.object(module, "read_top", side_effect=self.doc.read_top))
                stack.enter_context(patch.object(module, "export_attachments", return_value={}))
            stack.enter_context(patch.object(insert, "create_blocks", side_effect=self.doc.create))
            stack.enter_context(patch.object(insert, "cli", side_effect=self.doc.cli))
            stack.enter_context(patch.object(insert, "cloud_path", return_value="盘 / 文档.otl"))
            stack.enter_context(patch.object(replace, "delete_range", side_effect=self.doc.delete))
            stack.enter_context(patch.object(sys, "argv", [
                "replace", "d", "f", str(path), "--state-dir", self.dir.name + "/state", *flags]))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            replace.main()

    def test_preview_writes_nothing(self):
        before = copy.deepcopy(self.doc.top)
        self.run_main("新全文", "--whole")
        self.assertEqual(self.doc.top, before)

    def test_whole_and_section(self):
        self.run_main("## 二\n新二\n", "--section", "二", "--apply")
        self.assertEqual(self.doc.texts(), ["一", "旧一", "二", "新二", "三", "旧四"])
        self.run_main("## 甲\n新", "--whole", "--apply")
        self.assertEqual(self.doc.texts(), ["甲", "新"])
        self.assertEqual(self.doc.top[0]["id"], "title")

    def test_same_replacement_can_run_again_later(self):
        for _ in range(2):
            self.run_main("## 二\n新二\n", "--section", "二", "--apply")
        self.assertEqual(self.doc.texts(), ["一", "旧一", "二", "新二", "三", "旧四"])

    def test_every_interruption_keeps_old_text_and_resumes(self):
        for operation, moment in itertools.product(("create", "delete"), ("before", "after")):
            with self.subTest(operation=operation, moment=moment):
                self.setUp()
                self.doc.fail = (operation, moment)
                with self.assertRaises((RuntimeError, SystemExit)):
                    self.run_main("## 二\n新二\n", "--section", "二", "--apply")
                if (operation, moment) != ("delete", "after"):
                    self.assertTrue({"旧二", "旧三"} <= set(self.doc.texts()))
                self.doc.fail = None
                self.run_main("## 二\n新二\n", "--section", "二", "--apply")
                self.assertEqual(self.doc.texts(), ["一", "旧一", "二", "新二", "三", "旧四"])

    def test_resume_with_other_input_is_refused(self):
        self.doc.fail = ("delete", "before")
        with self.assertRaises(RuntimeError):
            self.run_main("## 二\n新二\n", "--section", "二", "--apply")
        self.doc.fail = None
        with self.assertRaisesRegex(SystemExit, "未完成的替换"):
            self.run_main("## 二\n别的\n", "--section", "二", "--apply")

    def test_concurrent_edit_before_delete_stops(self):
        self.doc.fail = ("delete", "before")
        with self.assertRaises(RuntimeError):
            self.run_main("## 二\n新二\n", "--section", "二", "--apply")
        self.doc.fail = None
        self.doc.top[2]["content"][0]["content"] = "协作者改过"
        size = len(self.doc.top)
        self.doc.delete = lambda *a: self.fail("must not delete")
        with self.assertRaisesRegex(SystemExit, "同时编辑"):
            self.run_main("## 二\n新二\n", "--section", "二", "--apply")
        self.assertEqual(len(self.doc.top), size)

    def test_refusals(self):
        for markdown, flags, message in (
            ("### 二\n新", ("--section", "二"), "2 级标题开头"),
            ("前言\n## 二\n新", ("--section", "二"), "2 级标题开头"),
            ("## 二\n# 大\n", ("--section", "二"), "更高的标题"),
            ("约 1~2 到 3~4 天", ("--whole",), "会变样"),
        ):
            with self.subTest(markdown=markdown), self.assertRaisesRegex(SystemExit, message):
                self.run_main(markdown, *flags)
        self.doc.top[1]["content"].append({"type": "rangeMarkBegin"})
        with self.assertRaisesRegex(SystemExit, "评论锚点"):
            self.run_main("新", "--whole")

    def test_fewer_pictures_needs_a_flag(self):
        old = [{"type": "picture", "attrs": {"sourceKey": "K"}}]
        with self.assertRaisesRegex(SystemExit, "1 张图"):
            replace.check_old_range(old, 0, False)
        replace.check_old_range(old, 0, True)
        replace.check_old_range(old, 1, False)


@unittest.skipIf(insert is None, "Pillow not installed")
class HeadingBoldReadbackTest(unittest.TestCase):
    def test_bold_dropped_inside_heading_is_not_a_mismatch(self):
        sent = {"type": "heading", "attrs": {"level": 3}, "content": [
            {"type": "text", "content": "重点", "attrs": {"bold": True}}, {"type": "text", "content": " 说明"}]}
        merged = {"type": "heading", "id": "x", "attrs": {"level": 3, "align": 1}, "content": [
            {"type": "text", "content": "重点 说明"}]}
        self.assertTrue(insert.same_inserted_block(sent, merged))
        merged["content"][0]["content"] = "重点 说"
        self.assertFalse(insert.same_inserted_block(sent, merged))
        body = {**sent, "type": "paragraph"}
        self.assertFalse(insert.same_inserted_block(body, {**merged, "type": "paragraph"}))


if __name__ == "__main__":
    unittest.main()
