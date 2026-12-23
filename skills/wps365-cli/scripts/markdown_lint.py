#!/usr/bin/env python3
"""写入智能文档前检查 Markdown：找出 blocks/convert 会悄悄改样子的写法。

    python3 markdown_lint.py report.md     # 无问题退出码 0，有问题退出码 1

airpage_put / airpage_publish / airpage_insert_markdown / airpage_replace_body 在写云端之前
都会先跑它，命中就停；确认是有意的写法时加 --allow-suspicious。只读源文件，不联网、不改文件。
规则来自 2026-12-23 用 convert 接口逐条实测（CLI v0.3.6）。
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

from _airpage_common import _markdown_table_cells, markdown_lines_outside_fences


HTML_TAGS = set(
    "a abbr b big blockquote br center code col colgroup dd del details div dl dt em figcaption figure "
    "font h1 h2 h3 h4 h5 h6 hr i iframe img input ins kbd li mark ol p picture pre q s samp section small "
    "source span strike strong sub summary sup table tbody td tfoot th thead tr tt u ul var video".split()
)
HINTS = {
    "math": "两个 $ 之间会变成公式。金额改用全角 ＄，或用反引号包住；\\$ 转义无效",
    "strike": "两个 ~ 之间会变成删除线。改用全角 ～，或写成 \\~",
    "bold": "** 紧贴标点又紧贴文字时不生效，会留下星号。把标点或引号移到 ** 外面，或在外侧加空格",
    "tag": "会被当成 HTML 标签删掉。用反引号包住，或写成 \\<",
    "dunder": "双下划线会变成加粗并消失。用反引号包住",
    "front-matter": "文件开头的 front matter 会变成分割线和标题。先删掉",
    "footnote": "脚注不受支持，会变成错误的链接。改成括号说明或普通链接",
}

_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.S)
_TAG_RE = re.compile(r"<([A-Za-z][A-Za-z0-9-]*)(?:\s[^<>]*)?/?>")
_DUNDER_RE = re.compile(r"(?<!\w)__[a-z0-9]+(?:_[a-z0-9]+)*__(?!\w)")
_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]")
_BLOCK_START_RE = re.compile(r"^\s*(?:#{1,6}(?:\s|$)|[-*+]\s|\d+[.)]\s|>|\[\^[^\]]+\]:)")


def _blank(match, keep=0):
    """Replace a span by 'x', keeping length, line breaks and `keep` chars at both ends."""
    text = match.group(0)
    inner = re.sub(r"[^\n]", "x", text[keep:len(text) - keep])
    return text[:keep] + inner + text[len(text) - keep:]


def _mask(text):
    text = _CODE_RE.sub(lambda m: _blank(m, len(m.group(1))), text)
    text = re.sub(r"<!--.*?-->", _blank, text, flags=re.S)
    text = re.sub(r"\\[!-#%-/:-@\[-`{-~]", "..", text)  # every escape except \$
    text = re.sub(r"<(?:[A-Za-z][A-Za-z0-9+.-]*:|[^\s<>@]+@)[^\s<>]*>", _blank, text)
    text = re.sub(r"\]\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*(?:\s+\"[^\"]*\")?\)", lambda m: _blank(m, 1), text)
    return re.sub(r"https?://[^\s<>*|，。；、）」]+", _blank, text)


def _segments(markdown):
    """(first line number, text) for every inline scope: paragraph, heading, list item or table cell."""
    pending, start, previous = [], 0, None
    for index, line in markdown_lines_outside_fences(markdown.splitlines()):
        new_scope = (previous is None or index != previous + 1 or not line.strip()
                     or _BLOCK_START_RE.match(line) or line.lstrip().startswith("|"))
        if new_scope and pending:
            yield start, "\n".join(pending)
            pending = []
        after_blank = not pending
        previous = index
        if not line.strip():
            continue
        if line.lstrip().startswith("|"):
            for cell in _markdown_table_cells(line.replace("\\|", "¦")):
                yield index + 1, cell
            previous = None
            continue
        if after_blank and re.match(r"^(?: {4}|\t)", line) and not _BLOCK_START_RE.match(line):
            continue  # indented code, or a list continuation that is rarely worth checking
        if not pending:
            start = index + 1
        pending.append(line)
    if pending:
        yield start, "\n".join(pending)


def _flanking(text, begin, end):
    """CommonMark (can open, can close) for the delimiter run text[begin:end]."""
    before = text[begin - 1] if begin else " "
    after = text[end] if end < len(text) else " "

    def punctuation(char):
        return unicodedata.category(char)[0] in "PS"

    left = not after.isspace() and (not punctuation(after) or before.isspace() or punctuation(before))
    right = not before.isspace() and (not punctuation(before) or after.isspace() or punctuation(after))
    return left, right


def _looks_like_money(inner):
    if re.search(r"\\[A-Za-z]", inner):  # a LaTeX command such as \times
        return False
    return bool(_CJK_RE.search(inner) or inner[-1].isspace()
                or re.match(r"^\d[\d.,]*(?:\s+[A-Za-z ]+|[/,;:-])$", inner))


def _check_segment(text):
    masked = _mask(text)
    masked = re.sub(r"\$\$.+?\$\$", _blank, masked, flags=re.S)
    found = []

    def formula(match):
        if _looks_like_money(match.group(1)):
            found.append((match.start(), match.end(), "math"))
        return _blank(match)

    masked = re.sub(r"\$(?=[^\s$])([^$]+)\$", formula, masked)
    opener = None
    for run in re.finditer(r"~+", masked):
        if len(run.group()) != 1:
            continue
        can_open, can_close = _flanking(masked, *run.span())
        if opener is not None and can_close:
            found.append((opener, run.end(), "strike"))
            opener = None
        elif can_open and opener is None:
            opener = run.start()
    runs = [run for run in re.finditer(r"\*+", masked) if len(run.group()) >= 2]
    if len(runs) >= 2:
        opener, broken = None, []
        for run in runs:
            can_open, can_close = _flanking(masked, *run.span())
            if opener is not None and can_close:
                opener = None
            elif can_open and opener is None:
                opener = run
            elif can_open or can_close:
                broken.append(run)
        broken += [opener] if opener else []
        if broken:
            first = min(broken, key=lambda run: run.start())
            position = runs.index(next(run for run in runs if run.start() == first.start()))
            end = runs[min(position + 1, len(runs) - 1)].end()
            found.append((first.start(), end, "bold"))
    for match in _TAG_RE.finditer(masked):
        if match.group(1).lower() not in HTML_TAGS:
            found.append((*match.span(), "tag"))
    found.extend((*match.span(), "dunder") for match in _DUNDER_RE.finditer(masked))
    if re.match(r"^\s*\[\^[^\]]+\]:", text):
        found.append((0, len(text), "footnote"))
    return found


def lint(markdown):
    """List of {line, rule, text} for constructs blocks/convert would silently alter."""
    issues = []
    lines = markdown.splitlines()
    if lines and lines[0].strip() == "---":
        closing = next((i for i, line in enumerate(lines[1:60], 1) if line.strip() in ("---", "...")), None)
        if closing and any(re.match(r"^[\w-]+:", line) for line in lines[1:closing]):
            issues.append({"line": 1, "rule": "front-matter", "text": lines[1][:60]})
            markdown = "\n" * (closing + 1) + "\n".join(lines[closing + 1:])
    for start, text in _segments(markdown):
        for begin, end, rule in sorted(_check_segment(text)):
            issues.append({
                "line": start + text.count("\n", 0, begin), "rule": rule,
                "text": " ".join(text[max(0, begin - 6):end + 6].split())[:80],
            })
    return issues


def describe(issues, limit=20):
    rows = [f"  第 {item['line']} 行 [{item['rule']}] {item['text']}" for item in issues[:limit]]
    if len(issues) > limit:
        rows.append(f"  ……另有 {len(issues) - limit} 处")
    rows += [f"  {rule}: {HINTS[rule]}" for rule in HINTS if any(item["rule"] == rule for item in issues)]
    return "\n".join(rows)


def require_clean(markdown, allow=False):
    """Stop before any cloud write when the source would be altered; returns the issue count."""
    issues = lint(markdown)
    if issues and not allow:
        raise SystemExit(
            f"❌ Markdown 有 {len(issues)} 处写入后会变样，未写入云端：\n{describe(issues)}\n"
            "改好后重跑；确认是有意的写法时加 --allow-suspicious"
        )
    if issues:
        print(f"⚠️ 已放行 {len(issues)} 处会变样的写法：\n{describe(issues)}", file=sys.stderr)
    return len(issues)


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    issues = lint(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(describe(issues) if issues else "✅ 没有发现会变样的写法")
    sys.exit(1 if issues else 0)


if __name__ == "__main__":
    main()
