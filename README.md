# 模型巡检 Agent

本地原型使用 Python 3.9+，依赖标准库。先预览配置和历史告警，再显式确认配置。巡检结果以 JSON 输出。

```sh
python3 monitor.py preview examples/volume-config.json examples/volume-data.json
python3 monitor.py preview examples/risk-config.json examples/risk-data.json
python3 -m unittest discover -s tests
```

把示例配置复制为本地配置后，用相同参数将 `preview` 换成 `confirm` 保存确认状态，再用 `run` 执行。修改规则后重新预览和确认。当前入口读取按周期排列的 JSON，风险模型的 AUC 键以粒度和目标命名，比例值使用十进制字符串以保留阈值精度。

风险模型的指标阈值、标签和回放数据均为演示值。公开历史摘录来自 Dune 查询，来源附在界面中。内网平台接入待补充。

## 框架结构

工作台和命令行共用一套规则。数据接入负责读取并整理指标，规则负责判断是否越线，工作台负责呈现配置、回放和告警依据。

| 模块 | 代码入口 | 职责 |
| --- | --- | --- |
| 工作台 | [`web/`](web/) · [`workspace.py`](workspace.py) | 原生 HTML、CSS 和 JavaScript 界面。Python 后端提供数据预览、业务问答、配置草案和确认接口 |
| 外部连接 | [`integrations.py`](integrations.py) | 从 Dune 官方 API 读取已执行的查询结果，将周指标整理为统一字段。调用配置解析所用的模型服务，并通过 Webhook 发送告警 |
| 规则与执行 | [`monitor.py`](monitor.py) | `check` 检查当期指标，`replay` 逐期回放历史。命令行提供 `preview`、`configure`、`confirm`、`run` 和 `tick` |
| 会话记忆 | [`memory.py`](memory.py) | 用本地 SQLite 保存短期话题和未确认草案，以及用户明确保存的长期笔记 |
| 业务口径与样例 | [风险模型背景](risk-model-background.md) · [`examples/`](examples/) | 背景文档说明指标口径与排查路径。样例用于回放正常、越线和数据晚到等情况 |

配置和执行分两条路径：

```text
配置  自然语言指令 → 配置草案 → 历史回放 → 用户确认保存
执行  外部调度调用 tick → 检查巡检时间 → 读取当期数据 → 规则判定 → Webhook 通知
```

当前 Dune 数据可从官方 API 读取。风险模型通过本地样例验证规则，接入公司平台时会在取数环节把看板指标整理成规则已支持的输入。工作台的 Dune 配置可调用 LLM 生成草案，风险业务问答使用背景文档、本地规则和会话话题。

## 借鉴 WebMonitor-Agent 的部分

