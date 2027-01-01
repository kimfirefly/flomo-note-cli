# flomo-note-cli

一个零第三方依赖的 Python 命令行小工具：通过 flomo 的 incoming webhook（接收端 Webhook）写入笔记，并把成功写入的记录备份到本地 Markdown 日志，支持离线查看、检索与统计。

仅使用 Python 标准库（要求 Python 3.9+），无需安装任何第三方包。

## 功能概览

- 通过 HTTP `POST` 发送 JSON 请求体 `{"content": ..., "content_type": ...}`。
- 标签沿用 flomo webhook 的原生规则：直接在正文里写 `#标签`（如 `买牛奶 #生活`），由 flomo 服务端识别。
- 支持从命令行参数、标准输入（`-` 参数或管道重定向）读取笔记内容。
- 仅在发送成功后追加写入本地 Markdown 备份日志，失败不留下脏记录。
- 本地只读命令：`--list`、`--search`、`--stats`。
- `--dry` 干跑预览与 `--show-api` 端点查看均不会泄露 webhook 密钥 token。
- 网络与 HTTP 错误信息统一对 webhook 密钥做脱敏。

## 配置 `FLOMO_API`

Webhook 地址**只**从以下两处读取（按优先级从高到低）：

1. 显式命令行参数 `--api-url`。
2. 环境变量 `FLOMO_API`。

工具绝不读取 `.env`、`*.local` 或任何本地密钥文件，代码内也不内置任何默认 webhook 地址。

```bash
# POSIX shell（bash、zsh 等），仅当前会话生效
export FLOMO_API="https://flomoapp.com/i/your-secret-token"
```

```powershell
# PowerShell，仅当前会话生效
$env:FLOMO_API = "https://flomoapp.com/i/your-secret-token"
```

请妥善保管 webhook 地址——任何拿到该地址的人都能向你的 flomo 账号写入笔记。如果你曾在本地以明文配置过 webhook 密钥，建议到 flomo 后台重置/重新生成 webhook 地址（标准安全实践）。

## 命令行用法

写入笔记：

```bash
python flomo_cli.py "离线优先的笔记灵感 #想法"
echo "从管道输入的笔记 #stdin" | python flomo_cli.py -
python flomo_cli.py "指定 content_type 与超时" -t markdown --timeout 10
```

干跑预览（不发起任何网络请求，也不要求已配置 `FLOMO_API`）：

```bash
python flomo_cli.py --dry "草稿内容 #草稿"
```

指定本地日志位置：

```bash
# 指定日志文件路径
python flomo_cli.py "带备份的笔记" --log ./notes/my_flomo_log.md

# 指定目录（日志写入该目录下的 flomo_log.md）
python flomo_cli.py "带备份的笔记" --state-dir ./state

# 完全不写本地备份
python flomo_cli.py "不留备份" --no-log
```

日志路径解析优先级：`--log` > `--state-dir` > 环境变量 `FLOMO_LOG` > 当前工作目录下的 `./flomo_log.md`。`--state-dir` 仅用于放置日志文件，不会写入其它状态文件。

本地只读查询（**绝不发起网络请求，也不要求配置 `FLOMO_API`**）：

```bash
python flomo_cli.py --list          # 最近 10 条本地记录（倒序）
python flomo_cli.py --list 25       # 最近 25 条本地记录
python flomo_cli.py --search "灵感" # 在本地日志正文里做大小写不敏感的子串检索
python flomo_cli.py --stats         # 本地日志条数、时间范围、Top 5 标签
```

**重要边界：** 本地检索（`--list`、`--search`、`--stats`）只读取本工具成功写入所生成的本地日志文件，**不调用 flomo 服务端搜索 API**，也无法检索从其它设备或其它工具写入的笔记。

安全查看当前配置的 webhook 端点：

```bash
python flomo_cli.py --show-api
# 输出形如 endpoint=https://flomoapp.com/i/***/...（隐藏 token）
```

### 本地日志格式

每次发送成功后追加如下格式的文本块（UTF-8 编码、LF 换行）：

```text
## 2027-01-01 12:00:00
slug: `exampleSlug`  creator_id: 12345

笔记正文 #标签

---
```

### 退出码

| 退出码 | 含义 |
| ------ | ---- |
| `0` | 成功，或只读查询 / 干跑 / 帮助正常完成 |
| `1` | 内容为空或全为空白字符而拒绝发送（未发出请求）；`--timeout` 小于等于 0 时也返回 1 |
| `2` | HTTP 4xx/5xx 响应，或 flomo 返回的 JSON 中 `code` 非 0 |
| `3` | 网络错误、连接被拒绝、超时，或响应不是合法 JSON |
| `4` | 未配置 webhook 地址（`FLOMO_API` 与 `--api-url` 均为空，未发出任何请求） |

## 错误脱敏与本地数据边界

- 输出到 `stderr` 的错误信息会经过脱敏函数处理：移除完整 webhook URL 及其密钥路径段，并对任何 HTTP(S) URL 的路径和查询参数做掩码。例如 `https://flomoapp.com/i/<secret>` 只显示为 `https://flomoapp.com/i/***/...`。
- HTTP 错误响应正文（最多截取前 500 个字符）同样会做脱敏，防止服务端或代理回显请求 URL 时泄露 token。
- 正常写入时 stdout 只输出返回的 slug、creator_id 和笔记链接，不回显笔记正文（`--dry` 会按设计打印你的草稿内容供确认）。
- 除向你配置的 webhook 地址发起 `POST` 外，不会向任何外部地址发送数据，无埋点、无遥测。

## 离线运行测试

在仓库根目录执行：

```bash
python -B -m unittest discover -s tests -v
```

测试使用绑定在 `127.0.0.1` 随机端口上的本地 `http.server.ThreadingHTTPServer` 作为 mock 服务，并断言请求 Host 只能是 `127.0.0.1`。所有临时文件都写入 `tempfile` 临时目录，测试过程中对环境变量的修改会被恢复，不会污染外部环境，也不会留下字节码缓存文件。

## 持续集成（CI）

仓库在 `ci/test.yml` 提供了一份 GitHub Actions 模板（已设置 `permissions: contents: read`，使用 Python 多版本矩阵运行 unittest）。如需在你的 GitHub 仓库中启用，请将它复制到 `.github/workflows/` 目录下（例如 `.github/workflows/test.yml`）。放在 `ci/` 下是为了避免未经你确认就自动触发工作流。

## 测试口径与已知边界

- 测试**仅**针对绑定在 `127.0.0.1` 上的本地 mock HTTP 服务进行，**未向真实 flomo 服务发送任何请求**，也不代表真实服务端行为已被这些测试覆盖。
- 真实环境中的服务端限流、线上字段校验细节、服务故障与账号侧 webhook 设置等因素不在离线测试覆盖范围内。
- `--stats` 的标签统计基于本地文本按空白切分的简单规则，flomo 服务端自身的标签解析规则可能不同（例如无空格的多级标签写法）。
- 本地日志是追加式文本备份，不是事务数据库：多个进程同时写同一个日志文件不做加锁串行化，时间戳精度为秒。
- flomo 名称与商标归其权利人所有。本项目为独立的非官方命令行工具，与 flomo 官方无隶属或背书关系。

## 许可证

MIT —— 详见 [LICENSE](LICENSE)。
