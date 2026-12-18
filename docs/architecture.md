# 系统架构与技术选型

[项目首页](../README.md) · [检索与问答](rag.md) · [故障处理](reliability.md) · [部署与恢复](deployment.md) · [验证结果](validation.md)

知据面向共享技术文档和项目手册。设计中最重要的一条约束是，**每条答案都应该能回到当时有权读取的那一版原文**。以更新一份网关手册为例，发布前的提问仍应查到旧手册，发布后新问题应使用新版，旧对话里的引用则要能解释当时为什么那样回答。

## 单机部署拓扑

[Compose](../compose.yaml) 的 `app` 配置启动七个服务。浏览器访问同一个 Web 入口。上传与建索引可以后台执行，流式问答由 API 在当前请求内完成。

[![本地 Compose 部署拓扑，在线问答与后台入库共享存储，模型端点单独配置](assets/deployment.svg)](assets/deployment.svg)

<details>
<summary>按服务名查看具体连接与数据流向</summary>

```mermaid
flowchart TB
    Browser["浏览器 · Vue 3"] --> Web["web · Nginx"]
    Web -->|"/api/ · HTTP 与 SSE"| API["api · FastAPI"]
    Beat["scheduler · Celery Beat"] -->|周期任务| Redis[("redis · 消息队列")]
    Redis -->|消费任务| Worker["worker · Celery"]
    Worker -->|分发任务 ID| Redis
    API --> PG[("postgres · 业务数据")]
    Worker --> PG
    API --> Files["共享目录 · 上传原件"]
    Worker --> Files
    API -->|检索| Q[("qdrant · 向量与全文")]
    Worker -->|写入与清理| Q
    API -.->|回答、向量、可选重排| Models["配置的模型服务"]
    Worker -.->|文档向量| Models
```

</details>

图中共享目录由宿主机挂载。模型服务由部署者配置，虚线表示资料可能离开本机的调用。启用网页导入后，API 还会访问允许列表中的目标站点。

