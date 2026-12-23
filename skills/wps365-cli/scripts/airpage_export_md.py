#!/usr/bin/env python3
"""把智能文档（AirPage/.otl）导出为 Markdown。

为什么不用 `drive file-content get --format markdown`：
它会整表丢失。实测一篇 .otl，源文档 7 表（44 单元格）导出后剩 0 表、
25 标题剩 13，而 `is_partly_exported` 仍返回 false——该字段不能当完整性依据。
本脚本从 v1 块树（POST /v7/airpage/{id}/blocks）重建：emoji 原字符、公式源码、
链接 href、引用文档和列表层级都只有这里齐全。

用法：
    python3 airpage_export_md.py <file_id> -o out.md
    python3 airpage_export_md.py <file_id> -o out.md --front-matter
    python3 airpage_export_md.py <file_id> --stdout

完整性校验总是执行：独立遍历源块树取出全部文字、emoji、公式、引用文档名和图注，
与产物里实际写出的内容逐字符比对；链接地址另外逐个核对。不一致即以非 0 退出、不写文件。
--allow-loss 可降级为警告。图片只留占位；字号、颜色、下划线等 Markdown 没有的样式不保留。
"""
import argparse
import datetime
import re
import sys
import unicodedata

from _airpage_common import read_top, walk


# 渲染时用私有区字符标记「来自源文档的内容」，校验只看标记内的字符，写出前去掉。
OPEN, CLOSE = "\ue000", "\ue001"
INLINE = {"text", "emoji", "latex", "WPSDocument", "br"}
STYLES = ("bold", "italic", "strike", "code")
# v1 的 codeBlock 用数字表示语言；2026-12-23 用 convert 逐个实测。未列出的导出为无语言代码块。
LANGUAGES = {
    2: "css", 3: "go", 4: "python", 5: "shell", 7: "markdown", 8: "lua", 11: "swift", 12: "typescript",
    13: "sql", 14: "ruby", 16: "java", 17: "json", 18: "php", 19: "javascript", 20: "cpp", 21: "html",
    23: "r", 25: "bash", 26: "csharp", 27: "dockerfile", 29: "latex", 30: "makefile", 32: "rust",
    33: "nginx", 38: "kotlin", 41: "scala", 43: "yaml", 44: "mermaid",
}
CHINESE_DIGITS = "零一二三四五六七八九"


def mark(text):
    return f"{OPEN}{text}{CLOSE}" if text else ""


def attrs_of(node):
    return node.get("attrs") if isinstance(node.get("attrs"), dict) else {}


def children_of(node):
    return node.get("content") if isinstance(node.get("content"), list) else []


def chinese_number(value):
    if value >= 100:
        return str(value)
    tens, ones = divmod(value, 10)
    text = ("" if tens == 1 else CHINESE_DIGITS[tens]) + "十" if tens else ""
    return text + (CHINESE_DIGITS[ones] if ones or not tens else "")


def breaks_bold(edge, outside):
    """** 内侧是标点、外侧又紧贴文字时，按 CommonMark 规则不算加粗标记。"""
    return (unicodedata.category(edge)[0] in "PS" and not outside.isspace()
            and unicodedata.category(outside)[0] not in "PS")


def link_target(url):
    return f"<{url}>" if re.search(r"[\s()]", url) else url


def styled(text, style, href, before=" ", after=" "):
    """一段同样式文字；首尾空白移到标记外，否则 `**粗 **` 不会生效。

    before / after 是紧邻的原文字符：`**可行。**后续` 这类写法 Markdown 不认，改用 <b>。
    """
    core = text.strip()
    if not core:
        return mark(text)
    lead, tail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()):]
    if "code" in style:
        fence = "`" * (max((len(run) for run in re.findall(r"`+", core)), default=0) + 1)
        pad = " " if len(fence) > 1 else ""
        out = f"{fence}{pad}{mark(core)}{pad}{fence}"
    else:
        out = mark(core)
    for name, marker in (("bold", "**"), ("italic", "*"), ("strike", "~~")):
        if name in style and name == "bold" and (
                breaks_bold(core[0], lead[-1:] or before) or breaks_bold(core[-1], tail[:1] or after)):
            out = f"<b>{out}</b>"
        elif name in style:
            out = f"{marker}{out}{marker}"
    if href:
        out = f"<{mark(core)}>" if core == href and not style else f"[{out}]({link_target(href)})"
    return lead + out + tail


