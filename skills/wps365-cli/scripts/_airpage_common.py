#!/usr/bin/env python3
"""Shared helpers for safe additive edits to existing WPS AirPage documents."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse


def cli_binary():
    configured = os.environ.get("WPS365_CLI")
    if configured:
        return configured
    found = shutil.which("wps365-cli")
    if found:
        return found
    fallback = Path.home() / ".local/bin/wps365-cli"
    if fallback.is_file():
        return str(fallback)
    raise RuntimeError("找不到 wps365-cli；请设置 WPS365_CLI 或安装到 ~/.local/bin")


# One argv entry above the OS limit fails with "Argument list too long" (macOS: 1 MB for
# the whole command line, Linux: 128 KB per entry), so larger bodies go through --file.
DATA_ARGV_LIMIT = 60_000


def cli(*args):
    args = list(args)
    body_file = None
    if "--data" in args:
        position = args.index("--data")
        body = args[position + 1]
        if len(body.encode("utf-8")) > DATA_ARGV_LIMIT:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as out:
                out.write(body)
            body_file = out.name
            args[position:position + 2] = ["--file", body_file]
    try:
        proc = subprocess.run([cli_binary(), *args], capture_output=True, text=True)
    finally:
        if body_file:
            os.unlink(body_file)
    if not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or "wps365-cli returned no JSON")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"wps365-cli returned non-JSON for {' '.join(args)}: "
            f"{proc.stdout[:300]} {proc.stderr[:300]}"
        ) from exc
    if proc.returncode or data.get("code") not in (0, None):
        raise RuntimeError(json.dumps(data, ensure_ascii=False))
    return data


def document_title(file_name):
    """Retain the explicit destination name's numbering and rename suffixes."""
    title = file_name[:-4] if file_name.endswith(".otl") else file_name
    if not title.strip() or "\n" in title or "\r" in title:
        raise ValueError("智能文档标题必须是非空的单行文本")
    return title


def set_native_title(file_id, title, *, cli_call=None):
    """Fill a newly created document's title and require exact v2 readback."""
    if not title.strip() or "\n" in title or "\r" in title:
        raise ValueError("智能文档标题必须是非空的单行文本")
    # The plain Markdown example retains its own CLI error/exit semantics.
    call = cli_call or cli
    try:
        updated = call(
            "airpage", "block", "update", file_id, "--block-id", "title",
            "--content", title, "--token-type", "delegated", "-o", "json",
        )
        if updated.get("code") != 0:
            raise RuntimeError(f"title update rejected: {updated}")
        response = call(
            "airpage", "block", "get", file_id, "--block-id", "title",
            "--token-type", "delegated", "-o", "json",
        )
        if response.get("code") != 0:
            raise RuntimeError(f"title readback rejected: {response}")
        block = response["data"]["block"]["title"]
        if block["block_id"] != "title":
            raise RuntimeError("title readback returned a different block")
        actual = "".join(element["text"]["attributes"]["content"] for element in block["elements"])
        if actual != title:
            raise RuntimeError(f"title mismatch: expected={title!r}, actual={actual!r}")
    except Exception as exc:
        raise RuntimeError(f"原生标题写入/回读验收失败（file_id={file_id}）：{exc}") from exc
    return actual


