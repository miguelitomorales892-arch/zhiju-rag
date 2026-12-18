<div align="center">

![ZhiJu RAG · 跨库检索、多轮问答、原文回查](docs/assets/zhiju.svg)

# 知据

**基于 LangChain 的技术文档与项目知识库**

在本机部署，跨库提问。复杂问题交给检索 Agent 分步查证，点开引用核对原文。

[![LangChain 1.4.7、DeepSeek 流式问答、检索 Agent、Vue 3、TypeScript 6、Python 3.14、FastAPI 0.161、PostgreSQL 18、Qdrant 1.20、Redis 8、Celery 5](docs/assets/stack.svg)](docs/environment.md)

[**下载源码 ZIP**](https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip)　·　[**快速开始**](#快速开始)　·　[**新手指南 PDF**](docs/getting-started.pdf)

[演示](#界面演示) · [功能](#项目功能) · [架构](#系统架构) · [Agent](#langchain-与检索-agent) · [容错](#故障处理) · [实测](#实测结果) · [文档](#文档与源码)

</div>

## 界面演示

**网关遇到 401 和 503，都能重试吗？**

先问 401，手册要求[检查令牌，不自动重试](docs/examples/星桥网关运维手册.md?plain=1#L12)。再追问「那遇到 HTTP 503 呢？」点开回答中的 `[E1]`，右侧高亮的[手册第 9 行](docs/examples/星桥网关运维手册.md?plain=1#L9)写明，最多重试 **3 次**，每次等待 **5 秒**，首次请求另计。

[![知据问答界面，左侧保留历史会话，中间连续提问，右侧定位到星桥网关手册第 9 行](docs/assets/qa.png)](docs/assets/qa.png)

<details>
<summary><strong>跨库检索截图 · 3 次和 2 次分别出自哪份手册？</strong></summary>

一起选中「星桥网关」和「Nova SDK」。结果会标出库名、文档和行号，可以分别打开[网关手册](docs/examples/星桥网关运维手册.md?plain=1#L9)与 [SDK 说明](backend/evaluation/examples/smoke/corpus/nova.md?plain=1#L2)。SDK 只写了重试上限，不能照搬网关的 5 秒间隔。

[![跨库资料检索，同时选中两个知识库，分别查看星桥网关与 Nova SDK 的重试规则](docs/assets/search.png)](docs/assets/search.png)

</details>

两张截图使用仓库里的公开示例和本地模拟接口。点击图片放大，或[在本机复现演示 →](docs/demo.md)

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

## 系统架构

后台负责建索引，用户提问时只查**已发布的版本**。新手册构建成功后才切换版本，更新失败时旧手册仍可查。下图以混合检索为例。

[![后台发布文档后，在线问答通过 Qdrant 检索，使用 LangChain 接入 DeepSeek。可选检索 Agent 在原范围内分步查证。](docs/assets/pipeline.svg)](docs/architecture.md#单机部署拓扑)

- **文档入库**　Celery Beat 定时派发任务，Redis 负责排队。worker 解析文件、切分原文、生成向量并构建索引。扫描件可启用 RapidOCR，识别后需复核。[发布与回退](docs/architecture.md#一份手册怎样发布)
- **跨库检索**　服务先确定可读范围，再从 Qdrant 检索。混合模式用 RRF 合并 BM25 与向量排名，回 PostgreSQL 核对原文和位置后，可选用外部服务重排。[召回与排序](docs/rag.md#三种检索方式如何选) · [单库 Recall@5 实测](#检索召回率)
- **流式问答**　FastAPI 将模型输出转换为 SSE 事件。Vue 3 与 TypeScript 前端通过 Nginx 接收正文和引用，点击编号可打开对应版本的原文。[从回答回到原文](docs/rag.md#从流式输出回到原文)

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

[查看 E604 补查示例](docs/rag.md#检索-agent-如何决定是否补查) · [模型规划](backend/src/zhiju/chat/deep_planner.py) · [检索循环](backend/src/zhiju/chat/deep.py) · [界面记录](frontend/src/components/DeepSearchTrace.vue)

## 故障处理

模型服务不可用时，可以在「资料检索」选**关键词检索**并关闭重排，继续查已发布的原文。新文档入库仍需要向量服务。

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

## 实测结果

**2026-12-18 同题复测**　单库 1,000 份文档，5 个并发账号。独立题组 100 个会话中，**95 个答对，91 个完整通过**。80 个有答案的会话在重排后都找齐了必要证据。

沿用 12 月 17 日的 v23.1 冻结配置和题集，重新建库并生成回答。检索使用 BM25 与向量双路召回、RRF 融合和千问重排，回答使用 DeepSeek Flash。独立题组含 10 道项目文档题和 90 道合成手册题。答案与引用经 AI 辅助评阅，未做人工抽检。

### 检索召回率

**Recall@5** 衡量前 5 个片段覆盖了多少组必要证据。只统计 80 个可答会话，共 97 轮、132 组标注证据。每轮按来源和原文摘录匹配，先在会话内取平均，再对会话取平均。

| 检查位置 | Recall@5 | 证据齐全的会话 |
| --- | ---: | ---: |
| 混合检索初排 | 98.125% | 77 / 80 |
| 千问重排后 | **100%** | **80 / 80** |
| 最终选入上下文 | **100%** | **80 / 80** |

重排后，前 5 段的召回率提高了 **1.875 个百分点**。补齐证据的 3 个会话包括 2 个同库跨文档问题和 1 个版本问题。[查看评分公式和算例](docs/validation.md#检索召回率怎么算)

### 回答与引用

80 道可答题中答对 77 道，20 道资料不足的题中正确处理 18 道。95 道答对的题里，4 道引用不充分。下图每格代表一道题。

[![独立题组 91 道完整通过，4 道答对但引用不足，4 道交付后判错，1 道未完整交付](docs/assets/evaluation.svg)](docs/validation.md#分题型结果)

| 指标 | 结果 | 具体看什么 |
| --- | ---: | --- |
| 可答题正确率 | **96.25%** | 77 / 80 道覆盖全部关键答案，错误拒答 0 道 |
| 缺证处理正确率 | **90%** | 18 / 20 道正确指出资料缺口且未编造 |
| 多轮完整通过率 | **80%** | 12 / 15 个会话每轮都答对、能回读且引用充分 |
| 引用支持率 | **98.20%** | 492 / 501 条带引用的事实得到所引原文支持 |
| 引用覆盖率 | **97.04%** | 492 / 507 条应举证的事实有有效引用支持 |

<details>
<summary><strong>展开六类题的回答与交付结果</strong></summary>

| 题型 | 题数 | 完整交付 | 答对 | 完整通过 |
| --- | ---: | ---: | ---: | ---: |
| 直接事实 | 20 | 20 | 20 | 20 |
| 精确术语 | 20 | 20 | 18 | 18 |
| 同库跨文档 | 15 | 15 | 15 | 15 |
| 版本辨析 | 10 | 10 | 10 | 10 |
| 多轮追问 | 15 | 14 | 14 | 12 |
| 资料不足 | 20 | 20 | 18 | 16 |
| **合计** | **100** | **99** | **95** | **91** |

一道题对应一个会话。完整交付要求每轮返回正文且可从会话读回。完整通过还要求各轮答对，所有需要举证的事实均有原文支持。[对照开发回归组与七项质量目标](docs/validation.md#问答质量)

</details>

### 首字延迟与交付

合并开发回归组 115 轮与独立题组 117 轮，保留失败请求，另计 20 轮预热。首字从提交问题算到收到第一段答案正文，进度提示不计入。

- **检索耗时**　含查询向量化、关键词检索和重排，232 轮的 P50 为 **1.72 秒**，P95 为 **2.70 秒**。
- **首字等待时间**　231 轮收到正文，P50 为 **3.18 秒**，P95 为 **4.54 秒**。
- **8 秒内收到首字并完整交付**　**231 / 232 轮（99.57%）**。另 1 轮在输出正文前用尽 800 token 额度，未补跑。

上次同题测试有 220 / 232 轮在 8 秒内收到首字，本轮超过 95% 目标。两次使用相同的问答代码。这些数据只覆盖单库普通问答，跨库和深入检索 Agent 的质量与负载尚未按同一规模测量。

[样本与评分方法](docs/validation.md#问答质量) · [两次结果与阶段耗时](docs/validation.md#延迟与交付) · [并发与恢复测试](docs/validation.md#跨库与恢复测试) · [26 项能力清单](docs/validation.md#逐项结果)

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