本项目借鉴了 WebMonitor-Agent 的**对话配置、样例预览、显式确认和告警留证**流程。代码和前端均在本项目中独立实现。 [WebMonitor-Agent 官方说明](https://github.com/webmonitor/WebMonitor-Agent#how-it-works)

| WebMonitor-Agent 的设计 | 本项目的落地 |
| --- | --- |
| 用户通过对话描述监控对象和条件 | 自然语言指令生成配置草案，例如巡检时间、监控范围、阈值和接收人。缺少接收人时可以继续补充 |
| 创建监控前展示实际采集样例和触发条件 | 用结构化指标做预览和历史回放，展示哪些日期命中规则及对应的比较依据 |
| 用户确认后启动定时监控 | 确认后保存配置，定时执行由外部调度器调用 `tick`。历史回放可在确认前运行 |
| 告警关联产生它的采集证据 | 告警携带业务日期、触发规则和来源链接，比较类规则附当前值、基准值和变化幅度 |

## Dune 实际取数

在 Dune 中选择有权读取的已运行查询，结果需包含 `week_start` 或 `week`（ISO 日期）、`volume_usd` 或 `usd`，一周一条。查询需要自行保持更新，程序读取 Dune 最新已保存的结果。把真实查询 ID 写入配置的 `dune_query_id`，并把 `source` 指向实际看板或查询。在运行环境中设置 `DUNE_API_KEY`。调用时省略数据文件，先执行 `python3 monitor.py preview local.json`，用一个完整周和看板对账。

## 自然语言配置

设置 `MONITOR_LLM_API_KEY`、`MONITOR_LLM_MODEL`，兼容服务可设置 `MONITOR_LLM_BASE_URL`（以 `/v1` 结尾）。配置命令发送配置及对应背景文件给所选模型服务。处理内部背景时应使用公司允许的服务。

```sh
python3 monitor.py configure examples/volume-config.json examples/volume-data.json \
  --instruction '每天17:00巡检，周成交量变化达到30%提醒运营'
```

命令生成同目录 `volume-config.draft.json` 并输出历史回放。核对结果后将草案复制到本地启用配置，再执行 `confirm`。当前支持改巡检时间、接收人标签和成交量阈值。

## 定时通知

将以下命令设为系统或公司调度器每分钟执行一次，使用绝对路径。运行环境需要提供 Dune 和 webhook 凭据。

```sh
python3 /path/to/monitor.py tick /path/to/local.json --send
```

时间取配置的 `time` 和 `timezone`，默认 Asia/Shanghai 09:00。每个配置每天最多成功处理一次，成功发送后记录状态，已发送的相同告警会被跳过。Webhook 由 `MONITOR_WEBHOOK_URL` 指定，接收 JSON 格式的 `recipient`、`source` 和 `alerts`。接收人标签由目标服务用于路由。省略 `--send` 可预演，状态和通知均不会写入或发送。请为每个配置使用一个串行调度任务。

## 本地 GUI

在项目目录运行 `python3 workspace.py`，浏览器打开 <http://127.0.0.1:8765>。服务只监听本机。

- **Dune 看板**默认展示有来源的公开历史数据，也可切换模拟回放。在「连接 Dune 查询」输入有权读取的查询 ID 和 Read API Key，或使用服务环境中的 `DUNE_API_KEY`。结果会显示来源和执行时间。实测状态码与验收方法见 [Dune 连接排查](dune-connection.md)。
- **风险模型**展示模拟分箱及告警。右侧「业务问答」根据业务背景回答 AUC、PSI、分箱和数据晚到等常见问题，无需模型 API 密钥。
- **监控配置**支持对话修改时间及阈值或 AUC 目标范围，缺少接收人时提示补齐。确认后保存到 `.monitor/`，可交给前面的定时巡检命令使用。模拟回放的定时任务需显式传入示例数据文件。

### 界面连接设置

工作台右上角「连接设置」提供两个密码框。Dune 填有权限的查询 ID 和 Read API Key，点击「读取查询结果」。LLM 填模型 ID 与 API Key，点击「应用到此页」。界面输入的密钥只保留在当前页面，刷新后需重填。Dune 自然语言配置沿用服务端的模型地址（默认 OpenAI）。其他兼容服务通过 `MONITOR_LLM_BASE_URL` 指定。

## 对话记忆

| 层级 | 保存内容 | 生命周期 |
| --- | --- | --- |
| 即时 | 当前输入、看板选择和页面上的配置预览 | 当前请求或页面 |
| 短期 | 当前讨论的指标，以及监控草案的时间、接收人和规则选项 | 每个标签页的会话与看板各自隔离。最后更新后 24 小时到期。同一标签页刷新后可继续追问 |
| 长期 | 通过「记住：名称=内容」明确保存的说明或偏好 | 按看板保存，重启后可读，使用「忘记：名称」删除 |

短期和长期数据存于本机的 `.monitor/memory.sqlite3`。连接设置里的密钥不进入这个数据库。长期记忆用于回查，业务规则仍以对应的背景文档和已确认的监控配置为准。「新对话」清除当前看板的短期话题及未确认草案。

业务问答仍由本地规则处理，支持记住上一轮的指标。上一轮同时提到多个指标时，助手会询问具体指哪个。命令行调用 `/api/ask` 时，在同一会话的请求中传入同一个 `session_id`。省略它可继续使用单轮接口。

```sh
curl -sS http://127.0.0.1:8766/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"risk-memory-test","profile":"risk","question":"AUC 从 0.66 降到 0.6595 要提醒吗？"}'
curl -sS http://127.0.0.1:8766/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"risk-memory-test","profile":"risk","question":"那如果到 0.59 呢？"}'
```

长期记忆可在聊天中试用「记住：首选看板=风险模型总览」「查看记忆」「忘记：首选看板」。