def b64(value):
    return base64.b64encode(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")


def unb64(value):
    return json.loads(base64.b64decode(value))


def read_top(file_id):
    response = cli(
        "api", "post", f"/v7/airpage/{file_id}/blocks",
        "--data", json.dumps({"arg": b64({"blockId": "doc"})}), "-o", "json",
    )
    decoded = unb64(response["data"]["result"])
    roots = decoded.get("blocks") or []
    if len(roots) != 1 or roots[0].get("type") != "doc":
        raise RuntimeError("unexpected AirPage blocks response: missing single doc root")
    return decoded, roots[0].get("content") or []


def create_blocks(file_id, index, blocks):
    response = cli(
        "api", "post", f"/v7/airpage/{file_id}/blocks/create",
        "--data", json.dumps({"arg": b64({
            "blockId": "doc", "index": index, "content": blocks,
        })}), "-o", "json",
    )
    return unb64(response["data"]["result"])


def delete_range(file_id, start, end):
    """Delete top-level blocks [start, end); indexes are read_top() positions (0 = title)."""
    if not 1 <= start < end:
        raise ValueError(f"无效的删除区间：[{start}, {end})，第 0 块是原生标题，不能删除")
    cli(
        "api", "post", f"/v7/airpage/{file_id}/blocks/delete",
        "--data", json.dumps({"arg": b64({"blockId": "doc", "startIndex": start, "endIndex": end})}),
        "-o", "json",
    )


def response_header(headers, *names):
    for name in names:
        match = re.search(rf"^{re.escape(name)}:\s*(.+?)\r?$", headers, re.I | re.M)
        if match:
            return match.group(1).strip()
    raise RuntimeError(f"missing storage response header: {names}")


def upload_attachment(file_id, path, upload_name=None):
    """Upload one local file as an AirPage attachment and return its attachment id."""
    path = Path(path)
    raw = path.read_bytes()
    name = upload_name or f"{hashlib.sha256(raw).hexdigest()[:12]}-{path.name}"
    request = cli(
        "api", "post", f"/v7/coop/files/{file_id}/attachments/upload/address",
        "--token-type", "delegated",
        "--data", json.dumps({
            "name": name,
            "size": len(raw),
            "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            "md5": hashlib.md5(raw).hexdigest(),
            "internal": False,
        }), "-o", "json",
    )["data"]
    store = request["request"]
    command = ["curl", "-sS", "-D", "-", "-o", "/dev/null", "-X", store.get("method") or "PUT"]
    for header_name, value in (store.get("headers") or {}).items():
        command.extend(["-H", f"{header_name}: {value}"])
    command.extend(["--data-binary", "@-", store["url"]])
    proc = subprocess.run(command, input=raw, capture_output=True)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
    headers = proc.stdout.decode("latin1")
    statuses = re.findall(r"HTTP/\S+\s+(\d+)", headers)
    if not statuses or statuses[-1] not in {"200", "201", "204"}:
        raise RuntimeError(f"attachment store failed: {headers[:600]}")
    complete = cli(
        "api", "post", f"/v7/coop/files/{file_id}/attachments/upload/complete",
        "--token-type", "delegated",
        "--data", json.dumps({
            "upload_id": request["upload_id"],
            "params": {
                "etag": response_header(headers, "etag"),
                "key": response_header(headers, "newfilename", "x-asimov-request-id2"),
            },
        }), "-o", "json",
    )["data"]
    return complete["attachment_id"]


def export_attachments(file_id):
    exported = cli(
        "api", "post", f"/v7/airpage/{file_id}/export_to_json",
        "--data", "{}", "-o", "json",
    )["data"]
    result = {}
    for item in exported.get("attachment_list", []):
        attachment_id = item.get("id")
        if not attachment_id:
            continue
        digest = (item.get("hash") or {}).get("sum")
        result[attachment_id] = digest.lower() if isinstance(digest, str) else None
    return result


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def collect_text(value):
    return "".join(
        item.get("content", "")
        for item in walk(value)
        if item.get("type") == "text" and isinstance(item.get("content"), str)
    )


def count_types(value):
    """Node counts by type. Integer attrs such as listAttrs.type are not node types."""
    counts = {}
    for item in walk(value):
        kind = item.get("type")
        if isinstance(kind, str) and kind:
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def picture_source_keys(value):
    return {
        item.get("attrs", {}).get("sourceKey")
        for item in walk(value)
        if item.get("type") == "picture" and item.get("attrs", {}).get("sourceKey")
    }


def wps_document_refs(value):
    return [
        item.get("attrs", {})
        for item in walk(value)
        if item.get("type") == "WPSDocument"
    ]


def resolve_anchor(top, mode, value=None):
    if mode == "append":
        return len(top)
    if mode.endswith("heading"):
        matches = [
            index for index, block in enumerate(top)
            if block.get("type") == "heading" and collect_text(block).strip() == value
        ]
    else:
        matches = [index for index, block in enumerate(top) if block.get("id") == value]
    if len(matches) != 1:
        raise RuntimeError(f"插入锚点必须唯一，当前命中 {len(matches)} 个：{value}")
    return matches[0] + (1 if mode.startswith("after") else 0)


def section_append_index(top, heading_text):
    matches = [
        index for index, block in enumerate(top)
        if block.get("type") == "heading" and collect_text(block).strip() == heading_text
    ]
    if len(matches) != 1:
        raise RuntimeError(f"章节标题必须唯一，当前命中 {len(matches)} 个：{heading_text}")
    start = matches[0]
    level = top[start].get("attrs", {}).get("level")
    end = len(top)
    for index in range(start + 1, len(top)):
        block = top[index]
        if block.get("type") != "heading":
            continue
        candidate = block.get("attrs", {}).get("level")
        if isinstance(level, int) and isinstance(candidate, int) and candidate <= level:
            end = index
            break
    while end > start + 1:
        block = top[end - 1]
        if block.get("type") == "paragraph" and not block.get("content"):
            end -= 1
        else:
            break
    return end


def canonical_link_id(url):
    if not isinstance(url, str):
        return None
    parts = [part for part in urlparse(url).path.split("/") if part]
    try:
        marker = parts.index("l")
        return parts[marker + 1]
    except (ValueError, IndexError):
        return None


def ensure_old_blocks_preserved(before, after, inserted_ids):
    if any(not item for item in inserted_ids):
        raise RuntimeError("新插入块缺少 id，不能验证原文保持不变")
    remaining = [block for block in after if block.get("id") not in inserted_ids]
    if remaining != before:
        raise RuntimeError("插入后原有顶层 blocks 内容或顺序发生变化")


# ---------------------------------------------------------------------------
# Numbered headings: blocks/convert turns "## 3. 标题" / "### 2.1 标题" into an
# auto-numbered list heading. The digits are removed from the text and replaced
# by attrs.listAttrs (type=2). Every heading level lands on list level 0, so
# 2.1 and 2.1.1 share one flat sequence. Each convert call (and every
# non-matching heading in between) starts a new list id that restarts at 1.
# "### 1.5 倍速" loses "1.5"; "### 1.0" becomes an empty heading.
#
# Measured trigger (2026-11-21): two or more numeric segments ("1.5", "3.1.",
# "1.0") followed by anything, or one segment followed by "." or ")" and then
# whitespace or end of text ("10. ", "12) "). "2.无空格", "1)无空格", "(1)",
# "1、", "一、", "①", "v1.2" and "7.x" stay plain text.
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_ATX_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_NUMERIC_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*[.)]?\s*$")


