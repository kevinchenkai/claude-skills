# 智能文档创建、复制、导出与验收

本文件覆盖 AirPage/智能文档的通用工作流。富媒体协议细节见 [airpage-rich-media.md](airpage-rich-media.md)，定点修改见 [airpage-block-editing.md](airpage-block-editing.md) 和 [airpage-existing-doc-insertion.md](airpage-existing-doc-insertion.md)。

## 1. 创建纯 Markdown 智能文档

优先使用确定性脚本：

```bash
python3 scripts/airpage_put.py <folder_id> "文档标题" /abs/path/content.md \
  --drive <drive_id>
```

脚本负责创建 `.otl`、转换 Markdown、写入正文、补齐原生标题和回读验收。只有排查协议或维护脚本时，才直接研究底层 create/convert/upload 请求。

创建前先列目标目录并处理同名：

- 需要跳过：确认同名文档内容符合目标，再报告已存在。
- 需要新副本：使用明确的新名称。
- 需要替换：必须有用户授权，并采用可恢复或受控流程。
- API 返回 `name conflict` 时，不得把旧文件链接当成本次新建结果。

文档名称必须带 `.otl`。接口按最后一个 `.` 判断扩展名，所以 `00.报告` 这类带编号点号的名称也要
显式补成 `00.报告.otl`；`drive file create --file-type otl` 不能替代 AirPage 创建接口。

正文按标题分段转换和写入，单段上限 17.5KB；单个代码块、表格或列表超过上限时要先拆源稿。
正文写入前失败会删掉本次空文档；写到一半失败则保留文档并给出 file_id 和链接，先核对，不要直接重跑。

### 写入前检查 Markdown

`blocks/convert` 会悄悄改掉一些写法。`airpage_put` / `airpage_publish` / `airpage_insert_markdown` /
`airpage_replace_body` 写云端前都会先跑检查，命中就停；也可以单独跑：

```bash
python3 scripts/markdown_lint.py /abs/path/content.md
```

2026-12-23 用 convert（CLI v0.3.6）逐条实测：

| 写法 | 变成什么 | 改法 |
|---|---|---|
| `约 $1；约 $2` | 中间的文字变成公式样式 | 全角 `＄`，或反引号；`\$` 转义**无效** |
| `约 1~2 到 3~4 天` | `2 到 3` 变成删除线 | 全角 `～`，或 `\~` |
| `**“引号”**的`、`**可行。**后续` | 不加粗，留下星号 | 标点移到 `**` 外，或外侧加空格 |
| `List<String>`、`<repo>` | 尖括号部分被当 HTML 删掉 | 反引号，或 `\<` |
| `__init__` | 加粗的 `init` | 反引号 |
| 开头的 front matter | 分割线加标题 | 删掉 |
| `[^1]: 注释` | 指向错误地址的链接 | 改成括号说明 |

检查器只报会变样的写法，正常公式 `$E=mc^2$`、`~~删除线~~` 不报。它不检查编号标题，那个由脚本自动写回。

更正：成对 `$` 之间的文字**没有丢**，在 `latex` 节点的 `latexStr` 里；emoji 也没有丢，是独立的 `emoji` 节点。
本文件 2026-10-20 曾记成「文字一起消失」，真正丢掉它们的是当时的导出脚本，2026-12-23 已修。

### 原生标题必须自动补齐

文件名、原生 `title` 和正文 H1 是三个独立位置。`blocks/convert` 把 `# H1` 转为正文 heading，
不会补标题栏。只创建正文时可能看到 `Enter title`；不要因此重复灌正文，也不要依赖网页首次打开补齐。

2026-10-20 在 CLI v0.3.4 实测，并在升级 v0.3.6 后复验：以下精装命令可直接写原生标题，调用 **v2** blocks/update：

```bash
$WPS airpage block update <file_id> --block-id title --content "00.报告标题" --token-type delegated
$WPS airpage block get <file_id> --block-id title --token-type delegated -o json
```

回读拼接 `data.block.title.elements[*].text.attributes.content`，必须与预期标题**逐字一致**。
只看 `code:0`、文件元数据 `airpage get.title` 或正文 H1 都不算标题栏验收。
v2 的原生标题在 `doc.title`，独立于正文 `children`。

