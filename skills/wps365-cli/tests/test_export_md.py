"""导出器：曾静默丢掉引用文档、链接地址、emoji、公式，而校验仍报全部命中（2026-12-23 实测）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import airpage_export_md as export


def text(content, **attrs):
    return {"type": "text", "content": content, **({"attrs": attrs} if attrs else {})}


def block(kind, *content, **attrs):
    return {"type": kind, "attrs": attrs, "content": list(content)}


def item(content, kind, level=0, list_id="L", style=1, fmt=1):
    return block("paragraph", text(content), listAttrs={
        "id": list_id, "level": level, "type": kind, "styleType": style, "styleFormat": fmt})


def table(*rows):
    return block("table", *[block("tableRow", *[block("tableCell", *cell) for cell in row]) for row in rows])


def render(*blocks):
    top = [block("title"), *blocks]
    marked, unknown, checked = export.export(top)
    return marked.replace(export.OPEN, "").replace(export.CLOSE, ""), unknown, export.check(checked, marked), \
        export.self_test(checked, marked)


class InlineTest(unittest.TestCase):
    def test_every_inline_node_survives(self):
        doc = {"type": "WPSDocument", "attrs": {"wpsDocumentName": "报告.otl", "wpsDocumentLink": "https://365.kdocs.cn/l/abc"}}
        md, unknown, problems, valid = render(block(
            "paragraph", text("见"), doc, {"type": "emoji", "attrs": {"emoji": "💣", "type": 1}},
            text("官网", link={"href": "https://a.com/x"}), {"type": "latex", "attrs": {"latexStr": "R_T"}}))
        self.assertEqual(md, "见[报告.otl](https://365.kdocs.cn/l/abc)💣[官网](https://a.com/x)$R_T$\n")
        self.assertEqual((unknown, problems, valid), ([], [], True))

    def test_styles_merge_and_bold_next_to_punctuation(self):
        md = render(block("paragraph", text("粗", bold=True), text("体", bold=True), text("后"),
                          text("可行。", bold=True), text("继续"), text(" 空格 ", bold=True), text("x`y", code=True)))[0]
        self.assertEqual(md, "**粗体**后<b>可行。</b>继续 **空格** `` x`y ``\n")

    def test_unknown_inline_node_is_visible(self):
        md, unknown, _, _ = render(block("paragraph", text("前"), {"type": "mention", "attrs": {}}))
        self.assertIn("<!-- 未导出: mention -->", md)
        self.assertEqual(unknown, ["mention"])


class BlockTest(unittest.TestCase):
    def test_lists_keep_level_number_and_checkbox(self):
        md = render(item("一", 2), item("子", 1, level=1), item("二", 2), block("paragraph", text("插话")),
                    item("三", 2), item("做完", 3, style=8, list_id="T"), item("没做", 3, style=7, list_id="T"))[0]
        self.assertEqual(md, "1. 一\n    - 子\n2. 二\n\n插话\n\n3. 三\n- [x] 做完\n- [ ] 没做\n")

    def test_orphan_nested_item_does_not_become_code(self):
        self.assertEqual(render(item("孤儿", 1, level=2))[0], "- 孤儿\n")

    def test_auto_numbered_headings_show_their_number(self):
        def heading(content, list_id, style, fmt):
            return block("heading", text(content, bold=True), level=2, listAttrs={
                "id": list_id, "level": 0, "type": 2, "styleType": style, "styleFormat": fmt})
        md = render(heading("甲", "a", 4, 1), heading("乙", "a", 4, 1), heading("背景", "b", 12, 2))[0]
        self.assertEqual(md, "## 1. 甲\n\n## 2. 乙\n\n## 一、背景\n")
        self.assertEqual([export.chinese_number(n) for n in (1, 10, 11, 20, 35)], ["一", "十", "十一", "二十", "三十五"])

    def test_code_keeps_indent_blank_lines_language_and_outer_fence(self):
        code = "    a = 1\n\n\n```\nx"
        md, _, problems, _ = render(block("codeBlock", text(code), lang=4))
        self.assertEqual(md, "````python\n" + code + "\n````\n")
        self.assertEqual(problems, [])

    def test_table_cell_with_pipe_breaks_and_header_bold(self):
        md, _, problems, _ = render(table(
            [[block("paragraph", text("列", bold=True))], [block("paragraph", text("b"))]],
            [[block("paragraph", text("a|b")), block("paragraph", text("第二段"))], [item("项", 1)]]))
        self.assertEqual(md, "| 列 | b |\n|---|---|\n| a\\|b<br>第二段 | - 项 |\n")
        self.assertEqual(problems, [])

    def test_containers_and_captions(self):
        picture = {"type": "picture", "attrs": {"sourceKey": "K", "caption": "图注"}}
        md, unknown, problems, _ = render(
            block("highLightBlock", block("paragraph", text("提示")), emoji="🔔"), block("pictureColumn", picture),
            block("blockQuote", text("甲"), {"type": "br"}, text("乙")))
        self.assertEqual(md, "> 🔔 提示\n\n<!-- 图片未导出: K -->*图注*\n\n> 甲  \n> 乙\n")
        self.assertEqual(len(unknown), 1)
        self.assertEqual(problems, [])

    def test_title_not_repeated_when_first_h1_is_the_same(self):
        top = [block("title", text("报告")), block("heading", text("报告"), level=1), block("paragraph", text("文"))]
        self.assertEqual(export.export(top)[0].count("报告"), 1)


class CheckTest(unittest.TestCase):
    def test_short_or_tail_loss_is_detected(self):
        """旧检查器跳过 10 字以下的片段，长片段只比前 24 字，下面两种丢失都报不出来。"""
        long_text = "前二十四个字符保持一致这样检查器就只会比较前缀部分而后面全部丢掉也不会发现"
        top = [block("paragraph", text("$84")), block("paragraph", text(long_text))]
        marked = export.export(top)[0]
        self.assertEqual(export.check(top, marked), [])
        self.assertTrue(export.check(top, marked.replace("$84", "")))
        self.assertTrue(export.check(top, marked.replace(long_text, long_text[:24])))

    def test_lost_link_target_is_detected(self):
        top = [block("paragraph", text("官网", link={"href": "https://a.com"}))]
        marked = export.export(top)[0]
        self.assertTrue(export.check(top, marked.replace("https://a.com", "")))


if __name__ == "__main__":
    unittest.main()
