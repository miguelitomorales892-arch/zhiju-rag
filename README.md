![知据 · ZhiJu RAG｜技术文档与项目知识库](docs/assets/zhiju.svg)

<p align="center">
  <a href="https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip"><strong>下载 ZIP</strong></a>
  &nbsp; · &nbsp; <a href="#快速开始">快速开始</a>
  &nbsp; · &nbsp; <a href="docs/getting-started.pdf">指南 PDF</a>
  &nbsp; · &nbsp; <a href="docs/architecture.md">系统架构</a>
  &nbsp; · &nbsp; <a href="docs/rag.md">检索原理</a>
  &nbsp; · &nbsp; <a href="docs/reliability.md">故障处理</a>
  &nbsp; · &nbsp; <a href="docs/validation.md">实测结果</a>
</p>

**知据（ZhiJu RAG）** 是一套可在本机部署的技术文档与项目知识库。用关键词或自然语言同时查多个项目，在对话里追问，再点开引用，核对回答依据的版本、段落和原文。

[![前端检查](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/frontend-ci.yml/badge.svg?branch=main)](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/frontend-ci.yml)
[![后端检查](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/backend-ci.yml/badge.svg?branch=main)](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/backend-ci.yml)

[![知据问答界面，左侧是历史对话，中间追问 HTTP 503 的处理方式，右侧高亮手册第 9 行](docs/assets/qa.png)](docs/assets/qa.png)