`airpage_put.py`、`airpage_publish.py`、`airpage_copy.py --apply` 均在正文验收后调用公共
`set_native_title()`。标题取服务端实际目标文件名，去掉末尾 `.otl`，保留 `00.` 等编号和重名后缀，
不让正文 H1 覆盖显式命名。空白或多行标题在建档前拒绝。

写入失败、回读为空/错误/不一致必须非0退出，不能打印成功。纯 Markdown 入口保留已建文档并报告
file_id/链接供修复，避免重复建副本；富媒体与复制入口沿用各自删除本次不完整产物的失败处理。

### 仅用于诊断的底层流程

底层通常包含：创建空 AirPage → Markdown 转内部块 → 分批上传块/正文 → 回读。纯 Markdown 转换结果
若带 `attachments`，说明含图片占位；`airpage_put.py` 应删除本次空壳并让调用方改走富媒体脚本。
转换后的请求体可能较大，分片阈值和块层级应由脚本维护，不能把 Markdown 原文塞进普通文本块来替代转换。

## 2. 发布图片和附件

```bash
python3 scripts/airpage_publish.py <folder_id> "文档标题" /abs/path/content.md \
  --drive <drive_id>
```

发布前确保 Markdown 中的本地资源使用可解析路径。脚本会创建文档、解析资源、上传附件并替换占位块；协议、图片块、附件块、哈希和失败恢复见 [airpage-rich-media.md](airpage-rich-media.md)。

## 3. 跨盘复制智能文档

官方同盘批量复制可以保留更多内部结构；跨盘或共享来源复制使用：

```bash
# 只读预览
python3 scripts/airpage_copy.py <src_drive_id> <src_file_id> \
  <dst_drive_id> <dst_folder_id>

# 确认后执行
python3 scripts/airpage_copy.py <src_drive_id> <src_file_id> \
  <dst_drive_id> <dst_folder_id> --apply
```

复制脚本应：

1. 解析来源真实 `drive_id + file_id`，读取但不修改原件。
2. 预览来源标题、块数量、媒体数量和目标路径。
3. 在目标盘创建新文档并重建正文结构。
4. 重新上传目标盘需要的图片/附件，不能沿用来源盘的私有资源 ID。
5. 回读目标块结构，比较文本、关键块类型、媒体数量和资源可用性。

目标边界：正文、常见格式、表格、图片和附件应尽量保真；评论锚点（rangeMark）、历史版本、原分享权限、
协作者和部分隐藏元数据通常不会复制。rangeMark 不含正文，目标创建接口会拒绝它，复制脚本会移除并在
结果中说明。若同盘 batch-copy 对共享来源返回 `code:0` 却迟迟没有目标产物，不要不断重试；改走重建复制。

复制脚本按序列化体积分批（约 9KB）；不可拆分的大 table 单块发送。若来源附件清单含非图片附件、
孤立附件或与 picture sourceKey 不闭合，脚本停止而不是猜测。

图片服务可能规范化图片字节或尺寸元数据，因此不能只比较上传前后的原始文件哈希。优先比较块类型、可访问性、像素维度/像素哈希和视觉内容。

## 4. 修改现有文档

修改现有文档必须先 preview，再 `--apply`：

```bash
python3 scripts/airpage_fix_markdown_bold.py <file_id>
python3 scripts/airpage_fix_markdown_bold.py <file_id> --apply

python3 scripts/airpage_insert_images.py <drive_id> <file_id> /abs/path/figure.png
python3 scripts/airpage_insert_images.py <drive_id> <file_id> /abs/path/figure.png \
  --after-heading "目标章节" --apply

python3 scripts/airpage_add_references.py <drive_id> <file_id> /abs/path/refs.json
python3 scripts/airpage_add_references.py <drive_id> <file_id> /abs/path/refs.json --apply

# 补一节/一章 Markdown（可含本地图片），文档链接不变
python3 scripts/airpage_insert_markdown.py <drive_id> <file_id> /abs/path/section.md \
  --section-end "三、知识库"
python3 scripts/airpage_insert_markdown.py <drive_id> <file_id> /abs/path/section.md \
  --section-end "三、知识库" --apply --backup-dir /tmp/wps-insert

# 换掉整章或整篇，文档链接不变
python3 scripts/airpage_replace_body.py <drive_id> <file_id> /abs/path/chapter.md --section "三、知识库"
python3 scripts/airpage_replace_body.py <drive_id> <file_id> /abs/path/report.md --whole

# 目录错乱：自动编号标题改成普通标题，编号写回文字
python3 scripts/airpage_fix_numbered_headings.py <drive_id> <file_id> --from-markdown /abs/path/report.md
```