def inline(nodes, unknown, newline="<br>", drop=()):
    """行内节点 -> Markdown。相邻同样式文字先合并，避免产出 `**a****b**`。"""
    runs = []
    for node in nodes or []:
        kind = node.get("type")
        attrs = attrs_of(node)
        if kind == "text":
            style = tuple(name for name in STYLES if attrs.get(name) and name not in drop)
            link = attrs.get("link")
            href = link.get("href") if isinstance(link, dict) else None
            text = node.get("content") or ""
            if runs and runs[-1][0] == "text" and runs[-1][2:] == (style, href):
                runs[-1] = ("text", runs[-1][1] + text, style, href)
            else:
                runs.append(("text", text, style, href))
        else:
            runs.append((kind, node))
    out = []

    def neighbour(position, edge):
        """相邻行内节点靠近本段一侧的原文字符；非文字节点按标点处理。"""
        if not 0 <= position < len(runs) or runs[position][0] == "br":
            return " "
        text = runs[position][1] if runs[position][0] == "text" else "$"
        return text[edge:][:1] or " " if edge else text[:1] or " "

    for position, run in enumerate(runs):
        if run[0] == "text":
            before, after = neighbour(position - 1, -1), neighbour(position + 1, 0)
            out.append(newline.join(styled(part, run[2], run[3], before, after) for part in run[1].split("\n")))
            continue
        kind, node = run
        attrs = attrs_of(node)
        if kind == "emoji":
            out.append(mark(attrs.get("emoji")))
        elif kind == "latex":
            out.append(f"${mark((attrs.get('latexStr') or '').strip())}$")
        elif kind == "WPSDocument":
            name, url = attrs.get("wpsDocumentName") or "未命名文档", attrs.get("wpsDocumentLink")
            out.append(f"[{mark(name)}]({link_target(url)})" if url else mark(name))
        elif kind == "br":
            out.append(newline)
        else:
            unknown.append(str(kind))
            out.append(f"<!-- 未导出: {kind} -->" + inline(children_of(node), unknown, newline, drop))
    return "".join(out)


class Renderer:
    def __init__(self):
        self.unknown = []
        self.counters = {}

    def number(self, listing):
        """有序项的序号文字；同一 list id 跨段落续号，换到上层时下层重新计数。"""
        key, level = listing.get("id"), listing.get("level") or 0
        levels = self.counters.setdefault(key, {})
        for deeper in [item for item in levels if item > level]:
            del levels[deeper]
        levels[level] = levels.get(level, 0) + 1
        return levels[level]

    def item_prefix(self, attrs):
        listing = attrs.get("listAttrs")
        if not isinstance(listing, dict):
            return None
        if listing.get("type") == 2:
            return f"{self.number(listing)}. "
        if listing.get("type") == 3:
            return "- [x] " if listing.get("styleType") == 8 else "- [ ] "
        return "- "

    def heading_number(self, attrs):
        """自动编号标题的编号不在文字里，按界面显示的样式补回来。"""
        listing = attrs.get("listAttrs")
        if not isinstance(listing, dict) or listing.get("type") != 2:
            return ""
        value = self.number(listing)
        text = chinese_number(value) if listing.get("styleType") == 12 else str(value)
        return text + {2: "、", 5: ") "}.get(listing.get("styleFormat"), ". ")

    def picture(self, node):
        attrs = attrs_of(node)
        name = attrs.get("sourceKey") or "image"
        self.unknown.append("picture(图片只留占位)")
        caption = mark((attrs.get("caption") or "").strip()) if isinstance(attrs.get("caption"), str) else ""
        return f"<!-- 图片未导出: {name} -->" + (f"*{caption}*" if caption else "")

    def cell(self, node, header):
        """单元格内的多个块用 <br> 连接；表头本来就是粗体，不重复加标记。"""
        parts = []
        for child in children_of(node):
            kind, attrs = child.get("type"), attrs_of(child)
            drop = ("bold",) if header or kind == "heading" else ()
            if kind == "picture":
                parts.append(self.picture(child))
            elif kind == "codeBlock":
                code = "".join(item.get("content") or "" for item in children_of(child))
                parts.append("<br>".join(styled(line, ("code",), None) for line in code.split("\n")))
            elif kind in ("paragraph", "heading", "blockQuote"):
                prefix = self.heading_number(attrs) if kind == "heading" else self.item_prefix(attrs) or ""
                parts.append(prefix + inline(children_of(child), self.unknown, drop=drop))
            elif kind in INLINE:
                parts.append(inline([child], self.unknown, drop=drop))
            else:
                self.unknown.append(str(kind))
                parts.append(f"<!-- 未导出: {kind} -->" + self.cell(child, header))
        return "<br>".join(part for part in parts if part)

    def table(self, node):
        rows = [
            [self.cell(cell, index == 0).replace("|", "\\|") for cell in children_of(row)]
            for index, row in enumerate(children_of(node))
        ]
        width = max((len(row) for row in rows), default=0)
        if not width:
            return []
        lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
        return [lines[0], "|" + "---|" * width, *lines[1:], ""]

    def blocks(self, nodes):
        lines = []
        depth = -1  # 上一个块的列表层级；-1 表示不在列表里
        for node in nodes or []:
            kind, attrs = node.get("type"), attrs_of(node)
            prefix = self.item_prefix(attrs) if kind == "paragraph" else None
            if prefix is None:
                if depth >= 0:
                    lines.append("")
                depth = -1
            if kind == "paragraph" and prefix is not None:
                depth = min(attrs["listAttrs"].get("level") or 0, depth + 1)
                indent = "    " * depth
                text = inline(children_of(node), self.unknown, newline=f"<br>\n{indent}    ")
                lines.append(indent + prefix + text)
            elif kind == "paragraph":
                items = children_of(node)
                if len(items) == 1 and items[0].get("type") == "latex":
                    lines += ["$$", mark((attrs_of(items[0]).get("latexStr") or "").strip()), "$$", ""]
                    continue
                text = inline(items, self.unknown, newline="  \n")
                if text.strip():
                    lines += [text, ""]
            elif kind == "heading":
                text = inline(children_of(node), self.unknown, newline=" ", drop=("bold",))
                if text.strip():
                    level = max(1, min(6, int(attrs.get("level") or 1)))
                    lines += [f"{'#' * level} {self.heading_number(attrs)}{text}", ""]
            elif kind == "blockQuote":
                text = inline(children_of(node), self.unknown, newline="  \n")
                lines += [f"> {line}".rstrip(" ") if not line.strip() else f"> {line}"
                          for line in text.split("\n")] + [""]
            elif kind == "highLightBlock":
                body = self.blocks(children_of(node))
                while body and not body[-1]:
                    body.pop()
                if attrs.get("emoji"):
                    body = [mark(attrs["emoji"]) + " " + (body[0] if body else ""), *body[1:]]
                lines += [f"> {line}".rstrip() if not line else f"> {line}"
                          for line in "\n".join(body).split("\n")] + [""]
            elif kind == "codeBlock":
                code = "".join(item.get("content") or "" for item in children_of(node)).replace("\xa0", " ")
                longest = max((len(run) for run in re.findall(r"^\s*(`{3,})", code, re.M)), default=2)
                fence = "`" * (longest + 1)
                lines += [fence + LANGUAGES.get(attrs.get("lang"), ""), mark(code), fence, ""]
            elif kind == "table":
                lines += self.table(node)
            elif kind == "hr":
                lines += ["---", ""]
            elif kind == "picture":
                lines += [self.picture(node), ""]
            elif kind == "pictureColumn":
                lines += self.blocks(children_of(node))
            elif kind in INLINE:
                lines += [inline([node], self.unknown), ""]
            else:
                self.unknown.append(str(kind))
                lines += [f"<!-- 未导出: {kind} -->", ""] + self.blocks(children_of(node))
        if depth >= 0:
            lines.append("")
        return lines


