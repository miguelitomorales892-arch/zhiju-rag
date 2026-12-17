# 知据（ZhiJu RAG）

面向技术文档与项目知识的 RAG 应用，采用 Vue 3、FastAPI 和 LangChain。

## 在自己的电脑上启动

克隆仓库或完整解压源码包。每台电脑独立保存账号、文档和索引。首次启动需要联网下载镜像和依赖，无需在宿主机安装 Python 或 Node.js。

| 系统 | 准备 | 启动 |
| --- | --- | --- |
| Windows x64 | 启动 Docker Desktop，使用 Linux 容器 | 双击根目录的 `启动知据.bat` |
| Linux x86-64 | 启动 Docker Engine，安装 Compose 插件 | 在根目录执行 `./start.sh`，若无执行权限用 `bash start.sh` |

1. 启动向导自动生成存储凭据。按提示填写自己的回答模型和向量服务配置。没有密钥时，在第一个密钥提示处直接回车可以先体验界面。后续按[模型配置](docs/deployment.md#3-接入模型)补齐 `.env` 并再次启动。
2. 等待构建和迁移完成，在终端创建首位管理员。浏览器打开后用刚设置的账号登录。默认地址为 [http://127.0.0.1:8080/](http://127.0.0.1:8080/)，仅限本机访问。
3. 模型配置齐全后，在「文档管理」新建知识库，上传[星桥网关示例](docs/examples/星桥网关运维手册.md)，进入「上传与审批」点「批准并入库」。发布后试问「HTTP 503 最多重试几次？」。入库和问答会向所配置的模型服务发送相关资料，可能收费。

再次运行同一启动文件即可。请保留私有 `.env` 和数据目录，分享时使用干净的源码包。

[新手使用与部署指南（PDF）](docs/getting-started.pdf) · [手动部署、升级与恢复](docs/deployment.md) · [可选的团队访问](docs/deployment.md#让其他人访问)

## 当前交付范围

第一次使用时，在登录页点「注册账号」，填写用户名和密码后点「注册并登录」。新账号直接进入工作区。普通成员可以读取所有开放知识库的已发布内容。新部署仍需先初始化首个管理员。

登录状态在会话有效期内自动保留，默认 8 小时。共用设备用完请退出。点击右上角「个人中心」可查看账号和角色、修改密码。忘记密码时请联系管理员重置。改密或重置后，该账号在所有设备上都需重新登录。

登录后默认进入「知识问答」。在桌面左侧或手机顶部选择知识库，切换以下三个页面时保留当前知识库、问题草稿和检索结果。

- **知识问答**　输入问题后点击发送，或按 Ctrl + Enter 或 ⌘ + Enter，普通回车换行。页面显示检索和生成进度、用时与流式正文。停止生成或遇到临时故障后可编辑原问题再发送。
- **资料检索**　直接查找原文片段，无需调用回答模型。筛选条件也用于下一次依据问答。可将检索词带回问答输入框，确认后再发送。
- **文档管理**　预览已发布文档、上传资料和查看处理进度。管理员还可新建知识库、导入网页、审批上传和管理版本。

点击回答中的引用或检索结果可查看原文，命中行会高亮。桌面上可并排核对，窄屏上可用「返回引用处」回到之前的位置。遇到临时网络错误时，可单独重试读取原文。

展开回答下方的「请求信息」，可查看请求 ID 和浏览器从提交问题到收到首段非空正文的用时。此时间只在当前页面显示。遇到问题时，可用「反馈这次回答」注明想完成的任务和卡住的步骤。管理员可在「管理与运行」的「回答反馈」查看意见和关联运行信息。请勿在意见中填写密钥或私人资料。

当前提供登录/退出、公共知识库、TXT、Markdown、PDF、DOCX 和 HTML 上传审批、后台解析、向量／关键词／混合检索，以及带来源引用的单轮和多轮流式问答。Vue 页面可完成建库、上传、审批、索引、独立检索、筛选、可选重排与相邻上下文扩展、提问、停止生成及点击引用查看原文；管理员可查看候选排名和最终入模证据。上下文支持去重、来源多样性和 token 预算。回答模型使用独立 DeepSeek 配置，向量化和重排各有独立配置；默认保留纯向量并关闭重排、扩展，关键词和混合检索需要重建旧索引。知识问答默认支持多轮，发送首个问题时自动保存对话。点击左侧「历史对话」中的标题可继续追问，点击「新对话」可换个话题。只想问一次时，开启右上角的「临时问答」，问题和回答不会加入历史对话。个人记忆按账号管理，自动提取默认开启。比较和摘要可以选择当前或保留的历史文档版本。

生命周期支持索引取消、保留历史来源、安全回退和删除清理重试。管理员可在「文档管理」的「版本与任务」中管理索引版本。更新后旧引用仍对应当时原文，删除后所有版本立即停止公开读取。后台租约和墓碑处理重启恢复及迟到写入，迁移与保留策略见[后端说明](backend/README.md#生命周期历史来源与恢复)。

首批账号与公共知识库 ORM 定义在 [db/models.py](backend/src/zhiju/db/models.py)，连接管理在 [db/session.py](backend/src/zhiju/db/session.py)。Alembic 迁移需手动执行，命令及验证边界见[后端说明](backend/README.md#数据库迁移)。应用启动不会自动建表。迁移完成后可在本地终端[初始化第一个管理员](backend/README.md#初始化第一个管理员)，登录与权限接口见后端说明。

## 本地运行

以下为需要热重载时的开发模式。整套容器已经启动时可跳过本节。

后端使用已准备好的 Python 环境，从 `backend/src` 执行：

```powershell
python -m zhiju --env-file "../../.env"
```

启动前在根 `.env` 填写 `POSTGRES_DB`、`POSTGRES_USER`、`POSTGRES_PASSWORD`，主机和端口默认 `127.0.0.1:5432`。后端使用既有声明中的 SQLAlchemy 2.1.6 与 psycopg[binary] 3.3.6。配置中的密码按原值传给驱动，字段缺失、空密码或非法端口会阻止启动；不要把真实配置打印或提交。

启动命令将 `.env` 的绝对路径通过进程变量 `ZHIJU_ENV_FILE` 传给应用工厂，热重载子进程仍读取该文件，进程中的同名配置变量优先。请使用上述入口，不再使用旧的 `zhiju.main:app`。修改 `.env` 后手动重启后端。

访问 `http://127.0.0.1:8000/health` 检查 API 存活；访问 `/health/database` 执行只读 `SELECT 1`，成功返回 `{"status":"ok","database":"ok"}`，数据库错误返回 HTTP 503 和 `{"detail":"数据库暂不可用"}`。若 API_PORT 改过，使用对应端口。接口不返回数据库账号、密码或原始驱动异常。

每个应用进程管理一个 SQLAlchemy 连接池，连接在首次查询时建立，应用退出时释放。同步数据库路由由 FastAPI 在线程池中执行；连接、连接池等待及数据库语句各设置 5 秒超时（不是整个 HTTP 请求总超时）。数据库离线时 `/health` 仍可响应。服务启动不自动建表或运行迁移，表结构通过显式 Alembic 命令管理。

前端需要 Node 24.22.1 与 pnpm 11.25.0，从 `frontend` 执行：

```powershell
pnpm install --frozen-lockfile
pnpm dev
```

默认打开 http://127.0.0.1:5173。根 `.env` 中的 `API_HOST`、`API_PORT` 决定开发代理目标，`FRONTEND_PORT` 决定页面端口，`FRONTEND_API_BASE_PATH` 决定浏览器的请求前缀（默认 `/api`）。例如 `/api/health` 转发到后端 `/health`。前端仅监听本机地址，端口占用时直接报错；修改这些配置后重启对应服务。

浏览器只获得公开的 API 路径，真实 `.env` 不会整体注入页面。该页面仅检查 API 是否可响应，不代表数据库、检索或模型服务就绪。后端停止时页面显示失败，可以在启动后点击重试。

验证命令：前端目录执行 `pnpm test`、`pnpm typecheck`、`pnpm build`；后端 `backend/src` 目录执行 `python -m pytest ../tests -v`。`pnpm preview` 仅用于预览构建产物，不包含开发代理；生产部署需另行配置同源 API 反向代理。

统一入口：**[全项目依赖总清单与环境准备](docs/environment.md)**。开头的总表覆盖开发工具、前后端、后台任务、数据库/队列/检索、容器、模型/OCR、配置数据及测试交付，列出版本、声明位置与启用阶段；后续各节提供具体说明。各生态的安装文件按用途分别维护。

## 本机 PostgreSQL

先启动 Docker Desktop，确认使用 Linux 容器。在根 `.env` 填写并保存 `POSTGRES_PASSWORD`；含 `$` 或 `#` 等字符的密码建议用单引号包围，避免 env 插值或注释解析。不要覆盖已有 `.env`。从本仓库根目录（`app/`）执行，CMD 和 PowerShell 均可：

```text
docker compose --env-file deploy/images.env --env-file .env up -d --wait postgres
docker compose --env-file deploy/images.env --env-file .env ps
```

`deploy/images.env` 提供固定镜像标签与摘要，`.env` 提供数据库名称、用户、密码、宿主端口和数据根目录。终端中已有的同名环境变量优先于 env 文件；应避免遗留变量覆盖本机配置。Compose 仅向容器传入三个数据库初始化变量，不传入模型密钥等无关配置。

服务只映射 `127.0.0.1:POSTGRES_PORT`，默认端口为 5432。`DATA_ROOT` 按本仓库根目录解析；默认数据库文件保存在仓库外 `../.local/development/postgres/`，绑定到 PostgreSQL 18 的 `/var/lib/postgresql`。首次启动会创建数据目录并初始化数据库；若 Windows 文件共享或权限导致初始化失败，先检查日志，不删除数据目录。

`ps` 显示 `healthy` 表示数据库接受连接，不等于已验证密码登录或业务接口。初始化账号由 `POSTGRES_USER` 指定，具有数据库超级用户权限，仅作为本机开发初始化账号；生产部署需独立配置与权限设计。初始化变量仅在数据目录为空时生效，之后修改 `.env` 的密码不会自动修改已有数据库密码。

查看日志或停止服务：

```text
docker compose --env-file deploy/images.env --env-file .env logs --tail 60 postgres
docker compose --env-file deploy/images.env --env-file .env stop postgres
```

停止或重建容器会保留绑定目录中的数据；不要删除该目录来排错。此配置只用于本机开发，测试与生产必须使用独立数据位置和凭据。

## 自动检查

[GitHub Actions 配置](.github/workflows/backend-ci.yml) 在推送、拉取请求或手动触发时检查后端。运行环境为 Windows x64 / Python 3.14.9，依次执行依赖一致性检查、Ruff 规范与格式检查、mypy 和 pytest。

工作流用根 requirements-dev.txt 约束版本，为当前 API、数据库、认证、检索与 DeepSeek 适配及检查工具生成临时安装清单，再校验哈希并安装；不会安装整套未来功能依赖。临时清单不写入仓库，自动测试使用虚构配置、独立内存 SQLite、离线 PostgreSQL DDL 与模拟连接故障，不需要本机 .env、模型密钥或运行中的 PostgreSQL。迁移代码纳入 Ruff/mypy；真实 PostgreSQL 集成测试仅在显式指定独立测试配置时运行，默认跳过。

本地 Ruff 和 mypy 从 backend 目录运行，pytest 从 backend/src 目录运行，以保持源码路径解析与 CI 一致。云端执行结果以仓库 Actions 页面为准。

[前端工作流](.github/workflows/frontend-ci.yml) 在相同事件下使用 Windows x64 检查前端。Node 版本读取 frontend/.node-version，pnpm 版本读取 frontend/package.json 的 packageManager 字段；在 frontend 目录执行 pnpm install --frozen-lockfile、pnpm typecheck、pnpm test 和 pnpm build。安装严格遵守锁文件，测试模拟 API 响应，不需要启动后端或提供实际 .env；生产构建不会自动发布网站。Linux 服务及真实端到端联调不属于这两个工作流的检查范围。

## 根目录配置与安装入口

| 文件 | 用途 |
| --- | --- |
| `.env` | 本机全项目开发配置，不提交；初始内容来自样例，密码与模型配置待填写 |
| [.env.example](.env.example) | 可提交的全项目配置样例，说明各字段用途 |
| [environment.yml](environment.yml) | Miniconda 的 Python 解释器与 pip 声明 |
| [requirements.txt](requirements.txt) | Windows API 的 Python 安装入口 |
| [requirements-dev.txt](requirements-dev.txt) | Windows API 加开发工具的完整方案，当前暂不全量安装 |
| [requirements-linux.txt](requirements-linux.txt) | Linux API 安装入口 |
| [requirements-worker.txt](requirements-worker.txt) | Linux API 加 Celery 安装入口 |
| [requirements-documents.txt](requirements-documents.txt) | Linux worker 加文档/OCR 的安装入口 |
| [.gitignore](.gitignore)、[.dockerignore](.dockerignore) | 排除真实配置、安装目录和运行产物，保留样例与依赖锁文件 |

五份完整 requirements 锁文件统一存放在本根目录，backend/ 不保留同名文件或引用层。Python 依赖声明仍在 backend/pyproject.toml；重新生成时直接输出到根目录。安装命令启用哈希校验和仅二进制包安装。各清单是完整的不同用途环境，选择一份，不把 Linux 文档依赖安装到 Windows。前端仍使用 frontend/package.json 与 pnpm-lock.yaml，镜像使用 deploy/images.env。

开发按功能增量推进，只安装当步需要的依赖。Python 整套 requirements 仍是完整选型准备结果，当前不要全量安装。前端声明与锁文件覆盖业务页面、安全 Markdown 渲染及验证所需依赖，可执行上述 frozen 安装；路由、状态管理、组件库与文档预览等依赖在功能需要时再加入。

首次准备环境时先核验已有 Conda 环境，不重复创建。首次克隆仓库可将 .env.example 复制为 .env，已有文件不要覆盖。后端已接入基础、登录会话、数据库、文件与上传限制配置；Compose 提供 PostgreSQL、Redis、Linux worker/scheduler 及可选 Qdrant。未启用功能的模型字段仍为后续契约，配置文件有值不代表业务已经接通。

上传与审批接口、任务状态及启动命令见 [后端说明](backend/README.md#文档上传审批与后台解析)。Qdrant 基础服务先在 `.env` 填写 `QDRANT_API_KEY`，再执行 `docker compose --env-file deploy/images.env --env-file .env --profile search up -d qdrant`；只映射本机 REST 端口，默认 6333，持久化到 `DATA_ROOT/qdrant/`。缺少密钥时服务拒绝启动。此服务就绪不代表已建立业务向量索引。

| 目录 | 内容 |
| --- | --- |
| `frontend/` | Vue 知识库与问答页面、API 请求、开发代理、组件测试与构建配置 |
| `backend/` | Python 应用、路由、配置、启动入口、测试与依赖声明 |
| `deploy/` | 服务和构建镜像的固定版本与摘要；运行配置随功能加入 |
| `docs/` | 面向使用者的环境、安装与后续运行说明 |

## 开发方式

Windows 本地开发前端与 API；后台任务、PostgreSQL、Redis、Qdrant 使用 Linux 容器。前端由 Node/pnpm 管理，后端由 Conda/Python 管理；数据库服务端和模型服务不由 requirements 安装。

项目独立建设，参考 [Langchain-Chatchat](https://github.com/chatchat-space/Langchain-Chatchat) 的模块职责与实现思路。目前尚未复制其业务代码；实际复用时保留适用的许可、版权与来源说明。

原生文本格式支持 PDF、DOCX 和 HTML，页码、段落、锚点随引用保留。含 OCR 的新上传会暂停等待管理员核对，质量复核通过后才继续入库。复杂表格和正文外对象的限制见[后端使用说明](backend/README.md#原生-pdf--docx--html)。