示例中，HTTP 401 和 503 的重试规则不同。点击第二条回答的 `[E1]`，就能核对[手册第 9 行](docs/examples/星桥网关运维手册.md?plain=1#L9)。也可以试试[两份手册、两个不同的重试上限](docs/demo.md)。

## 快速开始

下载并完整解压[源码包](https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip)，在自己的电脑上运行。首次启动需要联网下载镜像和依赖，无需另装 Python 或 Node.js。

- **Windows x64**　启动 Docker Desktop，使用 Linux 容器，双击项目根目录的 **`启动知据.bat`**。
- **Linux x86-64**　准备 Docker Engine 和 Compose 插件，在项目根目录执行 **`./start.sh`**。无执行权限时用 `bash start.sh`。

### 第一次使用

1. **配置模型**　向导自动生成存储凭据。按提示填写回答和向量服务的密钥。想先看界面，可以在第一个密钥提示处按回车跳过，之后再[补齐配置](docs/deployment.md#3-接入模型)。
2. **创建管理员**　按终端提示设置用户名和密码。服务启动后，在浏览器打开的[本机页面](http://127.0.0.1:8080/)登录。再次启动仍使用同一个启动文件。
3. **试问第一份文档**　配置好模型后，在「文档管理」新建知识库，上传 [星桥网关运维手册](docs/examples/星桥网关运维手册.md)。在「上传与审批」点「批准并入库」，等发布后试问「HTTP 503 时最多重试几次？」

> [!NOTE]
> 账号、原件和索引保存在本机。入库、语义检索和问答会向配置的模型服务发送相关资料或问题，可能计费。请先用公开示例体验。

## 从资料到答案

| 想做什么 | 在知据里怎么做 |
| --- | --- |
| 查一条错误码或配置项 | 在「资料检索」选择关键词检索。只记得大意时可用语义检索或混合检索。 |
| 同时查多个项目 | 展开「跨库检索与问答」，勾选相关知识库。结果和引用会标出资料来自哪个库。 |
| 连续排查同一问题 | 在「知识问答」查看流式回答，沿用历史对话追问。只问一次时可切换到临时问答。 |
| 查证多个条件 | 选「深入检索」查看分步查询和未查明事项，或指定文档做版本比较和范围摘要。 |
| 核对某一版手册 | 按版本筛选文档，点击引用查看原文。文档更新后，历史引用仍指向当时保留的版本。 |
| 维护项目资料 | 上传 TXT、Markdown、PDF、DOCX 或 HTML。管理员可审批入库、复核 OCR、查看任务进度和操作审计。 |

文档在开放库中共享，**会话和个人记忆按账号隔离**。注册后即可阅读所有开放库的已发布内容，普通成员上传文件仍需管理员批准。请在[确定访问范围](docs/deployment.md#让其他人访问)后再让他人接入。

## 架构与技术栈

知据把建索引放到后台，把检索和生成留在用户请求里。两条路径通过**已发布的文档版本**衔接，更新失败时仍能查询上一次成功发布的资料。

```mermaid
flowchart LR
    A["上传与审批"] --> B["解析与建索引"]
    B --> C[("已发布的文档版本")]
    D["选库与提问"] --> E["检索与重排"]
    C --> E
    E --> F["流式回答与引用"]
```

| 组件 | 负责什么 | 设计与实现 |
| --- | --- | --- |
| Vue 3 · TypeScript · Vite · Nginx | 多库选择、历史会话、SSE 流式交互与来源面板 | [前端入口](frontend/src/App.vue) · [代理配置](deploy/nginx.conf) |
| FastAPI · PostgreSQL · SQLAlchemy | 会话校验、文档版本、审批与审计，控制哪些证据可见 | [系统拓扑与数据模型](docs/architecture.md) |
| Celery · Redis · RapidOCR | 定时派发后台任务，处理文件、可选 OCR、索引构建和清理 | [入库和更新](docs/architecture.md#一份手册怎样发布) |
| Qdrant · BM25 · RRF | 支持语义、关键词和混合检索，两路按排名融合，可选外部重排 | [召回与排序](docs/rag.md#三种检索方式如何选) |
| LangChain · DeepSeek · 独立嵌入服务 | 生成回答、组织多轮上下文和受限的多步检索 | [问答与证据](docs/rag.md) · [配置模型](docs/deployment.md#3-接入模型) |

## 故障时怎么处理

| 遇到的问题 | 默认行为 |
| --- | --- |
| 请求太多 | 问答和独立检索各有 5 个并发名额，每类每账号 1 个，均按 API 进程计。超出时返回 HTTP 429。 |
| 回答服务限流或故障 | 上游返回 429 时暂停该模型 15 秒，连续 3 次超时或服务不可用时暂停 30 秒。冷却后由下一次实际调用试探恢复。 |
| 重排超时 | 保留原检索顺序，向用户提示降级。向量服务失败时，可主动切换到关键词检索并关闭重排，继续查已发布的原文。 |
| 答案缺少证据 | 显示缺证、澄清或引用异常状态。引用可点击仅说明编号有效，仍需对照原文判断结论。 |

详细策略见[并发与限流](docs/reliability.md#并发与限流)、[熔断与降级](docs/reliability.md#回答模型熔断)、[预算与超时](docs/reliability.md#模型预算)和[入库排障](docs/reliability.md#入库卡住时怎么查)。

## 实测结果与限制

固定问答配置 v23.1 在**单库 1,000 份文档、5 个并发账号**下测量。独立新题与开发回归题分开统计，采用 AI 辅助评阅。

| 独立新题答对 | 含引用完整通过 | 引用支持率 | 全部请求中 8 秒内收到首字 |
| ---: | ---: | ---: | ---: |
| 88 / 100 | 84 / 100 | 392 / 399（98.25%） | 220 / 232（94.83%） |

最后一项合并两组正式请求，计入上游失败，低于 95% 目标。跨库界面已有交互测试，多库回答质量和负载尚未按同一规模测量。[查看样本、分母、失败原因与 26 项能力清单](docs/validation.md)。

## 文档与源码

| 入口 | 内容 |
| --- | --- |
| [使用手册](docs/README.md) · [图解指南](docs/getting-started.pdf) · [项目演示](docs/demo.md) | 账号、跨库检索、追问、引用与文档管理 |
| [系统架构](docs/architecture.md) · [问答设计](docs/rag.md) | 七个服务的分工、索引发布、记忆与证据处理 |
| [故障处理](docs/reliability.md) · [能力与实测](docs/validation.md) | 限流、熔断、费用预算、恢复样本与未达项 |
| [部署与恢复](docs/deployment.md) · [配置样例](.env.example) | 手动部署、模型接入、备份、升级与恢复 |
| [本地开发](docs/development.md) · [环境与依赖](docs/environment.md) | 前后端热重载、依赖清单和测试命令 |
| [前端](frontend/src/) · [后端](backend/README.md) · [部署文件](deploy/) | Vue 与 TypeScript 页面、FastAPI 接口、后台任务和 Docker 镜像 |
| [检索与问答评测](backend/evaluation/README.md) | 评测协议、公开示例与零费用演练 |

知据独立开发，模块职责划分参考了 [Langchain-Chatchat](https://github.com/chatchat-space/Langchain-Chatchat)。[参考版本与实现归属](docs/architecture.md#参考实现与归属)