def squeeze(text):
    return re.sub(r"\s+", "", text)


def source_content(top):
    """不经过渲染器，独立按顺序取出源块树里的全部内容。"""
    parts = []
    for node in walk(top):
        kind, attrs = node.get("type"), attrs_of(node)
        if kind == "text":
            parts.append(node.get("content") or "")
        elif kind in ("emoji", "highLightBlock"):
            parts.append(attrs.get("emoji") or "")
        elif kind == "latex":
            parts.append(attrs.get("latexStr") or "")
        elif kind == "WPSDocument":
            parts.append(attrs.get("wpsDocumentName") or "未命名文档")
        elif kind == "picture" and isinstance(attrs.get("caption"), str):
            parts.append(attrs["caption"])
    return squeeze("".join(parts))


def source_links(top):
    links = []
    for node in walk(top):
        attrs = attrs_of(node)
        link = attrs.get("link")
        if node.get("type") == "text" and isinstance(link, dict) and link.get("href") and (node.get("content") or "").strip():
            links.append(link["href"])
        if node.get("type") == "WPSDocument" and attrs.get("wpsDocumentLink"):
            links.append(attrs["wpsDocumentLink"])
    return links


def rendered_content(marked):
    # 表格里的 | 会被转义；标记内其余字符与源文档完全相同
    pieces = re.findall(f"{OPEN}(.*?){CLOSE}", marked, re.S)
    return squeeze("".join(pieces).replace("\\|", "|"))


def first_difference(expected, actual):
    index = next((i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1]),
                 min(len(expected), len(actual)))
    return expected[max(0, index - 10):index + 40], actual[max(0, index - 10):index + 40]


