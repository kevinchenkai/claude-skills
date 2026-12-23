"""每条期望都来自 2026-12-23 用 blocks/convert 逐条实测的结果。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from markdown_lint import lint, require_clean

ALTERED = {
    "math": ["一次约 $0.000084；一百万次约 $84。", "价 $5，$6", "$5\n与 $6", "US$5 US$6", "| a |\n|---|\n| 约 $1 到 $2 元 |",
             "约 \\$1；约 \\$2"],
    "strike": ["约 1~2 到 3~4 天", "共~5 个，约~6 个"],
    "bold": ["这是**“引号”**的内容", "结论：**可行。**后续", "**A（b）**后", "**`code`**后", "**[l](http://a.b)**后"],
    "tag": ["类型 List<String> 与", "用 <repo> 占位", "x<y>z"],
    "dunder": ["改 __init__.py"],
    "front-matter": ["---\ntitle: x\n---\n\n正文"],
    "footnote": ["正文[^1]\n\n[^1]: 注释"],
}
KEPT = [
    "价格 $0.042 / 百万", "价 $ 5 与 $ 6", "价 5$ 与 6$", "`$5` 与 $6", "能量 $E=mc^2$ 和 $x$、$y$", "$$\na+b\n$$",
    "约 ＄1 到 ＄2", "约 1\\~2 到 3\\~4 天", "约 1～2 到 3～4 天", "1~2 ~ 3", "A~B，C ~D", "~~删掉~~ 的",
    "**可行**。后续", "结论：**可行。** 后续", "a**b**c", "**粗**，**体**", "2 ** 3 ** 4",
    "List\\<String>", "`List<String>`", "a <- b", "<https://a.com>", "第一行<br>第二行", "<b>x</b>",
    "`__init__`", "\\_\\_init\\_\\_", "foo__bar__baz", "__强调__ 字", "https://a.com/~x/~y",
    "```\n约 $1；约 $2 1~2 到 3~4 List<String>\n```", "---\n\n正文", "| `a\\|b` | c |\n|---|---|\n| 1~2 | 3~4 |",
]


class LintTest(unittest.TestCase):
    def test_altered_constructs_are_reported(self):
        for rule, samples in ALTERED.items():
            for sample in samples:
                with self.subTest(sample=sample):
                    self.assertIn(rule, {issue["rule"] for issue in lint(sample)})

    def test_safe_constructs_are_not_reported(self):
        for sample in KEPT:
            with self.subTest(sample=sample):
                self.assertEqual(lint(sample), [])

    def test_line_numbers(self):
        md = "---\na: b\n---\n# 标题\n\n第一行\n约 1~2 到 3~4 天\n\n```\nx\n```\n- **可行。**后续\n"
        self.assertEqual([(i["line"], i["rule"]) for i in lint(md)], [(1, "front-matter"), (7, "strike"), (12, "bold")])

    def test_require_clean_blocks_unless_allowed(self):
        with self.assertRaisesRegex(SystemExit, "第 1 行"):
            require_clean("约 1~2 到 3~4 天")
        self.assertEqual(require_clean("约 1~2 到 3~4 天", allow=True), 1)
        self.assertEqual(require_clean("正常"), 0)


if __name__ == "__main__":
    unittest.main()
