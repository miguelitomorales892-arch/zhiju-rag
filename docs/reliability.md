# 并发、故障降级与排障

[项目首页](../README.md) · [系统架构](architecture.md) · [检索与问答](rag.md) · [部署与恢复](deployment.md)

**如果问答暂时不可用，先试「资料检索 → 筛选条件 → 关键词检索」，把「重排优化」设为「关闭」。** 对已经发布且索引兼容的资料，这条路径直接查关键词索引，不调用向量、重排或回答模型。仍需 PostgreSQL 和 Qdrant 可用。点「查看原文」可核对来源。

## 先判断请求停在哪一步

| 看到的现象 | 如何判断 | 下一步 |
| --- | --- | --- |
| 点发送立刻提示繁忙 | 接口返回 HTTP 429，尚未启动问答事件流 | 看响应中的 `detail`。同账号已有工作就等待它收尾，服务满载就稍后再发。没有固定等待秒数 |
| 已开始回答，随后提示模型限流 | 问答流收到 `error`，其中 `code=rate_limited` | 上游回答服务返回 429，按[熔断规则](#回答模型熔断)处理。提高本机并发可能加重限流 |
| 等待后提示今日预算不足 | 独立检索可能返回 HTTP 429，普通问答流会报告 `model_budget_exceeded` | 查看[预算规则](#模型预算)，区分本次请求过大、当日额度耗尽和供应商欠费 |
| 看到了部分正文，连接随后断开 | 客户端没有收到 `done`，或收到带 `partial=true` 的错误 | 按未完成处理。检查代理和超时，先核对已保存的对话，再决定是否手动重发 |
| 只有部分引用能打开 | `done.status` 为 `citation_invalid`，或打开原文时权限、文档状态已变化 | 只核对通过校验且仍可读取的来源。更新或删除后重新检索，不按同名文件替代 |

[![从提交问题到首字和最终回答，错误或断流时不能把部分输出当作完成](assets/stream.svg)](assets/stream.svg)

浏览器通过 `POST /api/chat/stream` 读取 SSE。HTTP 200 表示流已建立。中间的 `delta` 是生成中的文本，最终以 `done` 的正文、状态和有效引用为准。`error` 和意外断流均表示失败。网页不会自动重发问题。详见[流式路由](../backend/src/zhiju/api/routes/chat.py)、[错误映射](../backend/src/zhiju/chat/runtime.py)和[浏览器解析](../frontend/src/api/chat.ts)。

## 并发与限流

下表列出默认配置的保护阈值。实际吞吐量还取决于模型配额、文档规模、存储和硬件。

| 入口 | 限制 | 范围和行为 |
| --- | --- | --- |
| [问答、深入检索、比较和摘要](../backend/src/zhiju/chat/runtime.py) | 合计 5 路，每账号 1 路 | 每个 API 进程独立计数。`CHAT_MAX_CONCURRENT` 可设为 1～32，满额立即返回 429 |
| [独立检索与管理员诊断](../backend/src/zhiju/api/routes/indexing.py) | 两个接口共用 5 路，每账号 1 路 | 每个 API 进程独立计数。与问答分开，问答内部检索占用问答名额 |
| [网页抓取](../backend/src/zhiju/file_rag/url_fetch.py)和[模型连接测试](../backend/src/zhiju/api/routes/operations.py) | 各 2 路 | 每个 API 进程分别限制。连接测试会发送固定短句，可能计费 |
| [登录、注册和改密](../backend/src/zhiju/auth/service.py) | 60 秒内登录每用户名 5 次、每来源 20 次，注册每来源 5 次，改密每账号 5 次 | PostgreSQL 共享计数，成功登录也计入。触发后返回 429 和 `Retry-After: 60` |

点击停止或关闭页面后，API 会取消后续生成。已经发出去的同步检索可能还在执行，工作真正退出后才归还名额。每个问答任务的事件队列最多容纳 16 项，客户端读得慢时生产端会等待。取消无法保证供应商不再计费。

**扩容时要重新估算总并发。** 两个 API 进程各设 5 路时，合计可能发起 10 路问答。每账号 1 路的检查也只在各自进程生效。独立检索、问答和后台入库还会竞争相同的数据库、向量库和模型配额。

## 回答模型熔断

[![上游 429、连续服务异常及 402 各有冷却时间。冷却结束后只放行一次真实模型调用试探恢复](assets/circuit.svg)](assets/circuit.svg)

[熔断器](../backend/src/zhiju/model_gateway/chat.py)按[回答服务地址与模型名](../backend/src/zhiju/api/dependencies.py)分组。同一 API 进程内所有账号共享该组状态。下表的 HTTP 状态来自上游回答服务。

| 触发条件 | 触发时的流内错误码 | 暂停时间 | 建议处理 |
| --- | --- | --- | --- |
| 上游 HTTP 402 | `payment_required` | 60 秒 | 先检查余额、账户和计费状态。等待本身不能解决欠费 |
| 上游 HTTP 429 | `rate_limited` | 15 秒 | 降低调用频率，排查是否有并行批处理共用模型配额 |
| 连续 3 次服务异常、连接失败或模型超时 | `model_unavailable` 或 `model_timeout` | 30 秒 | 检查服务状态、网络、代理和模型响应耗时 |

冷却期间，[问答服务](../backend/src/zhiju/chat/service.py)在检索前返回 `circuit_open`，避免为该次问答继续调用嵌入和重排。冷却结束后，第一项真正要调用模型的请求负责试探恢复。试探期间其他生成请求收到 `circuit_open`，成功后放行，若仍发生表中故障则再次冷却。系统不会定时发送探测请求或自动重试生成。

用户停止、下游阻塞、深入检索总时限、空响应和长度截断不会触发这组熔断。已在途的调用仍可能产生费用。独立检索、基于选定文档代次的比较与摘要、管理员连接测试仍有各自入口。

**为什么服务返回 HTTP 200 也有可能没答完？** [双库的 232 轮实测](validation.md#单库与双库负载对照)中有 4 轮没有完整交付，其中一轮在第 8.40 秒开始出现文字，随后因生成达到长度上限而中断。排查时请把 HTTP 状态、首字时间、模型结束原因和最终会话记录放在一起看。

## 哪些故障可以降级

| 情况 | 系统行为 | 使用者能做什么 |
| --- | --- | --- |
| [重排](../backend/src/zhiju/model_gateway/rerank.py)超时、配置不完整或排序结果无效 | 保留原检索顺序，`rerank_status` 以 `fallback_` 开头，返回前重新检查文档可见性 | 可继续阅读原文。常见的 `fallback_timeout` 可通过关闭重排或减少候选量排查 |
| [向量化或向量库](../backend/src/zhiju/knowledge_base/retrieval.py)失败 | 语义和混合检索不会静默切换算法。独立检索可返回 503，问答中嵌入失败可见 `retrieval_timeout` 或 `retrieval_unavailable` | 嵌入服务异常时可手动切换到关键词并关闭重排。Qdrant 异常时先恢复存储 |
| 所选库中含不兼容的索引 | 向量空间签名不一致时拒绝查询。关键词与混合检索还检查词法索引版本 | 缩小至兼容范围，或由管理员恢复匹配配置、重建相关文档索引。重新向量化可能计费 |
| 检索正常但缺少可用依据 | 结果可能为 `insufficient_evidence`、`needs_clarification` 或 `conflicting_evidence` | 核对选库、文档发布状态、版本和筛选条件，补充项目名或错误码 |
| [深入检索](../backend/src/zhiju/chat/deep.py)耗尽检索预算或工具调用失败 | 最多 3 轮、6 次检索，查询文本累计最多 4,096 个 UTF-8 字节。提前停止时可返回 `search_incomplete` 和已获授权的部分证据 | 查看未查明项，拆成更小的问题。到总时限时报 `deep_timeout` |
| 会话失效或来源被撤销 | `session_expired`、`source_unavailable` 可要求客户端清除证据 | 重新登录或重选可用范围。不能继续使用被撤销的证据生成新答案 |

## 模型预算

[模型用量账本](../backend/src/zhiju/chat/budget.py)在每次外部模型调用前预留 token。相同账号的普通问答、深入检索、独立检索、索引向量化和管理员连接测试共享 PostgreSQL 日账本，按 UTC 自然日累计。索引计入任务的请求账号。预算不足与供应商返回 HTTP 402 是两个独立问题。

| 配置 | 默认预留上限 |
| --- | ---: |
| `MODEL_REQUEST_TOKEN_BUDGET` 每次请求 | 2,000,000 |
| `MODEL_DAILY_TOKEN_BUDGET` 每账号每天 | 10,000,000 |
| `DEEP_REQUEST_TOKEN_BUDGET` 深入检索每题 | 131,072 |
| `DEEP_DAILY_TOKEN_BUDGET` 深入检索每账号每天 | 1,000,000 |

深入模式在通用与深入上限之间取较小值。例如某账号当天已预留 950,000 token，按默认配置，下一次深入检索最多还能预留 50,000 token，即使此前全是普通问答。取消、超时和用量未知时不返还已预留额度。手动重试会再次预留。实际费用以供应商账单为准。

**预算不足时不要循环重试。** 单次超限可以拆题、缩小范围或关闭重排。日额度耗尽要等到次日 UTC 00:00 或联系管理员。把通用单次或每日上限设为 0 可阻止新计费调用，也会阻止新文档向量化。重排因预算不足而跳过时，普通问答会停止，深入检索可保留已授权的部分结果。

## 超时与配置生效

| 环节 | 初始配置或实现上限 |
| --- | --- |
| 生成与传输 | `LLM_TIMEOUT_SECONDS=60`，普通问答从生成阶段开始计时。深入检索有独立的 60 秒总时限，包含检索、规划和生成 |
| 查询和索引向量化 | [配置样例](../.env.example)设置 `EMBEDDING_TIMEOUT_SECONDS=60`。未设置时，[后端](../backend/src/zhiju/settings.py)和 [Compose](../compose.yaml)回退到 30 秒 |
| 重排与向量库 | `RERANK_TIMEOUT_SECONDS=5`，`QDRANT_TIMEOUT_SECONDS=15`，分别作用于不同服务 |
| 浏览器与代理 | [网页问答请求](../frontend/src/api/chat.ts)上限 180 秒。[内置 Nginx](../deploy/nginx.conf)关闭代理缓冲，`proxy_read_timeout` 为 330 秒。外层代理的较短超时仍可能提前断流 |

例如小团队共用一个配额较低的模型账号，可以在私有 `.env` 中仅调整以下三项，先限制并发和通用预算。示例数值按使用情况调整。

```dotenv
CHAT_MAX_CONCURRENT=2
MODEL_REQUEST_TOKEN_BUDGET=131072
MODEL_DAILY_TOKEN_BUDGET=1000000
```

已有部署先等在途工作结束。在项目根目录使用[部署说明中的终端函数](deployment.md#4-定义当前终端的命令)，让服务使用新环境。单纯重启原有容器不会更新容器环境变量。

```sh
zhiju_compose config --quiet
zhiju_compose up -d --no-build --wait api worker scheduler
```

模型名称、超时、上下文和输出上限等还可通过管理员页面保存。[运行配置修订](../backend/src/zhiju/model_gateway/configuration.py)生效后优先于相应环境参数，按请求或索引任务读取。在途调用沿用原配置。服务地址和密钥仍由部署环境提供。

## 入库卡住时怎么查

1. **先看文档状态。** 在「文档管理 → 上传与审批」确认已批准，OCR 文档还要通过质量复核。解析完成后仍需建索引并发布，才能检索。网页快照及额外的 PDF 重解析需要手动发布。
2. **查依赖与进程。** 访问 `/api/health` 检查 API 响应，`/api/health/database` 检查数据库。管理员点「管理与运行 → 运行与反馈 → 检查依赖状态」，可查看 PostgreSQL、Redis 和 Qdrant。[依赖检查](../backend/src/zhiju/core/readiness.py)不调用模型，也不能证明 worker 正在消费任务。
3. **判断是否要重试。** [Celery 调度器](../backend/src/zhiju/tasks/worker.py)每 5 秒安排一次待处理任务扫描，每 10 秒安排一次索引清理。默认 worker 并发 2。进程意外中断后，[解析](../backend/src/zhiju/knowledge_base/documents.py)和[建索引](../backend/src/zhiju/knowledge_base/indexing.py)可在租约过期后重新派发。已领取 3 次仍因中断回收时标记 `worker_interrupted`。明确的模型、预算或存储故障可直接失败。管理员可在「版本与任务」查看错误码，排除原因后到「上传与审批」重试。更新失败时原已发布版本仍可用。

在本机查看服务状态和近期日志可使用下列命令。分享排障信息时仅提供必要的请求编号、时间、状态和脱敏错误码，避免公开完整配置或原始日志。

```sh
zhiju_compose ps
zhiju_compose logs --since 10m --tail 100 api worker scheduler
```

问答页的「请求信息」可用来关联运行记录。发起问答前被拒绝的请求可能没有执行记录，此时通过响应头 `X-Request-ID` 对照 [API 的 HTTP 日志](../backend/src/zhiju/core/request_trace.py)。需要恢复数据时请按[隔离恢复步骤](deployment.md#恢复到隔离位置)操作。