def check(top, marked):
    """返回问题列表；空列表表示源内容逐字符写进了产物。"""
    # 源文字本身含 \| 时，两边同样归一化才可比
    expected = source_content(top).replace("\\|", "|")
    actual = rendered_content(marked)
    problems = []
    if expected != actual:
        want, got = first_difference(expected, actual)
        problems.append(f"内容不一致：源 {len(expected)} 字符，产物 {len(actual)} 字符；首个差异处 源「{want}」 产物「{got}」")
    plain = marked.replace(OPEN, "").replace(CLOSE, "").replace("\\|", "|")
    missing = [url for url in dict.fromkeys(source_links(top)) if url.replace("\\|", "|") not in plain]
    if missing:
        problems.append(f"丢失 {len(missing)} 个链接地址：{missing[:3]}")
    return problems


def self_test(top, marked):
    """逐一抽掉最短、最长的一段，校验器都必须报错；否则校验本身失效。"""
    pieces = [piece for piece in re.finditer(f"{OPEN}(.*?){CLOSE}", marked, re.S) if squeeze(piece.group(1))]
    if not pieces:
        return not source_content(top)
    return all(check(top, marked[:piece.start()] + marked[piece.end():])
               for piece in (min(pieces, key=lambda p: len(p.group(1))), max(pieces, key=lambda p: len(p.group(1)))))


def export(top):
    """(带标记的 Markdown, 未导出类型, 参与校验的块)。第 0 块是原生标题。"""
    renderer = Renderer()
    title_block = top[0] if top and top[0].get("type") == "title" else None
    body = top[1:] if title_block else top
    title = inline(children_of(title_block), renderer.unknown, newline=" ", drop=STYLES) if title_block else ""
    first = next((node for node in body if source_content([node])), None)
    if (title and first and first.get("type") == "heading" and attrs_of(first).get("level") == 1
            and source_content([first]) == source_content([title_block])):
        title, title_block = "", None  # 正文 H1 与标题栏相同，只写一次
    lines = ([f"# {title}", ""] if title else []) + renderer.blocks(body)
    out, fenced = [], None
    for line in "\n".join(lines).split("\n"):
        opening = re.match(rf"^[> ]*(`{{3,}})", line)
        if opening and (fenced is None or line.strip("> ") == fenced):
            fenced = opening.group(1) if fenced is None else None
        if line or fenced or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip("\n") + "\n", renderer.unknown, ([title_block] if title_block else []) + body


def main():
    ap = argparse.ArgumentParser(description="把智能文档导出为 Markdown（从块树重建）")
    ap.add_argument("file_id")
    ap.add_argument("-o", "--out", help="输出 .md 路径")
    ap.add_argument("--stdout", action="store_true", help="打印到标准输出")
    ap.add_argument("--front-matter", action="store_true", help="写入 file_id / 导出时间")
    ap.add_argument("--allow-loss", action="store_true", help="完整性不足时仅告警")
    a = ap.parse_args()

    if not a.out and not a.stdout:
        ap.error("需要 -o 或 --stdout")

    _, top = read_top(a.file_id)
    marked, unknown, checked = export(top)
    problems = check(checked, marked)
    valid = self_test(checked, marked)
    md = marked.replace(OPEN, "").replace(CLOSE, "")
    if a.front_matter:
        md = "\n".join([
            "---", f'source: "wps365:{a.file_id}"', f"exported_at: {datetime.date.today().isoformat()}",
            "exported_by: airpage_export_md.py", "---", "", "",
        ]) + md

    kinds = [node.get("type") for node in walk(top)]
    print(f"块统计: 表格 {kinds.count('table')} / 标题 {kinds.count('heading')} / 图片 {kinds.count('picture')}"
          f" / 引用文档 {kinds.count('WPSDocument')}", file=sys.stderr)
    print(f"完整性: {'逐字符一致' if not problems else '❌ 不一致'}（源 {len(source_content(checked))} 字符，"
          f"链接 {len(source_links(checked))} 个）", file=sys.stderr)
    print(f"校验自证: {'通过（抽掉任一段都能检出）' if valid else '⚠️ 无效——校验器检不出人为删除'}", file=sys.stderr)
    if unknown:
        counts = {name: unknown.count(name) for name in sorted(set(unknown))}
        print("⚠️ 只留占位、内容未导出: " + ", ".join(f"{k} ×{v}" for k, v in counts.items()), file=sys.stderr)
    for problem in problems:
        print(f"⚠️ {problem}", file=sys.stderr)
    if (problems or not valid) and not a.allow_loss:
        sys.exit("完整性校验未通过，未写出文件（要强制写出加 --allow-loss）")

    if a.stdout:
        sys.stdout.write(md)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(md)
        print(f"✅ {a.out}  ({len(md.encode())} 字节 / {md.count(chr(10))} 行)", file=sys.stderr)


if __name__ == "__main__":
    main()
