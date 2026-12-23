#!/usr/bin/env python3
"""把本地 Markdown 灌进一个新建的 WPS 智能文档（otl），并验证内容真的到位。

用法:
    python3 airpage_put.py <parent-folder-id> <标题> <本地.md> [--drive 6lABZaR]
        [--keep-auto-numbering] [--allow-suspicious]

为什么要有这个脚本：建档 → convert → create 三步都要 base64 套 JSON，
手写极易出错；而且必须用 blocks 查询验收（markdown 抽取会丢表格，
照它核对会误判成失败并重复插入）。这里把整条链和验收一起固化。

本脚本只处理不含图片的普通 Markdown；富媒体报告请用 airpage_publish.py。
写云端之前先跑 markdown_lint.py，命中会变样的写法就停，不建档。
长文按标题分块转换和写入。正文写入前失败会删掉本次空文档；写了一部分后失败则保留并给出链接。
"## 3. 标题" / "### 2.1 标题" 会被 convert 变成自动编号列表标题、数字被吞掉，
默认在写入前把编号写回标题文字（见 _airpage_common.restore_numbered_headings）。
"""
import argparse, json, sys
import _airpage_common as common
from _airpage_common import (
    b64, document_title, list_numbered_headings, list_numbered_table_cells, restore_numbered_headings,
    restore_numbered_table_cells, set_native_title, split_markdown, unb64,
)
from markdown_lint import require_clean


def cli(*args):
    """公共 cli()，但失败时直接给出一行错误并退出，不抛 traceback。"""
    try:
        return common.cli(*args)
    except RuntimeError as exc:
        sys.exit(f"命令失败: {' '.join(str(arg)[:120] for arg in args)}\n{exc}")


def discard_shell(drive, file_id, url, reason):
    """删掉本次新建、还没有正文的空文档；删不掉就把 file_id 和链接报出来。"""
    try:
        cli("drive", "file", "delete", drive, file_id, "-o", "json")
    except SystemExit as exc:
        sys.exit(f"❌ {reason}\n空文档没有删掉，请手动处理：file_id={file_id} {url}\n{exc}")
    sys.exit(f"❌ {reason}\n已删除本次空文档。")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("parent"); ap.add_argument("title"); ap.add_argument("md")
    ap.add_argument("--drive", default="6lABZaR")
    ap.add_argument("--keep-auto-numbering", action="store_true",
                    help="保留 convert 生成的标题和表格单元格自动编号（默认写回编号文字）")
    ap.add_argument("--allow-suspicious", action="store_true",
                    help="源稿有会变样的写法时仍然写入（默认拒绝，见 markdown_lint.py）")
    a = ap.parse_args()

    # 建档之前能查的都先查完：标题、写法、分块。
    name = a.title if a.title.endswith(".otl") else a.title + ".otl"  # 带点的名字必须显式补 .otl
    document_title(name)
    with open(a.md, encoding="utf-8") as source:
        content = source.read()
    require_clean(content, a.allow_suspicious)
    chunks = split_markdown(content)

    d = cli("api", "post", "/v7/airpage/files", "--data", json.dumps({
        "drive_id": a.drive, "parent_id": a.parent, "name": name,
        "template_id": "", "on_name_conflict": "rename"}, ensure_ascii=False), "-o", "json")["data"]
    fid, url = d["id"], d["link_url"]
    if d["name"] != name:
        print(f"⚠️  重名被静默改成 {d['name']}（原名已存在）—— 如不需要请删掉这份")

    converted, restored, restored_cells = [], 0, 0
    try:
        for chunk in chunks:
            result = unb64(cli("api", "post", f"/v7/airpage/{fid}/blocks/convert",
                               "--data", json.dumps({"arg": b64({"format": "markdown", "content": chunk})}),
                               "-o", "json")["data"]["result"])
            if result.get("attachments"):
                # convert 只产生 picture 占位块，不会上传本地图片；不能留下看似成功的空壳文档。
                raise RuntimeError("检测到 Markdown 图片，请改用 scripts/airpage_publish.py。")
            if not a.keep_auto_numbering:
                restored += restore_numbered_headings(result["blocks"], chunk)
                restored_cells += restore_numbered_table_cells(result["blocks"], chunk)
            converted.append(result["blocks"])
    except (Exception, SystemExit, KeyboardInterrupt) as exc:
        discard_shell(a.drive, fid, url, str(exc) or type(exc).__name__)

    try:
        for blocks in converted:
            cli("api", "post", f"/v7/airpage/{fid}/blocks/create",
                "--data", json.dumps({"arg": b64({"blockId": "doc", "index": 1000000000, "content": blocks})}),
                "-o", "json")

        # 验收：code:0 不算数，必须回读真实结构（且不能用 markdown 抽取，它丢表格）
        got = unb64(cli("api", "post", f"/v7/airpage/{fid}/blocks",
                        "--data", json.dumps({"arg": b64({"blockId": "doc"})}), "-o", "json")["data"]["result"])
        top = got["blocks"][0]["content"]
        kinds = {}
        for b in top:
            kinds[b.get("type")] = kinds.get(b.get("type"), 0) + 1
        blocks = [block for part in converted for block in part]
        sent_tables = sum(1 for b in blocks if b.get("type") == "table")

        print(f"送入 {len(blocks)} block（{len(chunks)} 段）/ 文档实有 {len(top)} block  {kinds}")
        print(f"表格: 送入 {sent_tables} / 实有 {kinds.get('table', 0)}")
        if kinds.get("table", 0) < sent_tables or len(top) < len(blocks):
            raise RuntimeError("回读的块数对不上，请人工核对（不要盲目重插，会插出重复内容）")
        if restored:
            print(f"标题编号已写回文字：{restored} 个")
        if restored_cells:
            print(f"表格单元格编号已写回文字：{restored_cells} 个")
        numbered = list_numbered_headings(top)
        if numbered and not a.keep_auto_numbering:
            raise RuntimeError(f"标题仍带自动编号（目录会错乱）：{numbered[:5]}")
        numbered_cells = list_numbered_table_cells(top)
        if numbered_cells and not a.keep_auto_numbering:
            raise RuntimeError(f"表格单元格仍是自动编号（每格都显示 1.）：{numbered_cells[:5]}")
        cli("drive", "file-path", "get", a.drive, fid, "-o", "json")
        title = set_native_title(fid, document_title(d["name"]), cli_call=cli)
    except (Exception, SystemExit, KeyboardInterrupt) as exc:
        sys.exit(f"❌ {exc or type(exc).__name__}\n文档可能已有正文，已保留供核对：file_id={fid} {url}；"
                 "不要直接重跑，会建出同名副本。")
    print(f"原生标题已写入并回读验收：{title}")
    print(f"✅ {d['name']}\n   {url}")


if __name__ == "__main__":
    main()