def markdown_lines_outside_fences(lines):
    """Yield (index, line) for source lines outside backtick or tilde fences."""
    fence = None
    for index, line in enumerate(lines):
        match = _FENCE_RE.match(line.rstrip("\r\n"))
        if fence is not None:
            if match and match[1].startswith(fence) and not match[2].strip(" \t"):
                fence = None
            continue
        if match and (match[1][0] == "~" or "`" not in match[2]):
            fence = match[1]
            continue
        yield index, line


CHUNK_LIMIT = 17_500
_LIST_OR_INDENT_RE = re.compile(r"^(?:\s|[-*+][ \t]|\d+[.)][ \t]|\|)")


def _pack_sections(lines, starts, limit):
    chunks = []
    current = ""
    boundaries = sorted({0, *starts}) + [len(lines)]
    for start, end in zip(boundaries, boundaries[1:]):
        section = "".join(lines[start:end])
        if current and len((current + section).encode("utf-8")) > limit:
            chunks.append(current)
            current = section
        else:
            current += section
    return chunks + [current] if current else chunks


def split_markdown(content, limit=CHUNK_LIMIT):
    """Split Markdown for blocks/convert: at H2 first, then any heading, then blank lines.

    Fenced code, tables and lists are never cut. Raises when one such unit alone is too big.
    """
    def h2(lines):
        return [i for i, line in markdown_lines_outside_fences(lines)
                if re.match(r"^ {0,3}##(?:[ \t]|[\r\n]|$)", line)]

    def any_heading(lines):
        return [i for i, line in markdown_lines_outside_fences(lines)
                if re.match(r"^ {0,3}#{1,6}(?:[ \t]|[\r\n]|$)", line)]

    def paragraphs(lines):
        outside = dict(markdown_lines_outside_fences(lines))
        return [i for i, line in outside.items()
                if line.strip() and not _LIST_OR_INDENT_RE.match(line)
                and i - 1 in outside and not outside[i - 1].strip()]

    chunks = [content] if content else []
    for find in (h2, any_heading, paragraphs):
        pieces = []
        for chunk in chunks:
            if len(chunk.encode("utf-8")) <= limit:
                pieces.append(chunk)
                continue
            lines = chunk.splitlines(keepends=True)
            pieces.extend(_pack_sections(lines, find(lines), limit))
        chunks = pieces
    oversized = [len(chunk.encode("utf-8")) for chunk in chunks if len(chunk.encode("utf-8")) > limit]
    if oversized:
        raise RuntimeError(
            f"one code block, table or list exceeds the {limit}-byte conversion limit: {oversized}; "
            "split it in the source Markdown"
        )
    return chunks


