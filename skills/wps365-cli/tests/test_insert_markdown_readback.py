#!/usr/bin/env python3
"""Table-cell numbering, readback tolerance and multi-image insertion (measured 2026-12-01)."""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from _airpage_common import (  # noqa: E402
    collect_text, list_numbered_table_cells, markdown_tables, restore_numbered_table_cells,
)

try:
    import airpage_insert_markdown as insert  # noqa: E402
except SystemExit:  # Pillow missing: the insertion CLI refuses to import
    insert = None


def ordered(text, list_id):
    return {"type": "paragraph", "attrs": {"align": 1, "contentIndent": 1,
            "listAttrs": {"id": list_id, "level": 0, "styleFormat": 1, "styleType": 4, "type": 2}},
            "content": [{"type": "text", "content": text}]}


def plain(text):
    return {"type": "paragraph", "attrs": {"align": 1}, "content": [{"type": "text", "content": text}]}


def table(*rows):
    """Shape blocks/convert returns for a pipe table: table > tableRow > tableCell > paragraph."""
    return {"type": "table", "attrs": {"initViewMode": 1}, "content": [
        {"type": "tableRow", "content": [{"type": "tableCell", "attrs": {"width": 116}, "content": [cell]}
                                         for cell in row]}
        for row in rows]}


class MarkdownTablesTest(unittest.TestCase):
    def test_tables_outside_fences_with_escaped_pipes(self):
        md = ("| 步骤 | 说明 |\n|---|:---:|\n| 1. 采集 | a \\| b |\n\n"
              "```\n| x | y |\n|---|---|\n```\n"
              "文字 | 不是表\n\n| A |\n|---|\n| 3) 括号 |\n")
        self.assertEqual(markdown_tables(md), [
            [["步骤", "说明"], ["1. 采集", "a | b"]],
            [["A"], ["3) 括号"]],
        ])


class TableCellRestoreTest(unittest.TestCase):
    def test_numbers_written_back_and_lists_removed(self):
        md = "| 1. 步骤 | 说明 |\n|---|---|\n| 1. 采集 | a |\n| 10. 十 | 4. 第二列 |\n| 正常 | b |\n"
        blocks = [table(
            [ordered("步骤", "a"), plain("说明")],
            [ordered("采集", "b"), plain("a")],
            [ordered("十", "c"), ordered("第二列", "d")],
            [plain("正常"), plain("b")],
        )]
        self.assertEqual(list_numbered_table_cells(blocks), [(0, "步骤"), (0, "采集"), (0, "十"), (0, "第二列")])
        self.assertEqual(restore_numbered_table_cells(blocks, md), 4)
        self.assertEqual(list_numbered_table_cells(blocks), [])
        cells = [collect_text(cell) for row in blocks[0]["content"] for cell in row["content"]]
        self.assertEqual(cells, ["1. 步骤", "说明", "1. 采集", "a", "10. 十", "4. 第二列", "正常", "b"])
        first = blocks[0]["content"][1]["content"][0]["content"][0]
        self.assertEqual(first["attrs"], {"align": 1})

    def test_nothing_to_do_and_mismatches(self):
        self.assertEqual(restore_numbered_table_cells([table([plain("x")])], "无表格"), 0)
        with self.assertRaisesRegex(RuntimeError, "表格数对不上"):
            restore_numbered_table_cells([table([ordered("x", "a")])], "无表格")
        with self.assertRaisesRegex(RuntimeError, "行数对不上"):
            restore_numbered_table_cells([table([ordered("x", "a")])], "| 1. x |\n|---|\n| y |\n")
        with self.assertRaisesRegex(RuntimeError, "无法确认"):
            restore_numbered_table_cells([table([ordered("别的", "a")])], "| 1. x |\n|---|\n")


