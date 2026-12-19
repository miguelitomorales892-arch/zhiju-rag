<div align="center">

![ZhiJu RAG · 跨库检索、多轮问答、原文回查](docs/assets/zhiju.svg)

# 知据

**基于 LangChain 的技术文档与项目知识库**

在本机部署，跨库提问。复杂问题交给检索 Agent 分步查证，点开引用核对原文。

[![LangChain 1.4.7、DeepSeek 流式问答、检索 Agent、Ragas 0.4.3、Vue 3、TypeScript 6、Python 3.14、FastAPI 0.161、PostgreSQL 18、Qdrant 1.20、Redis 8、Celery 5](docs/assets/stack.svg)](docs/environment.md)

[1,000 份文档 · 100 道独立题](#实测结果)　单库完整通过 **91** 题，双库完整通过 **92** 题

[**下载源码 ZIP**](https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip)　·　[**快速开始**](#快速开始)　·　[**新手指南 PDF**](docs/getting-started.pdf)

[演示](#界面演示) · [功能](#项目功能) · [RAG 流程](#rag-工作流程) · [架构](#系统架构) · [Agent](#langchain-与检索-agent) · [容错](#故障处理) · [评测](#rag-评测方法) · [实测](#实测结果) · [文档](#文档与源码)

</div>

## 界面演示

[连续追问](#连续追问与原文定位) · [跨库检索](#同时检索两份手册) · [文档管理](#审批更新与回退) · [深入检索记录](#langchain-与检索-agent) · [手机端](docs/README.md#在手机上继续对话)

界面截图使用项目实际前端、模拟接口与虚构资料。点击截图可放大，想在自己的电脑上试一遍，可以从[两份公开手册](docs/demo.md)开始。

### 连续追问与原文定位

**网关遇到 401 和 503，都能重试吗？**

先问 401，手册要求[检查令牌，不自动重试](docs/examples/星桥网关运维手册.md?plain=1#L12)。再追问「那遇到 HTTP 503 呢？」点开回答中的 `[E1]`，右侧高亮的[手册第 9 行](docs/examples/星桥网关运维手册.md?plain=1#L9)写明，最多重试 **3 次**，每次等待 **5 秒**，首次请求另计。可以往下看[这次追问的 RAG 流程](#rag-工作流程)。

[![知据问答界面，左侧保留历史会话，中间连续提问，右侧定位到星桥网关手册第 9 行](docs/assets/qa.png)](docs/assets/qa.png)

### 同时检索两份手册

**网关和客户端都能重试，各自的上限是多少？**

一起选中「星桥网关」和「Nova SDK」。结果会标出库名、文档和行号，可以分别打开[网关手册](docs/examples/星桥网关运维手册.md?plain=1#L9)与 [SDK 说明](backend/evaluation/examples/smoke/corpus/nova.md?plain=1#L2)。SDK 只写了重试上限，不能照搬网关的 5 秒间隔。

[![跨库资料检索，同时选中两个知识库，分别查看星桥网关与 Nova SDK 的重试规则](docs/assets/search.png)](docs/assets/search.png)

点击「将检索词带到问答」，会沿用刚才选择的两个库。让回答分别标注出处，再追问「Nova 也要等 5 秒吗？」就能检查系统有没有混用两份手册。

[![星桥的重试上限和等待时间来自手册第 9 行。Nova 的说明只给出重试上限，没有指定间隔。](docs/assets/two-sources.svg)](docs/demo.md#在自己的电脑上演示)

<details>
<summary><strong>在手机上继续对话 · 查看三个操作画面</strong></summary>

| ① 选会话 | ② 继续追问 | ③ 核对原文 |
| :---: | :---: | :---: |
| [![在历史对话中选择网关故障与重试策略](docs/assets/mobile-history.png)](docs/assets/mobile-history.png) | [![在原对话里继续问 HTTP 503](docs/assets/mobile-chat.png)](docs/assets/mobile-chat.png) | [![查看高亮的手册第 9 行和返回引用处按钮](docs/assets/mobile-source.png)](docs/assets/mobile-source.png) |

点任一张图可放大。看完原文，点「返回引用处」继续提问。要换个话题，可以新建对话，或改用不写入历史的临时问答。

</details>

## 快速开始

准备一台 **x86-64** 电脑，安装支持 Linux 容器的 [Docker](https://docs.docker.com/compose/install/) 和 **Compose v2.20.2+**。[下载源码](https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip)并完整解压。首次构建需要联网，无需另装 Python 或 Node.js。

| 系统 | 在源码根目录启动 |
| --- | --- |
| **Windows** | 启动 Docker Desktop，使用 Linux 容器，双击 **`启动知据.bat`** |
| **Linux** | 启动 Docker Engine，执行 **`./start.sh`**。解压后没有执行权限时用 `bash start.sh` |

1. **配置模型**　启动向导自动生成 `.env` 和存储凭据。按提示填入回答和向量服务的密钥。只想看界面，可在第一个密钥提示处按回车，稍后再[接入模型](docs/deployment.md#3-接入模型)。
2. **登录本机**　按终端提示创建首位管理员。服务就绪后打开 [127.0.0.1:8080](http://127.0.0.1:8080/) 登录。下次使用同一个启动文件即可。
3. **发布第一份手册**　在「文档管理」新建知识库，上传 [星桥网关运维手册](docs/examples/星桥网关运维手册.md)。进入「上传与审批」点「批准并入库」，发布后试问「HTTP 503 时最多重试几次？」

> [!NOTE]
> 账号、原件和索引保存在本机。入库、语义检索和问答会向配置的模型服务发送相关资料或问题，可能产生费用。建议先用公开示例体验。

[图解安装与使用](docs/getting-started.pdf) · [手动部署](docs/deployment.md#手动部署) · [备份与恢复](docs/deployment.md#备份)

<details>
<summary><strong>第一次使用时，哪些操作需要模型服务？</strong></summary>

| 要做的事 | 需要的服务 | 怎样确认结果 |
| --- | --- | --- |
| 启动和注册 | 本地 Docker 服务 | 登录后能看到知识库入口 |
| 把第一份手册发布到库里 | 向量服务 | 「文档列表」显示已发布 |
| 在已发布内容中查错误码 | 选关键词检索、关闭重排即可使用本机索引 | 点「查看原文」核对命中行 |
| 依据手册回答并追问 | 回答服务，向量和混合检索还需要向量服务 | 出现完整正文，点引用能回到相应段落 |
| 启用千问重排 | 另配重排服务 | 在检索信息里查看重排是否生效 |

新安装默认使用向量检索、关闭重排。要对照下文的混合检索结果，请先看[实测参数](docs/validation.md#两次建库使用的配置)。

</details>

## 项目功能

| 使用场景 | 能做什么 |
| --- | --- |
| **找资料** | 用关键词查错误码和配置项，用语义检索查现象，或混合两路结果。可同时选多个知识库，按产品版本筛选。 |
| **连续提问** | 默认多轮对话，逐段显示回答。切回历史会话时恢复检索范围，也可单独发起临时问答。 |
| **核对出处** | 从回答跳到文档原文，检查库名、版本和行号。手册更新后，旧引用仍指向当时保留的版本。 |
| **分步查证** | 选「深入检索」启用检索 Agent，查看它查了哪些词、为何停止、还有哪些问题没查明。 |
| **比较文档** | 指定资料做版本比较或范围摘要，按版本核对差异和出处。 |
| **管理知识库** | 上传 TXT、Markdown、PDF、DOCX 或 HTML。管理员可审批入库、复核 OCR、查看任务、知识库统计和操作审计。 |

**共享范围**　新账号注册后即可阅读所有开放库的已发布资料。会话和个人记忆按账号隔离，普通成员上传的文件需管理员批准后才能发布。[团队使用前先了解访问范围](docs/deployment.md#让其他人访问)

### 审批、更新与回退

成员上传文件后，管理员在「上传与审批」核对原件。第一次发布选「新建文档」，更新现有手册时要选对**更新目标**。左侧统计的是当前库，能看出还有多少任务在处理、多少文档已经可以检索。

[![文档管理页展示知识库统计、待审批手册、产品版本和批准并入库按钮](docs/assets/approval.png)](docs/assets/approval.png)

下图是新手册发布后的「版本与任务」。新版已就绪，旧版保留了回退入口。**发布失败时，检索仍使用上次成功发布的版本。** 若旧版与当前向量配置兼容、原件和索引齐全，管理员可以将它重新设为当前版本。

[![星桥网关手册新版已发布，旧代次可以回退](docs/assets/versions.png)](docs/assets/versions.png)

[手册换版时序图](docs/architecture.md#为什么更新失败后旧手册仍能查到) · [上传与审批步骤](docs/README.md#发布第一份资料) · [卡在处理中时如何排查](docs/reliability.md#入库卡住时怎么查)

## RAG 工作流程

**为什么先问 401，追问 503 时，系统能从「不要重试」改成「最多重试 3 次」？** 因为每一轮都重新查手册。上轮问题帮助确定你还在问星桥网关，本轮查到的条款决定答案。

知据使用 **RAG（Retrieval-Augmented Generation，检索增强生成）**。发布资料时先建索引。提问时先找原文，再把挑出的原文和问题一起交给模型，最后让读者点开引用核对。

[![文档入库后发布索引。每轮按范围检索、回读原文、挑选并编号证据，模型据此生成，用户可回查当时的版本。](docs/assets/rag-flow.svg)](docs/assets/rag-flow.svg)

### 一份手册如何变成可检索的片段

以 [星桥网关运维手册](docs/examples/星桥网关运维手册.md) 为例。管理员批准后，后台按 Markdown 标题切出 **4 段**。第 3 段保留「连接与故障恢复」标题和第 9 行的重试规则，第 4 段保留「权限错误」和第 12 行的 401 规则。这样，两条看似相反的规定各自带着适用条件。

- **找片段**　嵌入模型把每段原文转成向量，供语义检索使用。知据也从原文提取 `http`、`503`、`重试` 等词项，供关键词检索使用。两种索引都在 Qdrant。
- **找回原文**　PostgreSQL 保存片段原文、标题路径、所属文档、索引版本和位置。两边用同一个片段 ID 对应。索引校验通过、版本发布后，新问题才能搜到它。

### 追问一句话，系统做了什么

本例只索引这份手册，使用**关键词检索**并关闭重排。排名和证据编号来自本地复现，回答为示例。新安装默认用向量检索，[正式评测](#实测结果)用混合检索和重排，顺序可能不同。

[![首问时权限错误排第一。追问时连接与故障恢复排第一，成为 E1。401 的规定排在第二，编号 E2。](docs/assets/rag-evidence.svg)](docs/rag.md#两轮检索的实际结果)

1. **检索（R）**　同一会话里追问「那遇到 HTTP 503 呢？」时，系统带上首轮原问补足产品名和「能否重试」这个条件。限定可读的已发布版本后，按检索词找候选片段，再按 ID 取回原文。
2. **增强（A）**　对候选去重、控制长度并编号。这次 4 段都放得下。知据用 LangChain 组装回答规则、本轮原问题、历史线索和证据正文。模型能同时看到 `E1` 的 503 条款与 `E2` 的 401 条款，需要按本轮错误码选用。
3. **生成（G）**　DeepSeek 逐段输出回答。以「最多重试 3 次，每次等 5 秒，首次请求另计。[E1]」为例，服务检查 `E1` 是否属于本轮。点击引用可查看第 8～10 行，核对[第 9 行的原话](docs/examples/星桥网关运维手册.md?plain=1#L9)。

**这次检索命中 4 段，模型读到 4 段，示例回答只引用了 1 段。** 即使编号有效，也要核对引用是否支持具体结论。

[逐步看检索词和模型输入](docs/rag.md#从同一会话里的两次提问开始) · [看默认配置与评测配置的区别](docs/rag.md#换成向量或混合检索会怎样) · [没有证据时怎么办](docs/rag.md#从流式输出回到原文)

### 上千个片段如何筛到最多五段

[单库实测](docs/validation.md#两次建库使用的配置)用到 1,000 份文档。入库时，嵌入模型已经为 1,146 个片段生成了向量。提问时，只需为检索词生成查询向量，按语义找出相近片段，再用关键词查找相同术语。两路结果按排名融合，千问重排最多比较 20 段，DeepSeek 最多读到 5 段证据。

[![单库实测，初排前五有 77 个可答会话找齐依据，重排后有 80 个找齐，组装上下文后仍有 80 个。](docs/assets/rag-candidates.svg)](docs/rag.md#大库里为什么先取-20-段再选-5-段)

举例说，某条必要规则初排在第 6 位，提前只取前 5 段就会漏掉它。先保留更多候选，重排才有机会把这条规则移入前列。若两路召回都没找到它，重排也无法补回。[怎样选择最终证据](docs/rag.md#为什么排名和最终引用不同) · [为什么找齐证据仍可能答错](#双库联合回答)

## 系统架构

[系统总览图](docs/assets/pipeline.svg) · [组件分工与技术选型](docs/architecture.md#单机部署拓扑) · [从代码追踪一次操作](docs/architecture.md#从代码追踪一次操作)

- **文档入库**　Celery Beat 定时派发任务，Redis 负责排队。worker 解析文件、切分原文、生成向量并构建索引。扫描件可启用 RapidOCR，识别后需复核。[发布与回退](docs/architecture.md#一份手册怎样发布)
- **跨库检索**　服务先确定可读范围，再从 Qdrant 检索。混合模式用 RRF 合并 BM25 与向量排名，回 PostgreSQL 核对原文和位置后，可选用外部服务重排。[召回与排序](docs/rag.md#三种检索方式如何选) · [单库与双库召回率](#检索召回率)
- **流式问答**　FastAPI 将模型输出转换为 SSE 事件。Vue 3 与 TypeScript 前端通过 Nginx 接收正文和引用，点击编号可打开对应版本的原文。[从回答回到原文](docs/rag.md#从流式输出回到原文)

### 混合检索如何排序

例如，查「网关 503 重试次数」时，关键词检索擅长命中 `503`，向量检索能找到描述故障现象的相似片段。RRF 对同一片段在两路中的名次分别计分，再相加。下图用示例名次解释为什么同时命中两路的片段可能排在前面。

[![RRF 算例，星桥在两路分列第 1 和第 4，累计约 0.0320。Nova 只在向量检索排第 1，约 0.0164。](docs/assets/rank-fusion.svg)](docs/rag.md#三种检索方式如何选)

开启重排后，服务再用检索词和候选正文调整顺序。最后还要去重、选择来源并控制上下文长度。普通问答最多带入 **5 段、共 6,000 个字符**，同时受 token 预算约束。[查看证据如何入选](docs/rag.md#为什么排名和最终引用不同)

### 本机部署与数据去向

浏览器从一个地址进入，API 处理在线请求，后台任务单独运行。实线表示本机通信，虚线标出模型请求。使用外部模型服务时，问题或相关资料可能离开本机。

[![七个 Compose 服务、数据挂载与外部模型请求的连接关系](docs/assets/deployment.svg)](docs/architecture.md#单机部署拓扑)

<details>
<summary><strong>展开部署组件与代码入口</strong></summary>

[Docker Compose](compose.yaml) 启动 7 个服务，原件使用共享目录保存。模型服务[单独配置](docs/environment.md#模型与可选功能)。LangChain 负责接入 DeepSeek，向量化和可选重排通过 HTTPX 调用各自的服务。

| 服务 | 职责 | 实现 |
| --- | --- | --- |
| `web` | Nginx 托管 Vite 构建的前端，代理 API 和流式响应 | [Vue 入口](frontend/src/App.vue) · [代理配置](deploy/nginx.conf) |
| `api` | FastAPI 校验会话和权限，提供检索、问答与管理接口 | [路由](backend/src/zhiju/api/routes/) · [模型网关](backend/src/zhiju/model_gateway/) |
| `scheduler` · `redis` · `worker` | 定时调度、排队、异步解析、建索引与清理 | [后台任务](backend/src/zhiju/tasks/worker.py) · [文档解析](backend/src/zhiju/file_rag/format_parsers.py) |
| `postgres` | 通过 SQLAlchemy 管理账号、会话、版本、审批与审计 | [数据模型](backend/src/zhiju/db/models.py) · [数据库迁移](backend/migrations/versions/) |
| `qdrant` | 保存稠密向量与全文字段，限定检索范围 | [索引查询](backend/src/zhiju/file_rag/vector_store.py) · [排名融合](backend/src/zhiju/file_rag/fusion.py) |

</details>

## LangChain 与检索 Agent

默认的「依据问答」先检索再回答。知据用 [LangChain 消息](backend/src/zhiju/chat/context.py)组织问题、历史线索和编号证据，通过 [`ChatDeepSeek.astream()`](backend/src/zhiju/model_gateway/chat.py) 逐段接收回答。

「深入检索」启用**只读检索 Agent**。例如，首轮只查到故障码 `E604`，还缺处理方法，模型可以选用这个故障码补查。知据负责拆题、校验检索词和执行查询，始终沿用用户选定的范围。每题最多 **3 轮、6 次检索**，其中模型最多做 **1 次**补查决策。

下图把自动化用例改写成中文。展开「已检索的问题」可看到第 3 次查询带上了 `E604`。点回答中的 `[E2]`，右侧会定位到队列故障处理手册。这里的操作仅用于说明模拟案例。

[![深入检索用了两轮和三次查询。右侧高亮 E604 对应的处理步骤。](docs/assets/agent.png)](docs/assets/agent.png)

[查看 E604 补查示例](docs/rag.md#检索-agent-如何决定是否补查) · [模型规划](backend/src/zhiju/chat/deep_planner.py) · [检索循环](backend/src/zhiju/chat/deep.py) · [界面记录](frontend/src/components/DeepSearchTrace.vue)

## 故障处理

模型服务不可用时，可以在「资料检索」选**关键词检索**并关闭重排，继续查已发布的原文。新文档入库仍需要向量服务。

回答服务持续报错时，熔断器暂停新的模型请求。冷却结束后，由下一次实际调用试探恢复。已经失败的问题不会自动重发。

[![上游限流后暂停 15 秒，连续三次异常或超时后暂停 30 秒，欠费后暂停 60 秒](docs/assets/circuit.svg)](docs/reliability.md#回答模型熔断)

<details>
<summary><strong>展开默认限流、熔断与降级策略</strong></summary>

| 情况 | 系统行为 |
| --- | --- |
| 请求超额 | 每个 API 进程给问答和独立检索各 5 个并发名额，每类每账号 1 个。满额返回 HTTP 429。 |
| 回答服务限流或异常 | 上游返回 429 时暂停该模型 15 秒。连续 3 次超时或服务异常时暂停 30 秒，冷却后由下一次实际调用试探恢复。 |
| 重排超时 | 保留原检索顺序，提示已降级。 |
| 证据不足 | 显示缺证、澄清或引用异常状态。引用可打开只说明编号有效，仍应核对原文是否支持结论。 |

</details>

[并发与限流](docs/reliability.md#并发与限流) · [回答模型熔断](docs/reliability.md#回答模型熔断) · [模型预算](docs/reliability.md#模型预算) · [入库排障](docs/reliability.md#入库卡住时怎么查)

<details>
<summary><strong>数据备份与恢复 · 查看隔离恢复流程</strong></summary>

[![从日备份生成、隔离恢复到权限和引用核对](docs/assets/restore.svg)](docs/deployment.md#备份)

Windows 每日在线备份需要另行配置。备份包包含原件、数据库、配置密钥和向量，使用受限目录保存。换机时先在独立环境核对权限、文档和历史引用，再决定是否切换。[设置备份](docs/deployment.md#windows-每日在线备份) · [恢复命令](docs/deployment.md#恢复到隔离位置)

</details>

## RAG 评测方法

知据采用[项目 RAG 评价协议 v3](backend/evaluation/README.md#定版评测)，并在独立评测环境接入 **[Ragas 0.4.3](https://github.com/vibrantlabsai/ragas/releases/tag/v0.4.3)**。两套结果分开报告，方便从一次错误追到具体环节。

**定版测试**用标注的来源和原文摘录计算召回率，用 AI 辅助逐轮核对参考要点和实际引用，通过客户端记录首字、错误和历史回读。下方的答对率和完整通过率按会话统计，未做人工抽检，也未对这批回答另跑 Ragas 评分。

**Ragas 语义诊断**用三项官方指标分析生成质量。以「星桥重试 3 次、Nova 重试 2 次」为例，如果回答只说出星桥的规则，这句话有依据，但还漏答了 Nova 的部分。

| Ragas 指标 | 评分依据 | 能发现的问题 |
| --- | --- | --- |
| [Faithfulness · 忠实度](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/) | 拆分回答中的事实，核对实际送给模型的上下文 | 模型是否添加了手册没写的规则 |
| [AnswerRelevancy · 回答相关性](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_relevance/) | 从回答反推问题，比较它们与原问题的向量相似度 | 问重试次数，却只答了超时时间 |
| [FactualCorrectness · 事实 F1](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/factual_correctness/) | 对照完整参考答案，兼顾事实精确率和召回率 | 答对其中一款产品，另一款漏答或答错 |

早期开发评测在 40 轮真实回答上取得 **84 个有效指标值**。各指标适用的回答不同，分组均值、样本量与未评分原因见 [Ragas 实测示例](backend/evaluation/README.md#ragas-开发批示例)。

<details>
<summary><strong>查看 Ragas 历史开发批的三项评分</strong></summary>

[![Ragas 在 HotpotQA、Chatchat 文档题和合成业务场景的开发批诊断。括号为已评轮数。](docs/assets/ragas.svg)](backend/evaluation/README.md#ragas-开发批示例)

忠实度和回答相关性各评了 33 轮，事实 F1 评了 18 轮。短参考答案不足以核对完整事实，留作未评分的项目不计入均值。

</details>

<details>
<summary><strong>从一条引用看懂三个不同的分数</strong></summary>

假设检索前 5 段包含两份手册，回答正确给出了两款产品的次数，却把两条结论都指向了星桥手册。

- **必要证据 Recall@5** 为 2/2。检索找到了两份材料。
- **整题正确**可以通过。两个次数及对应产品都答对了。
- **引用支持率**只有 1/2。读者沿着第二条引用找不到 Nova 的规则，整题无法完整通过。即使全部上下文足以推出答案，也仍需逐条核对引用。

这个例子用于说明评分方法。[打开两份示例手册](docs/demo.md) · [查看评分实现](backend/evaluation/run_acceptance.py) · [本机零费用演练](backend/evaluation/README.md#零费用上手)

</details>

## 实测结果

同一组 100 个独立会话，**单库 95 题答对、91 题完整通过，双库 94 题答对、92 题完整通过**。完整通过要求每轮都有可回读的正文、回答正确，所有需要举证的事实也都有引用支持。

[![同一组 100 题。单库完整通过 91 题、答对但引用不足 4 题、交付后答错 4 题、未完整交付 1 题。双库依次为 92、2、3、3 题。](docs/assets/evaluation.svg)](docs/validation.md#双库检索与问答)

**测试条件**　2026-12-18，使用同一批 1,000 份文档、1,146 个片段，分别建成 1 个库和 2 个各含 500 份文档的库。两次均使用 5 个并发账号，BM25 与向量双路检索、RRF 融合、千问重排、DeepSeek Flash 低推理模式。独立题组中 10 题基于项目文档，90 题基于合成技术手册。[后端快照与参数](docs/validation.md#两次建库使用的配置)

### 检索召回率

**必要证据 Recall@5** 衡量前 5 个片段覆盖了多少组必要证据。只统计 80 个可答会话，共 97 轮、132 组标注证据。先按来源和原文摘录算每轮命中比例，再在会话内取平均，最后对会话等权平均。

| 检查位置 | 单库 Recall@5 | 双库 Recall@5 | 证据齐全（各组） |
| --- | ---: | ---: | ---: |
| 混合检索初排 | 98.125% | 98.125% | 77 / 80 |
| 千问重排后 | **100%** | **100%** | 80 / 80 |
| 最终选入上下文 | **100%** | **100%** | 80 / 80 |

两次初排各有 3 题只找齐一半证据，重排后都补齐了。[查看评分公式与算例](docs/validation.md#检索召回率怎么算)

### 双库联合回答

双库测试每轮都选中两个库。其中 **21 题必须结合两库才能答全**，其余题检验系统在较多来源中能否选对资料或说明缺口。

| 题型 | 题数 | 初排齐全 | 重排齐全 | 引用两库 | 完整通过 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 跨文档 | 15 | 13 | 15 | 15 | 15 |
| 版本辨析 | 6 | 6 | 6 | 6 | 5 |
| **合计** | **21** | **19** | **21** | **21** | **20** |

未通过的版本题里，回答正确比较了两版的处理窗口，却进一步断言窗口内的样本不会归档。手册没有给出这个保证。[双库测试与失分分析](docs/validation.md#双库检索与问答) · [用两份公开手册试问](docs/demo.md)

### 回答与引用

| 质量指标 | 单库 | 双库 | 项目目标 |
| --- | ---: | ---: | ---: |
| 可答题正确率 | 96.25%（77/80） | 93.75%（75/80） | ≥85% |
| 资料不足时处理正确 | 90%（18/20） | 95%（19/20） | ≥90% |
| 有答案却拒答 | 0/80 | 0/80 | ≤10% |
| 多轮完整通过 | 80%（12/15） | 80%（12/15） | ≥80% |
| 引用支持率 | 98.20%（492/501） | 98.59%（419/425） | ≥95% |
| 引用覆盖率 | 97.04%（492/507） | 98.36%（419/426） | ≥90% |

支持率看**带引用的事实**有多少得到所引原文支持，覆盖率看**所有应举证的事实**有多少得到支持。分母随生成内容而变。两次的多轮完整通过率都刚好达到目标。

[![六类题的完整通过数，每格是一个会话。两组的多轮追问均完整通过 12 道。](docs/assets/category-results.svg)](docs/validation.md#双库成绩)

<details>
<summary><strong>展开六类题的独立组成绩</strong></summary>

表中每格为「答对题数 / 完整通过题数」。上方需要两库的 21 题已经包含在跨文档和版本辨析中。

| 题型 | 题数 | 单库 | 双库 |
| --- | ---: | ---: | ---: |
| 直接事实 | 20 | 20 / 20 | 18 / 18 |
| 精确术语 | 20 | 18 / 18 | 20 / 20 |
| 跨文档 | 15 | 15 / 15 | 15 / 15 |
| 版本辨析 | 10 | 10 / 10 | 9 / 9 |
| 多轮追问 | 15 | 14 / 12 | 13 / 12 |
| 资料不足 | 20 | 18 / 16 | 19 / 18 |
| **合计** | **100** | **95 / 91** | **94 / 92** |

[单库分题型结果](docs/validation.md#分题型结果) · [双库分题型结果](docs/validation.md#双库检索与问答)

</details>

### 首字延迟与交付

每次预热 20 轮后，统计开发回归组 115 轮与独立题组 117 轮，分别保留全部 232 轮正式请求。首字从提交问题算到收到第一段正文，进度提示不计入。

[![检索、首段正文与请求结束的耗时对照。白点为 P50，右端为 P95。](docs/assets/latency.svg)](docs/validation.md#单库与双库负载对照)

| 5 并发实测 | 单库 | 双库 |
| --- | ---: | ---: |
| 检索 P95，含向量化和重排 | 2.70 秒 | 2.48 秒 |
| 首字 P50 / P95，仅有正文 | 3.18 / 4.54 秒 | 3.28 / 4.75 秒 |
| 完成或报错 P95 | 5.01 秒 | 5.19 秒 |
| 8 秒内收到首字并完整交付 | **231/232（99.57%）** | **228/232（98.28%）** |

按「[4 秒内出现首段正文，最终完整交付](docs/validation.md#用户在几秒内能看到回答)」统计，单库为 **200/232** 轮，双库为 **194/232** 轮。单库有 1 轮、双库有 4 轮未完整交付，均未补跑。本次只测普通问答。超过两个库、深入检索 Agent 的同规模表现以及并发上限仍未测量。

[性能与失败原因](docs/validation.md#单库与双库负载对照) · [单库历次对照](docs/validation.md#延迟与交付) · [并发与恢复测试](docs/validation.md#跨库与恢复测试) · [26 项能力清单](docs/validation.md#逐项结果)

## 文档与源码

- **使用与部署**　[使用手册](docs/README.md) · [项目演示](docs/demo.md) · [部署与恢复](docs/deployment.md) · [配置样例](.env.example)
- **技术设计**　[系统架构](docs/architecture.md) · [检索与问答](docs/rag.md) · [检索 Agent](docs/rag.md#检索-agent-如何决定是否补查) · [故障处理](docs/reliability.md) · [能力与实测](docs/validation.md)
- **本地开发**　[开发指南](docs/development.md) · [环境与依赖](docs/environment.md) · [前端](frontend/src/) · [后端](backend/README.md) · [部署文件](deploy/)
- **评测复现**　[评测协议、公开样例与零费用演练](backend/evaluation/README.md) · [独立 Ragas 环境](backend/README.md#ragas-官方证据支持评分独立环境)

[![前端检查](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/frontend-ci.yml/badge.svg?branch=main)](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/frontend-ci.yml)
[![后端检查](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/backend-ci.yml/badge.svg?branch=main)](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/backend-ci.yml)

知据（ZhiJu RAG）独立开发，模块职责划分参考了 [Langchain-Chatchat](https://github.com/chatchat-space/Langchain-Chatchat)。[参考版本与实现归属](docs/architecture.md#参考实现与归属)

<div align="center">

[返回顶部 ↑](#知据)

</div>
