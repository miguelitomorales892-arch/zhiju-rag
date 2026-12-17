# 环境与依赖

[使用手册](README.md) · [一键本地启动](deployment.md#一键本地启动) · [技术选型](architecture.md) · [配置与超时](reliability.md#超时与配置生效) · [本地开发](development.md) · [后端接口](../backend/README.md)

## 先选运行方式

| 目标 | 在宿主机准备 | 下一步 |
| --- | --- | --- |
| 使用完整应用 | x86-64 电脑、支持 Linux 容器的 Docker、Compose v2.20.2+ | [Windows 与 Linux 启动入口](deployment.md#一键本地启动) |
| 开发前端 | Node.js 24.22.1、pnpm 11.25.0 和可用的 API | [运行 Vue 与 Vite](development.md#运行前后端) |
| 开发后端 | Windows x64、标准 GIL 版 CPython 3.14.9、Linux 配套容器 | [准备环境](development.md#准备环境) |
| 运行评测 | 与业务隔离的 Python 环境，Ragas 使用独立锁文件 | [零费用上手](../backend/evaluation/README.md#零费用上手) |

整套容器启动时会构建前端、API 和后台任务镜像。普通用户只需准备第一行，无需手动安装下面的依赖清单。

## 源码与依赖入口

| 文件 | 用途 |
| --- | --- |
| [`.env.example`](../.env.example) | 服务配置模板。启动向导据此生成私有 `.env`。 |
| [`compose.yaml`](../compose.yaml) · [`deploy/images.env`](../deploy/images.env) | 七个服务的编排、挂载和固定到摘要的 Linux amd64 基础镜像。 |
| [`environment.yml`](../environment.yml) | Conda 的解释器和 pip，业务依赖另行安装。 |
| [`backend/pyproject.toml`](../backend/pyproject.toml) | Python 直接依赖、可选依赖组、打包和检查配置。 |
| [`requirements.txt`](../requirements.txt) | Windows API 默认安装入口，含间接依赖和 SHA-256。 |
| [`requirements/`](../requirements/) | Windows 开发、Linux API、后台任务、完整文档环境和独立评测五份专用清单。 |
| [`deploy/worker-runtime-requirements.txt`](../deploy/worker-runtime-requirements.txt) | 工作进程镜像实际安装的依赖子集，含 OCR 运行库。 |
| [`frontend/package.json`](../frontend/package.json) · [`pnpm-lock.yaml`](../frontend/pnpm-lock.yaml) | 前端运行库、工具链与精确依赖树。 |

### Python

默认 API 使用 FastAPI、Uvicorn、Pydantic Settings、SQLAlchemy、psycopg、Alembic 和 Qdrant 客户端。解析器包含 Markdown、PDF、DOCX 和 HTML 支持。后台任务通过 Celery 和 Redis 调度。

**LangChain 与模型接入**　[应用依赖](../backend/pyproject.toml)固定 `langchain==1.4.7`。问答和深入检索规划直接使用 `langchain-core==1.7.0` 的消息类型与 `langchain-deepseek==1.1.1` 的 `ChatDeepSeek`。[检索 Agent](rag.md#检索-agent-如何决定是否补查)在 API 进程内运行，复用回答模型配置。向量服务和可选重排服务[单独配置](#模型与可选功能)。

| 按用途选择一份清单 | 运行范围 |
| --- | --- |
| [requirements.txt](../requirements.txt) | Windows API |
| [requirements/dev.txt](../requirements/dev.txt) | Windows API、pytest、Ruff、mypy 和构建工具 |
| [requirements/linux.txt](../requirements/linux.txt) | Linux API 镜像 |
| [requirements/worker.txt](../requirements/worker.txt) | Linux 后台任务，包含 Celery 和 Redis 客户端 |
| [requirements/documents.txt](../requirements/documents.txt) | 完整 Linux 文档环境，包含 Docling 和 CPU 版 PyTorch |
| [requirements/evaluation.txt](../requirements/evaluation.txt) | Windows 独立 Ragas 评测环境 |

在仓库根目录、已激活的对应 Python 环境里安装。例如为 Windows 开发环境执行以下命令。

```powershell
python -m pip install --require-hashes --only-binary=:all: -r requirements/dev.txt
```

运行包含后台调度的测试还需要 Celery。可参考[后端 CI](../.github/workflows/backend-ci.yml)在开发与后台任务清单约束下解析当前检查所需的 Windows 依赖。Linux 专用清单按 glibc 2.28 基线解析，完整文档环境中的 PyTorch wheel 限定为 Linux x86-64。

更新 Python 依赖时修改声明，再按[锁文件生成命令](../backend/README.md#重新生成)用 uv 解析对应平台。镜像使用的工作进程子集另见[后台解析](../backend/README.md#文档上传审批与后台解析)。评测环境独立维护，安装和更新命令见 [Ragas 说明](../backend/README.md#ragas-官方证据支持评分独立环境)。

### 前端

[Node 版本](../frontend/.node-version)和 [pnpm 工作区配置](../frontend/pnpm-workspace.yaml)约束开发环境。Vue 负责页面，TypeScript 和 Vite 负责类型检查与构建，Markdown-it 负责回答展示，Vitest 与 Vue Test Utils 负责组件测试。请求使用浏览器的 fetch 与 AbortController。

在 `frontend/` 执行 `pnpm install --frozen-lockfile`。需要更新依赖时先修改 `package.json`，再运行下面的命令，检查锁文件差异并执行[前端检查](development.md#运行检查)。

```powershell
pnpm install --lockfile-only --ignore-scripts --strict-peer-dependencies
pnpm audit --json
```

## 容器与数据

`app` 配置组包含以下服务。浏览器通过 Web 服务的同源 `/api/` 访问 API，默认宿主端口只绑定回环地址。

| 服务 | 基础镜像 | 默认宿主端口 | 用途与持久化位置 |
| --- | --- | --- | --- |
| `web` | Node 24.22.1 构建，Nginx 1.30.6 运行 | 8080 | 页面、API 反向代理和流式响应 |
| `api` | Python 3.14.9 | 不单独映射 | 账号、上传、检索和问答，与 worker 共享原件 |
| `worker`、`scheduler` | Python 3.14.9 | 不映射 | 后台解析、索引、清理与周期任务 |
| `postgres` | PostgreSQL 18.6 | 5432 | 账号、权限、文档、会话与配置版本，`DATA_ROOT/postgres` |
| `redis` | Redis 8.10.2 | 6379 | 任务队列，`DATA_ROOT/redis` |
| `qdrant` | Qdrant 1.20.0 | 6333 | 向量索引，`DATA_ROOT/qdrant` |

`DATA_ROOT` 默认相对仓库根目录解析为 `../.local/development`。API 与工作进程共用 `DATA_ROOT/files`，通过相对文件键访问原件。PostgreSQL 18 的容器挂载根目录为 `/var/lib/postgresql`，Redis 为 `/data`，Qdrant 为 `/qdrant/storage`。

开发、测试和生产分别使用自己的凭据和可写数据。要移动已有实例，请先[备份和恢复](deployment.md#备份)。修改基础镜像标签时需同步核对摘要和平台，避免把私有配置、模型权重或运行目录放进构建上下文。

## 模型与可选功能

| 能力 | 需要准备的配置 | 说明 |
| --- | --- | --- |
| 回答 | `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY` | DeepSeek 接口，生成时发送问题、相关上下文和资料。 |
| 向量 | `EMBEDDING_*` | 独立 HTTPS 接口、模型、密钥和维度。用于入库、语义和混合检索。 |
| 重排 | `RERANK_*` | 默认关闭。启用后会向重排服务发送查询和候选片段。 |
| 上下文计算 | `CONTEXT_TOKENIZER_PATH` | 可选只读 tokenizer 文件，留空时保守估算用量。 |
| [扫描 PDF](../backend/README.md#扫描-pdf-与质量复核) | `OCR_ENABLED`、`OCR_MODELS_HOST_PATH` | 使用 RapidOCR、ONNX Runtime 和 PDFium。模型目录只读挂载，识别后需人工复核。 |
| [网页导入](../backend/README.md#受控网页导入) | `URL_ALLOWED_HOSTS` 与抓取限制 | 默认不放行站点。API 获取授权网页，worker 处理确认后的快照。 |

模型配置示例见[接入模型](deployment.md#3-接入模型)。模型端点和密钥由部署环境提供。管理页保存的模型名和运行参数优先于环境中的同名选项，可通过[配置历史](../backend/README.md#管理模型配置与反馈)回退。更换向量模型、地址或维度后需要重建相关索引。

服务就绪检查不调用模型。管理员主动测试连接时会发送公开短句，可能计费。浏览器只接收公开的 API 路径，私有配置由根目录的 `.gitignore` 与 `.dockerignore` 排除。