@unittest.skipIf(insert is None, "Pillow not installed")
class ReadbackToleranceTest(unittest.TestCase):
    def test_server_rewrites_are_tolerated(self):
        expected = [ordered("a", "OlQxN"),
                    {"type": "picture", "id": "tmp", "attrs": {"sourceKey": "K", "width": 1672, "height": 941,
                                                                 "renderWidth": 740, "renderHeight": 416, "version": 3}},
                    {"type": "codeBlock", "attrs": {"lang": "text"},
                     "content": [{"type": "text", "content": "a\xa0\xa0b"}]}]
        actual = copy.deepcopy(expected)
        actual[0]["attrs"]["listAttrs"]["id"] = "HurfW"
        actual[1]["attrs"]["renderHeight"] = 416.47
        actual[2]["content"][0]["content"] = "a  b"
        for left, right in zip(expected, actual):
            right["id"] = "server"
            self.assertTrue(insert.same_inserted_block(left, right), left["type"])

    def test_real_differences_still_fail(self):
        base = ordered("a", "x")
        level = copy.deepcopy(base)
        level["attrs"]["listAttrs"]["level"] = 1
        text = copy.deepcopy(base)
        text["content"][0]["content"] = "b"
        self.assertFalse(insert.same_inserted_block(base, level))
        self.assertFalse(insert.same_inserted_block(base, text))
        picture = {"type": "picture", "attrs": {"sourceKey": "K", "renderHeight": 416}}
        moved = {"type": "picture", "attrs": {"sourceKey": "K", "renderHeight": 420}}
        other = {"type": "picture", "attrs": {"sourceKey": "J", "renderHeight": 416}}
        self.assertFalse(insert.same_inserted_block(picture, moved))
        self.assertFalse(insert.same_inserted_block(picture, other))

    def test_attachment_listing(self):
        state = {"before_attachments": {"OLD": None}, "uploaded": {"img/a.png": "NEW"}}
        insert.check_attachment_listing({"OLD"}, state)            # upload not bound yet
        insert.check_attachment_listing({"OLD", "NEW"}, state)     # bound after its chunk
        with self.assertRaisesRegex(RuntimeError, "原有附件缺失"):
            insert.check_attachment_listing({"NEW"}, state)
        with self.assertRaisesRegex(RuntimeError, "本次操作以外"):
            insert.check_attachment_listing({"OLD", "OTHER"}, state)


class FakeDoc:
    """Server stand-in: lists only bound attachments and rewrites blocks like blocks/create."""

    def __init__(self, top):
        self.top = top
        self.attachments = {"OLD"}
        self.uploads = 0

    def read_top(self, _file_id):
        return {}, copy.deepcopy(self.top)

    def export_attachments(self, _file_id):
        bound = {item["attrs"]["sourceKey"] for block in self.top for item in insert_walk(block)
                 if item.get("type") == "picture"}
        return {key: None for key in self.attachments & bound}

    def upload_attachment(self, _file_id, _path, _name):
        self.uploads += 1
        key = f"NEW{self.uploads}"
        self.attachments.add(key)
        return key

    def create_blocks(self, _file_id, index, blocks):
        stored = copy.deepcopy(blocks)
        for number, block in enumerate(stored):
            block["id"] = f"srv{index}-{number}"
            for item in insert_walk(block):
                if (item.get("attrs") or {}).get("listAttrs"):
                    item["attrs"]["listAttrs"]["id"] = "remapped"
                if item.get("type") == "picture":
                    item["attrs"]["renderHeight"] += 0.47
        self.top[index:index] = stored


def insert_walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from insert_walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from insert_walk(child)


@unittest.skipIf(insert is None, "Pillow not installed")
class MultiImageResumeTest(unittest.TestCase):
    def test_two_images_in_two_chunks(self):
        old = [{"type": "title", "id": "t", "content": [{"type": "text", "content": "T"}]},
               {"type": "picture", "id": "p0", "attrs": {"sourceKey": "OLD", "renderHeight": 10}}]
        doc = FakeDoc(copy.deepcopy(old))
        chunks = [
            {"blocks": [ordered("一", "L1"), {"type": "picture", "id": "c1", "attrs": {}}],
             "attachments": {"c1": [{"uri": "img/a.png"}]}},
            {"blocks": [{"type": "picture", "id": "c2", "attrs": {}}],
             "attachments": {"c2": [{"uri": "img/b.png"}]}},
        ]
        state = {"operation": "op", "index": 2, "before": copy.deepcopy(old),
                 "before_attachments": {"OLD": None}, "converted": chunks, "restored": 0,
                 "uploaded": {}, "uploading": None, "written": [], "next_chunk": 0, "creating": False}
        assets = {"img/a.png": (Path("a.png"), "a" * 64, "1" * 40, (1672, 941)),
                  "img/b.png": (Path("b.png"), "b" * 64, "2" * 40, (800, 400))}
        patched = {name: getattr(insert, name) for name in
                   ("read_top", "export_attachments", "upload_attachment", "create_blocks")}
        try:
            for name in patched:
                setattr(insert, name, getattr(doc, name))
            with tempfile.TemporaryDirectory() as tmp:
                ids = insert.resume_insert("f", state, Path(tmp) / "pending.json", assets)
                journal = json.loads((Path(tmp) / "pending.json").read_text(encoding="utf-8"))
        finally:
            for name, original in patched.items():
                setattr(insert, name, original)
        self.assertEqual(ids, {"OLD", "NEW1", "NEW2"})
        self.assertEqual(doc.uploads, 2)
        self.assertEqual(journal["next_chunk"], 2)
        self.assertEqual(len(doc.top), 5)
        self.assertEqual(set(doc.export_attachments("f")), {"OLD", "NEW1", "NEW2"})


if __name__ == "__main__":
    unittest.main()
