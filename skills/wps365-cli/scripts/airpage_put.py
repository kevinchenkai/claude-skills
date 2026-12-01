#!/usr/bin/env python3
"""把本地 Markdown 灌进一个新建的 WPS 智能文档（otl），并验证内容真的到位。

用法:
    python3 airpage_put.py <parent-folder-id> <标题> <本地.md> [--drive 6lABZaR]
        [--keep-auto-numbering]

为什么要有这个脚本：建档 → convert → create 三步都要 base64 套 JSON，
手写极易出错；而且必须用 blocks 查询验收（markdown 抽取会丢表格，
照它核对会误判成失败并重复插入）。这里把整条链和验收一起固化。

本脚本只处理不含图片的普通 Markdown；富媒体报告请用 airpage_publish.py。
"## 3. 标题" / "### 2.1 标题" 会被 convert 变成自动编号列表标题、数字被吞掉，
默认在写入前把编号写回标题文字（见 _airpage_common.restore_numbered_headings）。
"""
import base64, json, subprocess, sys, argparse
from _airpage_common import (
    document_title, list_numbered_headings, list_numbered_table_cells, restore_numbered_headings,
    restore_numbered_table_cells, set_native_title,
)

def cli(*args, stdin=None):
    r = subprocess.run(["wps365-cli", *args], capture_output=True, text=True, input=stdin)
    if r.returncode != 0 and not r.stdout.strip():
        sys.exit(f"命令失败: {' '.join(args)}\n{r.stderr.strip()}")
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        # 错命令会退回打印帮助且 exit 0 —— 必须当失败处理
        sys.exit(f"未拿到 JSON（多半是命令名或参数错了）: {' '.join(args)}\n{r.stdout[:300]}")
    if r.returncode or data.get("code") not in (0, None):
        sys.exit(f"命令失败: {' '.join(args)}\n{json.dumps(data, ensure_ascii=False)}")
    return data

def b64(obj):
    return base64.b64encode(json.dumps(obj, ensure_ascii=False).encode()).decode()

def unb64(s):
    return json.loads(base64.b64decode(s))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("parent"); ap.add_argument("title"); ap.add_argument("md")
    ap.add_argument("--drive", default="6lABZaR")
    ap.add_argument("--keep-auto-numbering", action="store_true",
                    help="保留 convert 生成的标题和表格单元格自动编号（默认写回编号文字）")
    a = ap.parse_args()

    name = a.title if a.title.endswith(".otl") else a.title + ".otl"  # 带点的名字必须显式补 .otl
    document_title(name)  # 在创建任何云端文件前拒绝空标题/换行。
    content = open(a.md, encoding="utf8").read()

    d = cli("api", "post", "/v7/airpage/files", "--data", json.dumps({
        "drive_id": a.drive, "parent_id": a.parent, "name": name,
        "template_id": "", "on_name_conflict": "rename"}, ensure_ascii=False), "-o", "json")["data"]
    fid, url = d["id"], d["link_url"]
    if d["name"] != name:
        print(f"⚠️  重名被静默改成 {d['name']}（原名已存在）—— 如不需要请删掉这份")

    converted = unb64(cli("api", "post", f"/v7/airpage/{fid}/blocks/convert",
                          "--data", json.dumps({"arg": b64({"format": "markdown", "content": content})}),
                          "-o", "json")["data"]["result"])
    if converted.get("attachments"):
        # convert 只产生 picture 占位块，不会上传本地图片；不能留下看似成功的空壳文档。
        cli("drive", "file", "delete", a.drive, fid, "-o", "json")
        sys.exit("❌ 检测到 Markdown 图片，已删除本次空文档。请改用 scripts/airpage_publish.py。")
    blocks = converted["blocks"]
    restored = restored_cells = 0
    if not a.keep_auto_numbering:
        try:
            restored = restore_numbered_headings(blocks, content)
            restored_cells = restore_numbered_table_cells(blocks, content)
        except RuntimeError as exc:
            cli("drive", "file", "delete", a.drive, fid, "-o", "json")
            sys.exit(f"❌ {exc}\n已删除本次空文档；可改写标题编号，或加 --keep-auto-numbering。")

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

    print(f"送入 {len(blocks)} block / 文档实有 {len(top)} block  {kinds}")
    print(f"表格: 送入 {sum(1 for b in blocks if b.get('type')=='table')} / 实有 {kinds.get('table',0)}")
    if kinds.get("table", 0) < sum(1 for b in blocks if b.get("type") == "table"):
        sys.exit("❌ 表格数量对不上，请人工核对（不要盲目重插，会插出重复内容）")
    if restored:
        print(f"标题编号已写回文字：{restored} 个")
    if restored_cells:
        print(f"表格单元格编号已写回文字：{restored_cells} 个")
    numbered = list_numbered_headings(top)
    if numbered and not a.keep_auto_numbering:
        sys.exit(f"❌ 标题仍带自动编号（目录会错乱）：{numbered[:5]}\n文档已保留：{url}")
    numbered_cells = list_numbered_table_cells(top)
    if numbered_cells and not a.keep_auto_numbering:
        sys.exit(f"❌ 表格单元格仍是自动编号（每格都显示 1.）：{numbered_cells[:5]}\n文档已保留：{url}")
    cli("drive", "file-path", "get", a.drive, fid, "-o", "json")
    try:
        title = set_native_title(fid, document_title(d["name"]), cli_call=cli)
    except (RuntimeError, SystemExit) as exc:
        sys.exit(f"❌ {exc}\n正文已创建，保留文档供修复：{url}；不要重新创建同名副本。")
    print(f"原生标题已写入并回读验收：{title}")
    print(f"✅ {d['name']}\n   {url}")

if __name__ == "__main__":
    main()