| 层次 | 实际使用 | 选择理由与代码 |
| --- | --- | --- |
| 交互 | Vue 3、TypeScript、Vite、Markdown-it | [界面](../frontend/src/App.vue)让检索和问答共享范围，保留各自输入。通过 [fetch 读取 SSE 帧](../frontend/src/api/chat.ts)支持 POST、取消和逐段回答。 |
| 入口 | Nginx、FastAPI、Uvicorn、Pydantic | [Nginx](../deploy/nginx.conf)托管静态资源并关闭代理响应缓冲。[API 路由](../backend/src/zhiju/api/routes/)校验输入，统一取得身份，按请求绑定有效配置。 |
| 业务状态 | PostgreSQL 18、SQLAlchemy、psycopg、Alembic | 账号、会话、审批、发布版本和审计有事务关系。[模型](../backend/src/zhiju/db/models.py)描述约束，[迁移](../backend/migrations/versions/)管理变更。 |
| 检索 | Qdrant 1.20、应用侧分词和排序融合 | 同一集合维护稠密向量和可打分的全文字段。两路共享代次过滤，返回的片段 ID 用于取回[权威正文与定位](../backend/src/zhiju/knowledge_base/retrieval.py)。 |
| 后台处理 | Celery 5、Redis 8、Linux worker | 解析、嵌入和清理不占用上传请求。队列只派发任务，进度和可重试状态由数据库保存。[任务入口](../backend/src/zhiju/tasks/worker.py) |
| 文档 | markdown-it-py、pypdf、python-docx、HTML 解析器 | [原生解析](../backend/src/zhiju/file_rag/format_parsers.py)保留位置和结构。可选 [RapidOCR](../backend/src/zhiju/file_rag/ocr.py) 使用 PDFium 与 ONNX Runtime，模型由部署者提供。 |
| 问答与规划 | LangChain Core、ChatDeepSeek | [上下文服务](../backend/src/zhiju/chat/context.py)构建消息，[模型网关](../backend/src/zhiju/model_gateway/chat.py)流式调用 DeepSeek。深入检索的规划请求也使用这一接口。 |
| 检索 Agent | 知据的只读检索循环 | [问答服务](../backend/src/zhiju/chat/service.py)把授权检索和规划函数传给[检索循环](../backend/src/zhiju/chat/deep.py)。模型可建议补查词，应用控制范围、轮次、预算和停止条件。[查看具体示例](rag.md#检索-agent-如何决定是否补查) |
| 向量与重排 | HTTPX | [嵌入服务](../backend/src/zhiju/model_gateway/embeddings.py)为文档和问题生成向量。[可选重排](../backend/src/zhiju/model_gateway/rerank.py)对候选片段重新排序。两者与回答模型分别配置。 |

精确版本见 [基础镜像](../deploy/images.env)、[Python 声明](../backend/pyproject.toml) 和 [前端清单](../frontend/package.json)。Docling、PyTorch 属于可选完整文档环境，Ragas 使用独立评测环境。普通安装按 [Web](../deploy/web.Dockerfile)、[API](../deploy/api.Dockerfile) 和 [worker](../deploy/worker.Dockerfile) 镜像构建，依赖分工见[环境说明](environment.md)。

## 一份手册怎样发布

[![从上传到发布，以及提问时怎样查到带编号的证据](assets/pipeline.svg)](assets/pipeline.svg)

下面介绍各组件如何协作。如果想跟着一段真实原文查看中间结果，可以先读[星桥手册的 RAG 流程](rag.md)，从切分出的 4 段原文，一直看到追问时的检索词、证据编号和模型输入。

同名文件可以属于不同的知识库。即使在同一个库里，上传原件、用户看到的逻辑文档、可供检索的一次索引构建，也各有独立标识。

| 对象 | 记录什么 | 它回答的问题 |
| --- | --- | --- |
| `DocumentUpload` | 原件摘要、提交人、审批、提取文本及质量报告 | 这份资料是否被批准，是否需要复核？ |
| `Document` | 所属库、名称、状态、`current_generation_id` | 这份文档当前对新问题公开哪一版？ |
| `IndexGeneration` | 原件、产品版本、向量空间、切分规则、任务状态与租约 | 用哪份资料和配置构建，是否已经完成？ |
| `DocumentChunk` | 代次内序号、原文、标题路径、行号和字符偏移 | 这条证据在原文的什么位置？ |

1. **接收和审批。** [上传服务](../backend/src/zhiju/knowledge_base/documents.py)按库识别重复内容，[原件](../backend/src/zhiju/file_rag/storage.py)按 UUID 保存。普通成员可以提交，管理员选择新建文档或指定同库更新目标，并确认产品版本。批准后保存入库意图。
2. **解析和复核。** Beat 每 5 秒发出调度任务。worker 从数据库领取待处理项，核对原件摘要并[解析](../backend/src/zhiju/file_rag/parsing.py)。`needs_review` 等待管理员检查识别结果，`parsed` 表示已有提取文本。新批准的文件满足条件后自动排队建索引，网页快照和另外发起的 PDF 重解析由管理员手动发布。
3. **构建候选版本。** [切分器](../backend/src/zhiju/file_rag/splitting.py)默认上限 1,000 字符、重叠 100 字符，保留原文位置。worker 分批请求嵌入，按代次 ID 与片段序号生成稳定的点 ID。一批写入同时携带向量和[规范化后的检索词项](../backend/src/zhiju/file_rag/vector_store.py)。索引中的词项也可能包含敏感内容，应与原文一同保护。
4. **切换发布版本。** [发布逻辑](../backend/src/zhiju/knowledge_base/indexing.py)先确认向量和全文点数都与片段数相符，再在 PostgreSQL 事务中复核权限、任务状态和租约，写入片段，将旧代次标为 `retired`，更新当前指针并将新代次标为 `published`。

### 为什么更新失败后旧手册仍能查到

[![候选索引在校验通过前不参与检索，切换成功后历史引用仍按原代次读取](assets/publication.svg)](assets/publication.svg)

PostgreSQL 与 Qdrant 独立提交。检索先从数据库取得可见的已发布代次，再用这些 ID 过滤向量和全文检索。即使新向量只写了一半，普通检索也不会使用这批候选点。每份文档同时最多有一个排队中或构建中的候选代次。租约失效后迟到的任务无法切换发布指针。

| 情况 | 新问题 | 以前的引用 |
| --- | --- | --- |
| 新版正在建索引，或更新失败 | 仍读上次成功发布的版本。首次入库失败时没有可检索版本 | 仍按原代次读取 |
| 新版发布成功 | 使用新版 | 原代次保留时可读，界面标明历史版本 |
| 管理员[回退](../backend/src/zhiju/knowledge_base/index_lifecycle.py) | 重新使用与当前配置兼容、原件和双路索引完整的旧代次 | 仍按各自的代次读取 |
| 文档[删除](../backend/src/zhiju/knowledge_base/index_cleanup.py)或库归档 | 立即从可查询范围排除 | 再次打开时复核状态，失效来源无法读取。删除的物理清理可以稍后完成 |

显式选择代次的比较与摘要可以使用仍允许访问的历史版本。更换嵌入地址、模型、维度或预处理版本会改变向量空间签名，需要重建对应索引。轮换密钥或只改回答模型不会改变该签名。

## 权限和数据边界

- **身份。** 网页通过 HttpOnly 会话 Cookie 登录，脚本可用 Bearer 令牌。[认证依赖](../backend/src/zhiju/api/dependencies.py)逐次解析会话并核对账号和角色。数据库保存令牌摘要。注销撤销当前会话，改密、重置密码或停用账号会撤销该账号的全部会话。
- **共享范围。** 自助注册后即可成为普通成员，读取所有开放库的已发布资料。跨库勾选决定此次查询范围，不提供逐库成员授权。只应向允许注册和阅读这些资料的人开放入口，详见[团队访问](deployment.md#让其他人访问)。
- **个人数据。** [对话和记忆](../backend/src/zhiju/chat/private_store.py)按账号隔离。历史来源仍要通过可见性检查。管理员可查看用户主动提交的意见、运行信息和[管理审计](../backend/src/zhiju/db/audit.py)，该角色不提供浏览他人私人对话的入口。
- **外部调用。** 建索引会发出片段，语义检索会发出查询，重排会发出查询与候选片段，生成回答可能包含问题、相关历史、记忆和证据。临时问答也会调用所配置的服务。需要只查本机已有索引时，使用关键词检索并关闭重排。

## 从代码追踪一次操作

| 想追踪的操作 | 从这里开始 | 继续阅读 |
| --- | --- | --- |
| 普通成员上传，管理员批准 | [文档管理](../frontend/src/components/KnowledgePanel.vue) → [路由](../backend/src/zhiju/api/routes/documents.py) | [派发](../backend/src/zhiju/tasks/worker.py) → [发布](../backend/src/zhiju/knowledge_base/indexing.py) |
| 同时查两个项目，继续追问 | [范围选择与恢复](../frontend/src/App.vue) → [问答路由](../backend/src/zhiju/api/routes/chat.py) | [轮次与范围](../backend/src/zhiju/chat/turns.py) → [检索与证据设计](rag.md) |
| 深入检索时为什么又查了一次 | [首轮证据与模型决策](../backend/src/zhiju/chat/deep_planner.py) → [补查与停止条件](../backend/src/zhiju/chat/deep.py) | [深入检索记录](../frontend/src/components/DeepSearchTrace.vue) → [分支测试](../backend/tests/test_deep.py) |
| 点击引用回到原文 | [引用解析](../frontend/src/api/markdown.ts) → [原文面板](../frontend/src/components/SourcePanel.vue) | [按文档和代次读取来源](../backend/src/zhiju/api/routes/indexing.py) |
| 机器迁移或数据恢复 | [备份实现](../backend/src/zhiju/cli/backup.py) | [备份范围与隔离恢复步骤](deployment.md#备份) |

## 参考实现与归属

知据独立组织代码。设计时对照了 [Langchain-Chatchat 的参考快照](https://github.com/chatchat-space/Langchain-Chatchat/tree/49165d6af4438aa7e8a1f71ce276db55f4405151)中的知识库职责划分、关键词与向量检索、流式问答和本地检索工具。上游该快照的 [LICENSE](https://github.com/chatchat-space/Langchain-Chatchat/blob/49165d6af4438aa7e8a1f71ce276db55f4405151/LICENSE) 为 Apache-2.0，[项目元数据](https://github.com/chatchat-space/Langchain-Chatchat/blob/49165d6af4438aa7e8a1f71ce276db55f4405151/pyproject.toml) 标为 MIT。这两处记录描述的是上游快照。

上文链接到知据自身的审批发布、任务租约、代次隔离、引用回查和前端交互实现。框架和服务分别由各自项目提供。评测语料和软件依赖的来源分别见[评测说明](../backend/evaluation/README.md#7-产品题集与新增指标入口)与[依赖清单](environment.md#源码与依赖入口)。