def markdown_headings(markdown):
    """ATX heading texts in source order, skipping fenced code blocks."""
    headings = []
    for _, line in markdown_lines_outside_fences(markdown.splitlines()):
        match = _ATX_RE.match(line)
        if match:
            headings.append((len(match.group(1)), (match.group(2) or "").strip()))
    return headings


def markdown_inline_plain(text):
    """Rough plain text of inline Markdown, enough to compare with converted text."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    for marker in ("**", "__", "~~", "`"):
        text = text.replace(marker, "")
    return text


def is_list_numbered_heading(block):
    return block.get("type") == "heading" and "listAttrs" in (block.get("attrs") or {})


def list_numbered_headings(top):
    """Top-level headings that still carry auto-numbering (v1 block shape)."""
    return [(index, collect_text(block)) for index, block in enumerate(top) if is_list_numbered_heading(block)]


def stripped_number_prefix(source_text, converted_text):
    """Return the literal numeric prefix convert removed, or None when it cannot be proven."""
    plain = markdown_inline_plain(source_text).strip()
    if converted_text and not plain.endswith(converted_text):
        return None
    prefix = plain[: len(plain) - len(converted_text)] if converted_text else plain
    return prefix if prefix.strip() and _NUMERIC_PREFIX_RE.match(prefix) else None


def _without_list_numbering(block, prefix):
    """Copy of a list-numbered block (any type) with the number written back as text."""
    attrs = {key: value for key, value in (block.get("attrs") or {}).items()
             if key not in ("listAttrs", "contentIndent")}
    content = [dict(item) for item in (block.get("content") or [])]
    if not prefix:
        pass
    elif content and content[0].get("type") == "text":
        content[0]["content"] = prefix + content[0].get("content", "")
    else:
        content.insert(0, {"type": "text", "content": prefix.rstrip() if not content else prefix})
    restored = {key: value for key, value in block.items() if key not in ("attrs", "content", "id")}
    restored.update({"attrs": attrs, "content": content})
    return restored


def plain_heading(block, prefix):
    """Copy of a list-numbered heading with the number written back as text."""
    restored = _without_list_numbering(block, prefix)
    restored["type"] = "heading"
    return restored


def restore_numbered_headings(blocks, markdown):
    """Undo convert's auto-numbering in-place on converted blocks, before create.

    Headings are paired with the source ATX headings by order. Every heading that
    carries listAttrs gets its literal number prefix back and loses the list
    attributes. Raises RuntimeError instead of guessing when pairing fails.
    Returns the number of restored headings.
    """
    converted = [index for index, block in enumerate(blocks) if block.get("type") == "heading"]
    sources = markdown_headings(markdown)
    if not any(is_list_numbered_heading(blocks[index]) for index in converted):
        return 0
    if len(converted) != len(sources):
        raise RuntimeError(
            f"标题数对不上，无法安全恢复编号：convert {len(converted)} 个，源 Markdown {len(sources)} 个"
            "（可能用了 setext 或引用里的标题）"
        )
    restored = 0
    for index, (level, source_text) in zip(converted, sources):
        block = blocks[index]
        if (block.get("attrs") or {}).get("level") != level:
            raise RuntimeError(f"标题层级对不上：{source_text!r}")
        if not is_list_numbered_heading(block):
            continue
        prefix = stripped_number_prefix(source_text, collect_text(block))
        if prefix is None:
            raise RuntimeError(f"无法确认被吞掉的编号：源 {source_text!r} → 转换后 {collect_text(block)!r}")
        blocks[index] = plain_heading(block, prefix)
        restored += 1
    return restored


_TABLE_DELIMITER_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")


def _markdown_table_cells(line):
    """Split one pipe-table row the way convert does: on every unescaped '|'."""
    row = line.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|") and not row.endswith("\\|"):
        row = row[:-1]
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row)]


def markdown_tables(markdown):
    """Pipe tables outside fences: one list of rows per table, header first, delimiter row dropped."""
    lines = list(markdown_lines_outside_fences(markdown.splitlines()))
    tables = []
    position = 0
    while position < len(lines):
        index, line = lines[position]
        following = lines[position + 1] if position + 1 < len(lines) else None
        if ("|" in line and following and following[0] == index + 1
                and "|" in following[1] and _TABLE_DELIMITER_RE.match(following[1])):
            rows = [_markdown_table_cells(line)]
            position += 2
            previous = following[0]
            while position < len(lines):
                index, line = lines[position]
                if index != previous + 1 or "|" not in line or not line.strip():
                    break
                rows.append(_markdown_table_cells(line))
                previous = index
                position += 1
            tables.append(rows)
            continue
        position += 1
    return tables


def is_list_numbered_paragraph(block):
    return block.get("type") == "paragraph" and ((block.get("attrs") or {}).get("listAttrs") or {}).get("type") == 2


def list_numbered_table_cells(top):
    """Table cell paragraphs that convert turned into one-item ordered lists (every cell shows '1.')."""
    found = []
    for index, block in enumerate(top):
        if block.get("type") == "table":
            found.extend((index, collect_text(item)) for item in walk(block) if is_list_numbered_paragraph(item))
    return found


def restore_numbered_table_cells(blocks, markdown):
    """Undo convert's ordered-list conversion of table cells like '| 1. 采集 |', in place, before create.

    convert strips the number and gives every such cell its own list, so each one renders as
    "1.". Tables are paired with the source pipe tables by order and cells by position; the
    literal prefix is recovered from the source cell. Raises RuntimeError instead of guessing.
    Returns the number of restored cells.
    """
    tables = [block for block in blocks if block.get("type") == "table"]
    if not any(is_list_numbered_paragraph(item) for table in tables for item in walk(table)):
        return 0
    sources = markdown_tables(markdown)
    if len(tables) != len(sources):
        raise RuntimeError(f"表格数对不上，无法安全恢复单元格编号：convert {len(tables)} 个，源 Markdown {len(sources)} 个")
    restored = 0
    for table, source_rows in zip(tables, sources):
        if not any(is_list_numbered_paragraph(item) for item in walk(table)):
            continue
        rows = [row for row in table.get("content") or [] if row.get("type") == "tableRow"]
        if len(rows) != len(source_rows):
            raise RuntimeError(f"表格行数对不上：convert {len(rows)} 行，源 Markdown {len(source_rows)} 行")
        for row, source_cells in zip(rows, source_rows):
            cells = [cell for cell in row.get("content") or [] if cell.get("type") == "tableCell"]
            for column, cell in enumerate(cells):
                paragraphs = cell.get("content") or []
                for position, paragraph in enumerate(paragraphs):
                    if not is_list_numbered_paragraph(paragraph):
                        continue
                    text = collect_text(paragraph)
                    if column >= len(source_cells) or len(paragraphs) != 1:
                        raise RuntimeError(f"无法定位单元格的源文字：{text!r}")
                    prefix = stripped_number_prefix(source_cells[column], text)
                    if prefix is None:
                        raise RuntimeError(f"无法确认单元格被吞掉的编号：源 {source_cells[column]!r} → 转换后 {text!r}")
                    paragraphs[position] = _without_list_numbering(paragraph, prefix)
                    restored += 1
    return restored


def write_json(path, value):
    if not path:
        return
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cloud_path(drive_id, file_id):
    data = cli("drive", "file-path", "get", drive_id, file_id, "-o", "json")["data"]
    return " / ".join(item["name"] for item in data.get("paths", []))