脚本使用说明和定位边界见对应专题参考。修改后必须回读实际命中块，确保没有误改代码块、链接或相似文本。

## 5. 结构化验收

Markdown 回读只适合文本。以下内容必须检查块结构或导出物：

- 表格行列、合并关系和单元格文本。
- 图片块、附件块及其资源状态。
- `WPSDocument` 或嵌入对象。
- 原生 `title`、正文标题层级、列表、引用和复杂布局。
- 复制前后的块类型分布与关键顺序。

可用：

```bash
$WPS airpage get <file_id>
$WPS airpage block get <file_id> --block-id <block_id>
$WPS drive file-content get <drive_id> <file_id> --format markdown
```

AirPage v2 常见字段使用 `snake_case`，正文子块可能在 `doc_children` 中。不要假设所有块都在单一 `children` 字段。

`airpage block get` 只接受 `file_id`（加 `--drive` 会报 `unknown flag`）；`file_id` 与 `drive_id`
的配对校验用 `drive file-path get` 做。

### v1 与 v2 回读字段对照

仓库脚本统一用 v1 低层接口回读；自己用 CLI 抽查时多半是 v2。两者形状不同，按错一种去数会得到 0：

| 要查什么 | v1：`POST /v7/airpage/{id}/blocks`（base64，脚本用） | v2：`airpage block get <file_id>` |
|---|---|---|
| 块类型 | `{"type": "picture", "attrs": {...}, "content": [...]}` | 以类型为键：`{"picture": {"attributes": {...}}}` |
| 图片附件 ID | `attrs.sourceKey` | `picture.attributes.id` |
| 文字 | `{"type": "text", "content": "..."}` | `elements[].text.attributes.content` |
| 标题层级 | `attrs.level` | `heading.attributes.level` |
| 自动编号标题 | `attrs.listAttrs`（`type: 2`） | `heading.attributes.ordered`（如 `{"format": "dot_suffix", "style": "arabic_num"}`） |
| 原生标题栏 | 顶层第 0 个块（受保护） | `doc.title`，独立于正文 `children` |
| 块 id | `id` | `block_id` |

v1 的 emoji 是原字符（`attrs.emoji: "💣"`），v2 是英文名（`"bomb"`）；链接地址两边都叫 `href`；
公式源码在 v1 的 `attrs.latexStr`；引用文档 v1 是 `WPSDocument`，v2 是 `wps_document`。

顶层序号也差一位：v1 的第 0 块是标题栏，v2 的 `children` 不含标题栏。用 v2 的 `airpage block delete --start-index`
时要用 v1 序号减 1，直接照抄会删掉后面那一块。仓库脚本统一用 v1 序号，见 `_airpage_common.delete_range()`。

低层 v1 `blocks` 是 POST 且返回 base64；`blocks/batch_get` 请求字段为复数 `blockIds`，结果在
`data.results`。解码管道失败只证明读法有问题，不能据此重插正文。

## 6. 导出 DOCX

优先使用 v0.3.4 精装命令：

```bash
$WPS airpage export create <file_id> --format docx -o json
$WPS airpage export get <file_id> --format docx \
  --version <version> --task-id <task_id> -o json
```

`version` 从 `$WPS airpage get <file_id> -o json` 的文档元数据取得；不要凭空猜版本。

智能文档导出是异步协议：

1. 提交导出任务，格式指定 DOCX。
2. 保存返回的 task id。
3. 轮询任务状态，直到成功、失败或超时。
4. 获取一次性签名下载 URL。
5. 下载到临时路径并验证，再移动到用户目标路径。

第一次查询为 Building、URL 为空通常是正常状态；只有达到轮询上限仍未完成才判失败。精装命令不可用时，
低层 `export_to_docx` 请求的 `attrs`、`version`、`ai_check` 三个字段都必填。

