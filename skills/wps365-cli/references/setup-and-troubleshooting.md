# 安装、认证与故障排查

仅在安装、升级、认证或命令行为异常时读取本文件。

## 1. 上游与本机约定

- 官方仓库：<https://github.com/wps365-open/cli>
- 官方手册：<https://365.kdocs.cn/wiki/l/0lcqi8RexYzQKD>
- 应用与权限前置步骤：<https://github.com/wps365-open/cli/blob/main/docs/prerequisites.md>
- 版本记录：<https://github.com/wps365-open/cli/releases>
- 默认二进制：`~/.local/bin/wps365-cli`
- 当前已验证版本：v0.3.6
- 本地 OpenAPI 规格：`~/Library/Application Support/wps365-cli/spec/api.yaml`
- 默认企业盘：`6lABZaR`

本地规格与当前二进制版本匹配，查端点和 required 字段时优先使用它。用 `wps365-cli spec status`
确认实际路径，用 `wps365-cli spec update` 同步规格。

检查 CLI 新版时对比 `wps365-cli version` 与官方 [releases/latest](https://github.com/wps365-open/cli/releases/latest)。
“检查更新”与安装升级分开：前者报告已安装/官方最新版本；后者按用户要求执行。不要把规格更新当作 CLI 升级。

macOS 安装或原地升级不会主动改现有授权：

```bash
curl -fsSL https://raw.githubusercontent.com/wps365-open/cli/main/install.sh | bash
```

固定升级到 v0.3.6（保留现有 PATH 配置）：

```bash
curl -fsSL https://raw.githubusercontent.com/wps365-open/cli/v0.3.6/install.sh | \
  bash -s -- --version v0.3.6 --install-dir "$HOME/.local/bin" --no-modify-path
```

2026-10-20 已完成 v0.3.6 安装包 SHA256 校验；升级后 `user me` 成功，现有登录保留。
纯 Markdown、含图发布、复制创建三条流程均通过云端原生标题逐字回读验收，临时验收文档已清理。

升级后先验证：

```bash
hash -r
~/.local/bin/wps365-cli version
~/.local/bin/wps365-cli user me
```

Bash 会缓存命令路径；如果升级后仍显示旧版本，先执行 `hash -r`，再检查 `type -a wps365-cli`。不要通过反复覆盖配置来解决路径缓存问题。

## 2. 认证

日常任务的最小检查：

```bash
WPS=~/.local/bin/wps365-cli
$WPS user me
```

只有 `user me` 失败时才继续：

```bash
$WPS auth status
$WPS config show
```

access token 过期不等于登录失效：refresh token 有效时，真实 API 调用会自动续期。因此不要只因
`auth status` 显示 expired 就重登。

🔴 **`has_refresh: true` 不代表 refresh token 还在。** 它只反映本地存了一份，服务端可能已经吊销。
2026-09-01 实测撞到过：`auth status` 显示 `status: expired` + `has_refresh: true`，
看上去正是"会自动续期"的情形，但任何真实调用都失败：

```text
refresh delegated token: token endpoint returned error 401 Unauthorized:
{"code":40100009,"msg":"invalid_grant",
 "debug":{"tip":"The refresh token has not been found: not_found"}}
```

**判据只有一条：`user me` 是否成功。** 失败后看报错里的 `msg`：

| 报错 | 含义 | 处理 |
|---|---|---|
| `invalid_grant` / `not_found` / `revoked` | refresh token 真没了 | 需要 `auth login --device` |
| `invalid_scope` / `has not been granted` | 登录还在，只是缺 scope | 带齐 scopes 重新 login |
| 其他 401 但 `user me` 能过 | 不是鉴权问题 | 别动授权，回去查 drive_id/参数 |

另一个信号：token 掉了之后 CLI 会打 `⚠ delegated token unavailable, using app identity`
并**静默降级成应用身份**，然后报 `403 PermissionDenied ... invalid_scope`——
这个 403 看着像缺权限，实际是没登录。别去补 scope，先看 `user me`。

只有 `user me` 失败、且报错属于上表第一类时，才按需处理：

```bash
$WPS auth status --jq '.delegated | {status, granted_scopes, has_refresh}'
$WPS auth login --device \
  --scopes "kso.user_base.read,kso.file.readwrite,kso.drive.readwrite,kso.airpage.readwrite"
```

🔴 **`auth login --device` 是阻塞命令，最长等 10 分钟，不要给它设进程超时。**
它打印验证 URL 后就停在 `Waiting for authorization...`，等用户在浏览器点完才返回。
给它设 15–30 秒超时，会在用户还没点授权时把进程杀掉——那不是登录失败，
是登录根本没发生，而且看起来和"登录不上"一模一样。正确做法：
把 URL 和 user code 原样发给用户，让登录进程挂着，等它自己结束。
注意 `--timeout` 全局标志只管业务 API 调用，调它不会缩短设备码等待，
也别拿它当超时开关。

🔴 **别把登录丢进后台再去 `cat` 日志。** 2026-09-01 实测踩过：
`... > login.log 2>&1 &` 之后轮询日志文件，第一次因为 `cd` 与重定向的相对路径
不在同一目录，`cat` 报 `No such file or directory`，看起来像登录没输出。
后台运行还会吃掉进度输出的时序，让人误判成卡住。前台直接跑，让它自己打。

**浏览器没弹 ≠ 登录失败。** 同一次实测里第二次运行 2.1 秒就返回
`✓ Login successful!`，全程没开浏览器：WPS 侧浏览器会话仍有效时，
设备码会被直接批准，CLI 没有走到"打开浏览器"那一步。二进制里
`auto-opens browser when available` 和 `Could not open browser automatically`
都说明开浏览器是尽力而为的附带动作，不是成功的判据。判据只有返回码和
`user me`。

成功时它自己会打：

```text
✓ Login successful! (delegated token saved)
  Token expires in 7199 seconds
  Granted scopes: kso.airpage.readwrite, kso.drive.readwrite, ...
```

**必须带 `--device`。** 不带就走授权码模式，需要交互式 TTY（`auth login --help` 明说
"授权码模式需要交互终端"），agent 环境下直接挂掉。

保留已有 scopes，只补任务缺少的项。**重登前先把现有 scopes 抄下来**（token 没了但
`granted_scopes` 还在 `auth status` 里读得到），照原样传回去，否则会悄悄丢权限：

```bash
$WPS auth status --jq '.delegated.granted_scopes'   # 先抄
```

**只要 `client_id` / `client_secret` 还配置着（`auth status` 里 `client_*_configured: true`），
就只跑 `auth login`，不要跑 `config init`**——本次实测正是这种情况，只掉了 delegated token，
`auth login --device` 直接恢复，device flow 甚至没弹浏览器。
`config init` 会重新绑定应用，可能扰乱已有授权。

任何输出都要隐藏 token、client secret、Authorization header 和完整凭据配置。CLI access token 仅用于 WPS OpenAPI；对象存储下载/上传可能使用独立的签名 URL，不要混用 Bearer token。

## 3. 命令发现的陷阱

资源名通常是单数：

```text
drive file
drive file-version
drive link
airpage block
```

`drive files`、`airpage blocks` 等错误命令可能只打印帮助文本，却仍以退出码 0 结束。因此探测命令不能只看 `$?`，还要检查输出是否包含真实数据或预期字段。

可靠的探测顺序：

1. 从已知的父命令逐层执行 `--help`。
2. 核对命令树中的单数资源名和参数名。
3. 执行只读小请求。
4. 验证输出中有业务字段，而不是 Usage/Commands 帮助页。
5. 批量探测时，检查 `Usage:` 下一行是否以完整命令路径开头，并用一个已知不存在的命令做阴性对照。

当 CLI 尚未封装某个已存在于规格中的端点时，可以查本地 `api.yaml` 确认路径、方法和字段；优先补进仓库脚本，避免在每个任务里临时拼接请求。

## 4. 超时与异步任务

- 默认超时为 30 秒，可用全局 `--timeout 2m`、环境变量 `WPS365_TIMEOUT` 或配置项调整；
  `0` / `none` / `unlimited` 表示不限时。
- 不要只凭文件体积预判超时。大型 `.otl` 的体积可能主要来自图片，而正文抽取很快；真实超时后再增加时限。
- 导出、批量复制、批量移动等任务可能异步完成；保存 task id，并按接口状态轮询。
- 轮询应设置总时限和间隔，不要高频请求。
- HTTP 200、CLI 退出码 0 或响应 `code: 0` 只表示本次请求被接受。最终状态、目标文件和内容仍需回读。

## 5. v0.3.3 / v0.3.4 已验证能力与限制

以下命令可用于更精细的读取：

```bash
$WPS drive doclib list --page-size 100
$WPS airpage get <file_id>
$WPS airpage block get <file_id> --block-id <block_id>
$WPS airpage create --drive-id <drive_id> --parent-id <folder_id> --name "标题.otl" \
  --template-id "" --on-name-conflict rename
```

注意：

- AirPage v2 数据结构主要使用 `snake_case`，正文层级可能在 `doc_children` 中，标题字段与正文块分离。
- v2 在根块创建子块时使用 `block_id` 与 `doc_children.children`；不能把 v1 convert 结果直接塞进
  `content`。v2 `title` 独立于 children，统计时不要重复计算。
- v0.3.4 与 v0.3.6 均已验证支持直接更新 `block_id=title`；三个创建脚本均会补原生标题并回读逐字验收。
  文件名、正文H1或 `airpage get` 的元数据标题不能替代原生标题块验收。
- `airpage block create` 只写**一段纯文本**。以下两条是实测结论，不是"可能"：
  - 内容带换行 → 报 `400445004 InvalidInlineElement: newline is only allowed in text within code_block`；
  - 传 Markdown（如 `# 标题 含**加粗**`）→ 返回 `code:0`，但**原样存成字面字符**，回读 bold runs 为空。
- 省略 `--index` 时**插到首位**，不是追加：连写三次得到的是倒序。要追加必须先
  `airpage block get` 读出当前 `doc` children 数量，再显式传给 `--index`，写后回读确认位置。
- 灌 Markdown 文档一律走 `scripts/airpage_put.py`（convert → create），它才会把标题/表格/粗体真正转成块。
- CLI 没有覆盖所有二进制上传细节；上传请用 `scripts/drive_upload.py`。
- AirPage 导出通常是“创建导出任务 → 轮询 → 获取下载 URL”，不是一次命令立即返回文件。

## 6. 常见故障定位

### `400008009`

通常是 `file_id` 与 `drive_id` 不配对。回到搜索结果、短链解析或 `file-path get`，找出真实盘符。不要先重登。

### 命令成功但没有产物

检查输出是否其实是帮助页；若为异步任务，检查任务状态；若为创建，列出目标目录并核对名称、类型与路径。

### 短链可打开但 CLI 找不到

短链可能指向团队盘或别人共享盘。先解析短链元信息，再保留返回的 `drive_id + file_id`；不要用默认企业盘硬套。

### 升级后行为仍旧

运行 `hash -r`、`type -a wps365-cli` 和绝对路径版本检查，排除 shell 命令缓存或多个二进制并存。

## 7. 维护本 skill 的脚本

AirPage 脚本的认证、请求、短链解析和块遍历共用 `scripts/_airpage_common.py`。新增脚本应优先复用公共 helper，不复制 token 读取、HTTP 错误处理或附件解析逻辑。

`upload_attachment()` 的统一签名是 `(file_id, path, upload_name)`。历史上曾出现参数顺序相反的同名实现，
会让文件名与内容静默对调且仍返回 `code:0`；不要重新引入副本。`airpage_put.py` 的 `cli()` 只是公共 `cli()`
外包一层 `sys.exit`；`drive_upload.py` 保留自己的单文件示例。请求体超过 60KB 时公共 `cli()` 自动改用 `--file`，
否则会报 `Argument list too long`。`airpage_publish.py` 里转出的 `split_markdown`、`count_types`、`source_keys` 等名字
有仓库外脚本在用，不要删。
原生标题协议只实现于公共 `document_title()` / `set_native_title()`；`airpage_put.py` 通过 `cli_call=cli`
复用它并保留自己的错误退出语义。标题更新返回成功但回读不匹配时，三个创建入口都必须失败。

变更脚本后至少运行：

```bash
python3 -m pytest skills/wps365-cli/tests
```

同时检查 `--help`、preview/apply 边界、错误码语义和敏感信息脱敏。
