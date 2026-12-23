#!/usr/bin/env python3
"""用新的 Markdown 替换已有智能文档的整篇正文或其中一章，文件 id 和链接不变；默认只预检。

    python3 airpage_replace_body.py <drive-id> <file-id> new.md --whole
    python3 airpage_replace_body.py <drive-id> <file-id> chapter.md --section "三、知识库"
        [--expect-path "router / 报告.otl"] [--apply] [--backup-dir DIR]

--section 替换从该标题到下一个同级或更高级标题之前的内容，新 Markdown 必须以同级标题开头。
--whole 替换标题栏以外的全部正文，标题栏本身不动。

顺序是先插入、后删除：新内容用 airpage_insert_markdown.py 的流程写在旧内容后面并逐块核对，
确认旧块一个没变，才按块位置一次删掉旧内容。中途失败时旧内容还在；用相同参数重跑会接着做。
旧内容里有评论锚点时拒绝执行；新内容图片比旧内容少时，要显式加 --allow-fewer-pictures。
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import sys
import uuid
from pathlib import Path

import airpage_insert_markdown as insert
from _airpage_common import (
    collect_text, count_types, delete_range, export_attachments, markdown_headings, picture_source_keys,
    read_top, section_append_index, walk, write_json,
)


def target_range(top, section, markdown):
    """[start, end) of the blocks to replace, as read_top() positions."""
    if not top or top[0].get("type") != "title":
        raise SystemExit("文档第 0 块不是原生标题，停止")
    if section is None:
        return 1, len(top)
    end = section_append_index(top, section)  # raises unless the heading is unique
    start = next(i for i, block in enumerate(top)
                 if block.get("type") == "heading" and collect_text(block).strip() == section)
    level = (top[start].get("attrs") or {}).get("level")
    headings = markdown_headings(markdown)
    first_line = next((line for line in markdown.splitlines() if line.strip()), "")
    if not headings or not first_line.lstrip().startswith("#") or headings[0][0] != level:
        raise SystemExit(f"新 Markdown 必须以 {level} 级标题开头，与被替换的章节同级")
    if any(item[0] < level for item in headings):
        raise SystemExit(f"新 Markdown 里有比 {level} 级更高的标题，会打乱后面的章节")
    return start, end


def check_old_range(old, new_pictures, allow_fewer):
    if any(str(item.get("type")).startswith("rangeMark") for item in walk(old)):
        raise SystemExit("旧内容带评论锚点（rangeMark），删除会让批注脱锚，停止")
    pictures = count_types(old).get("picture", 0)
    if new_pictures < pictures and not allow_fewer:
        raise SystemExit(f"旧内容有 {pictures} 张图，新内容只有 {new_pictures} 张；确认要减少时加 --allow-fewer-pictures")


def insert_args(args, anchor, operation, receipt):
    argv = [args.drive_id, args.file_id, args.markdown, "--after-block", anchor, "--allow-duplicate-heading",
            "--operation-id", operation, "--state-dir", str(args.state_dir), "--result", str(receipt)]
    for name in ("expect_path", "asset_root", "backup_dir"):
        if getattr(args, name):
            argv += ["--" + name.replace("_", "-"), getattr(args, name)]
    for name in ("apply", "keep_auto_numbering", "allow_suspicious"):
        if getattr(args, name):
            argv.append("--" + name.replace("_", "-"))
    parser = insert.build_parser()
    return parser.parse_args(argv)


def run_insert(args, state, target_dir, receipt):
    parsed = insert_args(args, state["anchor"], state["operation"], receipt)
    with contextlib.redirect_stdout(sys.stderr):  # keep stdout for this command's own JSON
        return insert.run(parsed, "after-block", state["anchor"], target_dir)


def finish(args, state, inserted_ids):
    """Delete the old range once the readback proves exactly old + new, then verify the outcome."""
    before, start, end = state["before"], state["start"], state["end"]
    old, tail = before[start:end], before[end:]
    _, live = read_top(args.file_id)
    size = len(inserted_ids)

    def matches(position):
        new = live[position:position + size]
        return ([block.get("id") for block in new] == inserted_ids
                and live[:start] == before[:start] and live[position + size:] == tail)

    if live[start:end] == old and matches(end):
        delete_range(args.file_id, start, end)
        _, live = read_top(args.file_id)
    if not matches(start):
        raise SystemExit("正文与计划不符（可能有人同时编辑），已停止；旧内容或新内容可能并存，请核对后处理")
    if picture_source_keys(live) != set(export_attachments(args.file_id)):
        raise SystemExit("替换后图片与附件未闭合，请核对")
    return live


def main():
    parser = argparse.ArgumentParser(description="替换已有智能文档的整篇正文或一章，链接不变；默认只预检")
    parser.add_argument("drive_id")
    parser.add_argument("file_id", help="AirPage file id，不是短链码")
    parser.add_argument("markdown")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--section", help="要替换的章节标题，文字必须精确且唯一")
    scope.add_argument("--whole", action="store_true", help="替换标题栏以外的全部正文")
    parser.add_argument("--expect-path", help="云端完整路径必须等于此值")
    parser.add_argument("--asset-root", help="图片相对路径的根目录，默认 Markdown 所在目录")
    parser.add_argument("--allow-fewer-pictures", action="store_true")
    parser.add_argument("--allow-suspicious", action="store_true")
    parser.add_argument("--keep-auto-numbering", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-dir")
    parser.add_argument("--result")
    parser.add_argument("--state-dir", type=Path, default=insert.build_parser().get_default("state_dir"))
    args = parser.parse_args()
    target_dir = insert.state_dir_for(args)
    if not args.apply:
        return run(args, target_dir)
    with (target_dir / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return run(args, target_dir)


def run(args, target_dir):
    markdown = Path(args.markdown).expanduser().read_text(encoding="utf-8")
    request = hashlib.sha256(json.dumps([args.section, markdown, args.keep_auto_numbering]).encode()).hexdigest()
    journal = target_dir / "replace.json"
    receipt = target_dir / "replace-inserted.json"
    state = json.loads(journal.read_text(encoding="utf-8")) if journal.exists() else None
    if state and not receipt.exists() and not (target_dir / "pending.json").exists():
        state = None  # the previous run stopped before its first cloud write
    if state and state["request"] != request:
        raise SystemExit(f"该文档有未完成的替换，请用原来的 Markdown 和参数重跑：{journal}")

    if state is None:
        _, before = read_top(args.file_id)
        start, end = target_range(before, args.section, markdown)
        if start == end:
            raise SystemExit("没有可替换的旧内容；请改用 airpage_insert_markdown.py")
        state = {"request": request, "before": before, "start": start, "end": end,
                 "anchor": before[end - 1]["id"], "operation": uuid.uuid4().hex}
        preview = argparse.Namespace(**{**vars(args), "apply": False})
        plan = run_insert(preview, state, target_dir, receipt)
        old = before[start:end]
        check_old_range(old, plan["new_types"]["picture"], args.allow_fewer_pictures)
        print(json.dumps({
            "mode": "apply" if args.apply else "preview", "cloud_path": plan["cloud_path"],
            "scope": args.section or "整篇正文", "delete_range": [start, end], "delete_blocks": len(old),
            "delete_first": collect_text(old[0])[:60], "delete_last": collect_text(old[-1])[:60],
            "delete_types": count_types([{k: v for k, v in block.items() if k != "content"} for block in old]),
            "new_top_blocks": plan["new_top_blocks"], "new_types": plan["new_types"],
            "kept_before": start, "kept_after": len(before) - end,
        }, ensure_ascii=False, indent=2))
        if not args.apply:
            return
        receipt.unlink(missing_ok=True)
        insert.save_state(journal, state)

    if receipt.exists():
        inserted = json.loads(receipt.read_text(encoding="utf-8"))
    else:
        inserted = run_insert(args, state, target_dir, receipt)
    # The insert journal may still be pending if the last run died right after writing the receipt.
    live = finish(args, state, inserted["inserted_block_ids"])
    (target_dir / "pending.json").unlink(missing_ok=True)
    result = {
        "drive_id": args.drive_id, "file_id": args.file_id, "cloud_path": inserted["cloud_path"],
        "scope": args.section or "整篇正文", "deleted_blocks": state["end"] - state["start"],
        "inserted_blocks": len(inserted["inserted_block_ids"]), "top_blocks_after": len(live),
        "types_after": {k: count_types(live).get(k, 0) for k in ("heading", "table", "picture", "codeBlock")},
    }
    write_json(args.result, result)
    journal.unlink()
    receipt.unlink()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