完成后的签名 URL 不需要 WPS Bearer token。不要用会把 `&` 转义成字面量的输出路径提取 URL；从原始
JSON 安全解析。若下载得到约几百字节的 XML `AccessDenied`，先检查 URL 是否被改写。下载后检查：

```bash
file /abs/path/output.docx
unzip -t /abs/path/output.docx
```

对关键文档再检查 OOXML：`word/document.xml` 存在、正文非空、图片关系和 `word/media/` 数量合理。必要时渲染 DOCX 做视觉验收。不要只根据扩展名判断成功，防止把 JSON/HTML 错误响应保存成 `.docx`。

## 7. 导出为 Markdown（交付用）

用户要「导出 .md」「转成 markdown 存到某目录」时，**不要用
`drive file-content get --format markdown` 生成产物**。它会整表丢失：实测一篇 `.otl`，
源文档 7 表（44 单元格）导出后剩 0 表、25 标题剩 13，而 `is_partly_exported` 仍是
`false`。该字段只说明服务端没报错，不证明内容完整。

改用脚本，从 v1 块树重建：

```bash
python3 scripts/airpage_export_md.py <file_id> -o /abs/path/out.md
python3 scripts/airpage_export_md.py <file_id> -o out.md --front-matter  # 写入 file_id 与导出日期
python3 scripts/airpage_export_md.py <file_id> --stdout                  # 只看不写
```

脚本每次都会打印验收信息，**必须读**：

```
块统计: 表格 6 / 标题 47 / 图片 10 / 引用文档 29
完整性: 逐字符一致（源 18773 字符，链接 57 个）
校验自证: 通过（抽掉任一段都能检出）
⚠️ 只留占位、内容未导出: picture(图片只留占位) ×10
```

- **完整性**：独立遍历源块树，把全部文字、emoji、公式、引用文档名和图注与产物逐字符比对，链接地址另外逐个核对。
  不一致即非 0 退出、不写文件。
- **校验自证**：抽掉最短和最长的一段，检查器都必须报错，否则结果不可信，同样拒绝写出。
- **只留占位**：图片写成 `<!-- 图片未导出: ID -->`（图注保留）；没见过的节点写成 `<!-- 未导出: 类型 -->`。
  需要图片时走 DOCX 导出（第 6 节）。

`--allow-loss` 把上述硬失败降级成告警。只在明确接受有损导出时使用，并在交付说明里写清缺了什么。

覆盖范围：标题（含自动编号）、段落、嵌套/有序/任务列表、引用、高亮块、表格、代码块（含语言）、分割线、图片列，
以及行内加粗、斜体、删除线、代码、链接、emoji、公式、引用文档。单元格内的多段用 `<br>` 连接。
字号、颜色、下划线、对齐等 Markdown 没有的样式不保留。

🔴 **2026-12-23 之前导出的 .md 可能缺内容**：旧版会漏掉引用文档、链接地址、emoji、公式、列表层级和标题自动编号，
却仍报「全部命中」（旧检查跳过 10 字以下的片段，长片段只比前 24 字）。含这些内容的旧产物应重新导出。
新版在 70 篇真实文档（21 种节点）上逐字符一致，并抽 32 篇把产物再 convert 回去核对过。

导出后若要入库到有行文约定的仓库，记得跑该仓库自己的格式化脚本（例如
`VLA/tools/fixmd.py`、`tighten.py`），不要假设导出结果已符合目标仓库风格。

## 8. API 能力边界

- `airpage create/get/block get` 已适合基础读取和空文档创建；Markdown 抽取属于 `drive file-content get`。
- 单次 `airpage block create` 不适合作为完整 Markdown 导入器。
- 复杂块、富媒体、复制和导出应走仓库脚本或已验证协议。
- 已验证低层能力包括 docx/pdf/json 导出、blocks、batch_get、convert、create 和按父块区间 delete。
- `import_json_data`、通用 blocks/update、blocks/batch_delete 等不得默认假设可用。
- 未验证的新端点先对照本地 `api.yaml`，用只读或临时文档最小验证，再纳入脚本和测试。
