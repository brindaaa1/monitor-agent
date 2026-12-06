# Dune 真实数据连接排查

排查日期：2026-12-06。测试使用本机网络对 Dune 官方域名发出只读请求。

## 实测结果

| 路径 | 实际响应 | 结论 |
| --- | --- | --- |
| 原始数据目录 `dune.com/data/prediction-markets` | HTTP 403，`CF-Mitigated: challenge`，页面标题为 `Just a moment...` | 网页请求触发 Cloudflare 浏览器验证。该目录 URL 没有可传给结果 API 的查询 ID |
| Dune 公开查询网页 | HTTP 403，同样返回验证页 | 当前运行环境的脚本无法直接取得页面内容 |
| 官方结果接口 `api.dune.com/api/v1/query/{id}/results` | 无密钥请求返回 HTTP 401，响应为 `{"error":"invalid API Key"}` | 目标主机可达，请求到达 API 的认证层 |
| 官方认证文档 | HTTP 200 | 官方接口要求 API Key。读已执行结果只需要 Read 权限 |

原看板的图表标注了 `prediction_markets.trades`、`prediction_markets.markets`，Dune 将这组数据列入 Enterprise 产品。要匹配原图，需拿到能读取的已执行查询，或者由有权访问数据的人提供正式导出，并核对图表的日期、场所筛选和统计口径。当前无法从目录页确认它的查询 ID。Dune 的公开社区查询可以验证读取和解析，口径应以该查询页面为准。

[Dune 原看板](https://dune.com/data/prediction-markets) · [API 认证](https://docs.dune.com/api-reference/overview/authentication) · [结果接口](https://docs.dune.com/api-reference/executions/endpoint/get-query-result)

## 工作台怎么验收

1. 工作台的「Dune 公开历史数据」展示公开查询 3954799 的四个已结束周。数据于 2026-12-06 从公开结果中核对并摘录。它可以验证图表和解读，来源与原目录图表不同。
2. 在「连接 Dune 查询」填入有权读取的已运行查询 ID 和 Read API Key，然后点击「读取查询结果」。也可在服务环境中设置 `DUNE_API_KEY`。工作台的密码框输入只在当前页面的会话中使用，不写入项目配置。
3. 结果需每周一行，列名支持 `week_start`／`week` 和 `volume_usd`／`usd`。Dune 执行时间用于判断哪些周已结束，避免把旧运行中的半周误当作完整周。
4. 页面显示「Dune API 结果」、结果行数、执行时间和查询链接后，挑两个完整周按源查询对账。官方接口读取最近一次执行，不会触发重跑。
5. 收到 401 时核查密钥。收到 403 时核查同一账户或团队的读取权限。收到 404 时核查 ID、可见性和是否有已保存结果。

**当前验收状态**：网络和 API 认证层已实测，公开历史数据已接入。本机仍缺用于真实联调的有效 Read API Key。原图的已授权查询 ID 仍待确认。

[公开查询 3954799](https://dune.com/queries/3954799)
