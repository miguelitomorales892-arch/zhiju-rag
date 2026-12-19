# 知据后端 · 接口与依赖

[本地开发](../docs/development.md) · [一键启动](../docs/deployment.md) · [数据库迁移](#数据库迁移) · [账号与权限](#登录会话与公共知识库-api) · [文档入库](#文档上传审批与后台解析) · [检索](#文本向量索引与独立检索) · [问答](#流式问答与网页) · [评测](evaluation/README.md)

[系统架构与索引发布](../docs/architecture.md) · [检索与证据选择](../docs/rag.md) · [并发、熔断与故障处理](../docs/reliability.md) · [测试结果与边界](../docs/validation.md)

## 选择安装清单

后端使用 **CPython 3.14.9，标准 GIL 版，x86_64**。通过 Docker 启动整套服务时，镜像构建会自动安装所需依赖。直接在宿主机开发时，按用途选择下表的一份完整清单。所有路径相对仓库根目录。

| 文件 | 适用环境 | 包含内容 |
| --- | --- | --- |
| [requirements.txt](../requirements.txt) | Windows API | FastAPI、LangChain、存储和模型客户端、认证、文档处理 |
| [requirements/dev.txt](../requirements/dev.txt) | Windows 开发 | API 依赖和 Ruff、mypy、pytest、构建工具 |
| [requirements/linux.txt](../requirements/linux.txt) | Linux API | API 容器构建所用的 Linux 依赖 |
| [requirements/worker.txt](../requirements/worker.txt) | Linux 后台任务 | Linux API 依赖和 Celery、Redis 客户端 |
| [requirements/documents.txt](../requirements/documents.txt) | Linux 完整文档处理环境 | worker 依赖和 Docling、RapidOCR、ONNX Runtime、CPU 版 PyTorch |
| [requirements/evaluation.txt](../requirements/evaluation.txt) | Windows 独立评测 | Ragas 及其兼容依赖，见[独立评测环境](#ragas-官方证据支持评分独立环境) |

Linux 清单按 glibc 2.28 基线解析。完整文档处理环境中的两个 PyTorch 依赖使用固定的官方 CPU wheel 地址和哈希，仅适用于 CPython 3.14 / Linux x86_64。实际运行的 Celery 工作进程在 Linux 容器中，镜像仅安装 [worker 运行时依赖](../deploy/worker-runtime-requirements.txt)。

## 环境与安装

根目录的 [environment.yml](../environment.yml) 提供 Conda 解释器和 pip。在已激活的独立开发环境中，从根目录执行以下命令安装 Windows 开发依赖。

```powershell
python -m pip install --require-hashes --only-binary :all: -r requirements/dev.txt
python -m pip check
```

如只需运行后端检查，可参照[后端 CI](../.github/workflows/backend-ci.yml)，从开发和 worker 清单约束生成带哈希的临时清单。完整的锁文件由 uv 根据 [pyproject.toml](pyproject.toml) 生成。

应用代码位于 [src/zhiju](src/zhiju)，构建 wheel 时会包含问答提示词。数据库、队列和向量服务由 [Compose](../compose.yaml) 提供。模型地址及密钥分别配置在本机的 `.env` 中，变量名见 [.env.example](../.env.example)。扫描 PDF 所需的模型资源请按 [OCR 说明](#扫描-pdf-与质量复核)准备。

## 重新生成

修改 [pyproject.toml](pyproject.toml) 中的声明后，在 `backend/` 目录用 uv 依次生成各平台的锁文件。以下命令使用 uv 0.12.19，只解析依赖并写清单。

```powershell
uv pip compile pyproject.toml --python-version 3.14.9 --python-platform x86_64-pc-windows-msvc --prerelease disallow --resolution highest --only-binary :all: --no-python-downloads --default-index https://pypi.org/simple --generate-hashes --emit-index-url -o ../requirements.txt
uv pip compile pyproject.toml --group dev -c ../requirements.txt --python-version 3.14.9 --python-platform x86_64-pc-windows-msvc --prerelease disallow --resolution highest --only-binary :all: --no-python-downloads --default-index https://pypi.org/simple --generate-hashes --emit-index-url -o ../requirements/dev.txt
uv pip compile pyproject.toml -c ../requirements.txt --python-version 3.14.9 --python-platform x86_64-manylinux_2_28 --prerelease disallow --resolution highest --only-binary :all: --no-python-downloads --default-index https://pypi.org/simple --generate-hashes --emit-index-url -o ../requirements/linux.txt
uv pip compile pyproject.toml --extra worker -c ../requirements/linux.txt --python-version 3.14.9 --python-platform x86_64-manylinux_2_28 --prerelease disallow --resolution highest --only-binary :all: --no-python-downloads --default-index https://pypi.org/simple --generate-hashes --emit-index-url -o ../requirements/worker.txt
uv pip compile pyproject.toml --extra worker --extra documents -c ../requirements/worker.txt --python-version 3.14.9 --python-platform x86_64-manylinux_2_28 --prerelease disallow --resolution highest --only-binary :all: --no-python-downloads --default-index https://pypi.org/simple --generate-hashes --emit-index-url -o ../requirements/documents.txt
```

依次生成可以让各平台的共用包保持一致。主动升级间接依赖时添加 `--upgrade`。评测依赖在[独立环境](#ragas-官方证据支持评分独立环境)中单独解析。

## 验证边界

### 登录、会话与公共知识库 API

单独运行 API 时先将数据库迁移至 `head`，再按[本地开发说明](../docs/development.md#运行前后端)启动服务。Swagger 位于 `/docs`。下表是 API 直接提供的路径，浏览器经同源代理访问时默认加 `/api`。

| 方法与路径 | 身份 | 行为 |
| --- | --- | --- |
| `POST /auth/register` | 无需登录 | 提交 username/password，返回 201。账号立即启用，角色固定为普通成员，网页随后自动登录 |
| `POST /auth/login` | 无需登录 | 脚本提交 username/password，成功返回 access_token、token_type、expires_in |
| `POST /auth/session` | 同源网页 | 提交 username/password，成功返回 204 并设置 HttpOnly Cookie |
| `GET /auth/me` | 启用账号 | 返回本账号 ID、用户名、角色、启用状态和创建时间 |
| `POST /auth/logout` | 启用账号 | 撤销当前会话，返回 204 |
| `POST /auth/change-password` | 启用账号 | 提交 current_password、new_password，成功后所有设备需重新登录 |
| `GET /users` | 管理员 | 分页查看账号，不含密码哈希 |
| `POST /users` | 管理员 | 提交 username/password/is_admin，创建启用账号，返回 201 |
| `POST /users/{id}/reset-password` | 管理员 | 提交 new_password，重置其他账号密码并撤销其全部会话 |
| `PATCH /users/{id}` | 管理员 | 修改账号的 is_admin/is_active，不能撤销最后一个启用管理员 |
| `GET /knowledge-bases`、`GET /knowledge-bases/{id}` | 启用账号 | 普通账号只读 active，管理员可查看非 deleted 的库 |
| `POST /knowledge-bases` | 管理员 | 创建库，支持 name、description、project_tag、default_product_version |
| `PATCH /knowledge-bases/{id}` | 管理员 | 更新上述元数据，或将 status 切换为 active/archived |
| `DELETE /knowledge-bases/{id}` | 管理员 | 先隐藏并停止任务，再清理原件和解析文本；成功 204，清理失败 409，可再次删除 |

脚本和 Swagger 通过 `Authorization: Bearer <access_token>` 发送凭据，显式认证头无效时不会回退至 Cookie。网页登录及使用 Cookie 的请求都需要 `X-Zhiju-Client: web`，浏览器发送的 `Sec-Fetch-Site` 须为 `same-origin`。网页端在恢复登录后还发送 `X-Zhiju-Account`，防止旧标签页误用切换后的账号。身份和权限始终由后端根据会话决定。

会话令牌由安全随机数生成，数据库只保存 SHA-256 摘要。`SESSION_TTL_SECONDS` 默认 28800（8 小时），范围 60～604800。网页使用 HttpOnly、SameSite=Strict Cookie，通过 `GET /auth/me` 恢复登录，刷新不延长到期时间。用户退出仅撤销当前会话，停用账号、改密或重置密码会撤销该账号全部会话。每次请求复核角色。响应使用 `Cache-Control: no-store`。生产模式设置 Secure，部署须使用 HTTPS 并配置可信代理。不要将令牌写入 URL、日志、截图或 Web Storage。

注册成功后即可登录，普通成员可访问所有开放知识库的已发布内容。重复注册返回 409，不能借此覆盖密码或重新启用停用账号。注册每来源每分钟最多 5 次，本人改密每账号每分钟最多 5 次，分别计数。

登录未知账号、错密码和停用账号统一返回 401；无登录为 401，普通账号管理操作为 403，隐藏/不存在资源为 404，状态/名称冲突为 409，参数不合法为 422，数据库暂不可用为 503。数据库共享计数按每分钟每账号 5 次、每来源 20 次限制登录请求（包括成功登录），超过返回 429 和 `Retry-After: 60`。来源取请求连接地址，不直接信任任意转发头；代理部署需配置可信转发来源，不能让所有客户端无限伪造 IP。

列表使用 offset/limit，默认 0/50、limit 最大 100。PATCH 省略字段表示不改；两个可空标签可以传 null 清空，name/description/status 不接受 null。名称精确区分大小写，归档仍占用名称，deleted 后才释放。删除先置 deleting、停止任务并隐藏内容，再清理原件和解析文本；失败保留 delete_failed，修复存储后重复删除即可。删除同步隐藏检索结果，后台按任务清理原件和向量。

代码阅读入口：`api/routes/` 接 HTTP 请求，`api/schemas/` 校验输入和限制输出，`api/dependencies.py` 获取身份，`auth/service.py` / `knowledge_base/service.py` 执行业务与事务，`db/models.py` 描述存储。异常通过 `api/errors.py` 脱敏转换；校验响应不包含原始密码输入。`main.py` 只组装应用和生命周期。

真实服务检查使用专用可丢弃测试库。先准备前述迁移测试要求的空库，然后从 `backend/src` 依次执行两份用例：

```powershell
python -m pytest ../tests/test_migrations_postgres.py ../tests/test_access_postgres.py -v
```

后一用例会清理该专用库中的账号和知识库，必须使用 `ZHIJU_MIGRATION_TEST_ENV` 指向独立测试配置。覆盖会话摘要、退出/过期/停用、角色变化、普通账号越权、两个账号共享开放库、归档隐藏、名称冲突及删除、响应缓存控制、账号/来源限流和并发计数。默认 CI 跳过真实服务用例，只运行不依赖服务的边界检查；真实服务结果不能用离线测试替代。

### 文档上传、审批与后台解析

支持 TXT、Markdown、PDF、DOCX 和 HTML。文本文件使用 UTF-8，保留换行与代码缩进。默认每文件 20 MiB、每批 20 个文件，可通过 `UPLOAD_MAX_BYTES`（最大 100 MiB）与 `UPLOAD_BATCH_LIMIT`（最大 20）调整。总请求另有大小限制。文本上传会拒绝空白文件、路径穿越文件名、二进制或无效 UTF-8。详见[原生格式](#原生-pdf--docx--html)和[扫描识别](#扫描-pdf-与质量复核)。

| 方法与路径 | 行为 |
| --- | --- |
| `POST /knowledge-bases/{id}/uploads` | 登录后以 multipart `files` 字段上传，一个文件一条结果；批次部分失败不会撤销成功文件 |
| `GET /knowledge-bases/{id}/uploads` | 分页状态列表，普通账号只看自己的申请，管理员查看该库全部申请 |
| `GET /uploads/{id}` | 查看状态、尝试次数和安全的错误码 |
| `POST /uploads/{id}/review` | 管理员提交 `{"decision":"approve"}` 批准并自动入库，可传同库 `document_id` 更新文档和 `product_version` 指定版本。拒绝用 `{"decision":"reject"}` |
| `POST /uploads/{id}/cancel` | 申请人或管理员取消 pending/queued/processing/failed 任务 |
| `POST /uploads/{id}/retry` | 申请人或管理员重新排队已批准且失败的任务 |
| `GET /uploads/{id}/preview` | 解析完成后返回纯文本；仅申请人和管理员可见，HTML 不执行 |

原件以 UUID 保存于 `DATA_ROOT/files/`，用户文件名只存元数据。摘要用于识别同一库中的有效重复内容：本人重复上传返回原申请，其他申请人的重复请求只返回冲突说明，不泄露申请 ID。审批绑定不可变原件，worker 读取时复核摘要。

申请状态依次为 `pending → queued → processing → parsed`；拒绝为 rejected，失败为 failed，取消为 cancelled。**parsed 仅表示文本解析完成，不表示可搜索或已公开发布。** PostgreSQL 保存任务状态；每 5 秒的调度任务检查待发送记录，发送窗口为 30 秒。worker 使用 120 秒租约和最多 3 次中断恢复尝试；异常中断不会把任务直接当成功。手动 retry 重置尝试次数。Redis 故障期间审批仍可记录，恢复后重新发送。客户端可轮询真实状态，不提供虚构百分比。

从项目 `app/` 启动配套服务（先填写 PostgreSQL 和 Redis 密码，再按前文应用迁移）：

```powershell
docker compose --env-file deploy/images.env --env-file .env up -d --wait postgres redis
docker compose --env-file deploy/images.env --env-file .env --profile tasks up -d --build worker scheduler
docker compose --env-file deploy/images.env --env-file .env --profile tasks ps
```

Windows 上仍从 `backend/src/` 启动 API。worker 和 scheduler 在 Linux 容器运行，以 UID 10001 执行；API 不导入 Celery。`DATA_ROOT` 的宿主相对路径按 app/ 解析，容器中固定为 `/var/lib/zhiju`，共享 files 挂载。Redis 只映射回环地址，使用密码、AOF 和 noeviction；宿主端口被占用时修改 `.env` 的 `REDIS_PORT`，容器间仍用 `redis:6379`。

镜像使用的 [worker 运行时依赖](../deploy/worker-runtime-requirements.txt) 包含文档解析、OCR 和向量索引等任务需要的包。更新时在仓库根目录运行以下命令，由两份完整清单约束版本。

```powershell
@(
  'celery[redis]', 'redis', 'alembic', 'psycopg[binary]', 'pydantic-settings',
  'pwdlib[argon2]', 'qdrant-client', 'langchain-text-splitters', 'langchain-deepseek',
  'markdown-it-py', 'tokenizers', 'pypdf', 'python-docx',
  'rapidocr==3.10.0', 'onnxruntime==1.31.0', 'pypdfium2==5.14.0'
) | uv pip compile - --constraints requirements/worker.txt --constraints requirements/documents.txt --python-version 3.14.9 --python-platform x86_64-manylinux_2_28 --only-binary :all: --no-python-downloads --generate-hashes --default-index https://pypi.org/simple --output-file deploy/worker-runtime-requirements.txt
```

`test_documents_postgres.py` 在独立迁移测试库验证审批、跨账号隔离、部分失败、重复、取消、租约、原件篡改、撤权/归档/删除期间任务不发布、清理失败重试。运行它之前先运行迁移用例；不要把测试环境变量指向开发或生产库。常规 CI 仅运行隔离单元检查，真实 Redis/Linux worker 验收另行执行。

### 业务表模型

[数据库模型](src/zhiju/db/models.py)覆盖账号、会话、审批、索引代次、片段、个人记忆、用量、配置、审计和反馈。`db/session.py` 管理引擎与连接。模型导入不会连接数据库或创建表，实际结构由 Alembic 迁移管理。各表如何配合发布文档见[入库流程](../docs/architecture.md#一份手册怎样发布)。

模型导入使用 `from zhiju.db.models import Base, User, KnowledgeBase`，连接管理使用 `zhiju.db.session`；`db/__init__.py` 只标识包，不隐式创建引擎或批量导入模型。配置读取仍由 `zhiju.settings` 负责，HTTP 路由仍位于 `zhiju.api.routes`。

账号具有唯一的规范化登录名和非空密码哈希字段，默认是启用的普通用户；密码哈希必须由后续账号服务生成，模型不会自动把明文变成哈希。知识库创建人外键使用 RESTRICT，不代表独占访问权；权限规则仍须由后端服务执行。

名称采用 C 排序规则作大小写敏感精确比较，仅 deleted 状态退出名称唯一索引。状态 CHECK 限制合法值，但不控制转换顺序或触发文件清理。UUID4 的 default 在 SQLAlchemy 插入时生成，数据库 server_default 在 INSERT 时生效，不能把刚创建的 Python 对象当作已保存记录。时间列使用带时区类型，updated_at 的 onupdate 由 SQLAlchemy 发出更新时应用，不是数据库触发器。

从 `backend/src` 执行 `python -m pytest ../tests/test_models.py -v` 可离线检查 PostgreSQL DDL。此检查验证生成的结构契约，不连接 PostgreSQL；实际数据库行为另由下述集成测试覆盖。不要在应用启动时调用 create_all 代替迁移，已有的 persistence_check 表不属于业务模型元数据。

### 数据库迁移

`alembic.ini` 只保存目录配置；`migrations/env.py` 读取显式指定的配置文件，复用连接创建函数和 `Base.metadata`；`migrations/versions/` 保存独立的历史脚本。首份 `0001` 按两表设计编写，不导入当前 ORM 类来建表，避免之后修改模型改变历史迁移的含义。无需再次执行 `alembic init`。

先启动 PostgreSQL，并确保当前 Python 环境已安装声明中的 Alembic 1.20.1。以下命令在 `backend/` 执行。前两条只检查脚本与预览 SQL，不连接数据库：

```powershell
python -m alembic heads
python -m alembic upgrade head --sql
```

确认目标是本机开发库后，应用迁移并检查实际版本：

```powershell
python -m alembic -x env_file=../.env upgrade head
python -m alembic -x env_file=../.env current
```

成功时 `current` 应与该版本代码的 `python -m alembic heads` 一致，并标为 `(head)`。首次升级会依次创建业务表和 Alembic 管理的 `alembic_version`，不会修改 `persistence_check` 或创建管理员账号。重复执行 upgrade 不会重复建表。迁移 `0012` 为会话轮次增加澄清状态 `target_context`，`0013` 增加来源依赖 `source_dependencies`。

已有环境应先停止 worker/scheduler、备份数据库、迁移，再用同版本代码重建工作进程。配置路径相对当前终端目录解析，进程中同名配置变量优先于文件。测试和生产必须指定各自配置，不能复用开发凭据。

未来修改模型后，可用 `revision --autogenerate -m "说明"` 草拟新脚本，同样需要 `-x env_file=配置路径`。必须审阅脚本后才升级。自动比较排除模型之外的表，避免把手工验证表生成成 DROP TABLE；因此有意删除业务表时也需明确编写和审阅迁移。CHECK 表达式等变更不能仅依靠自动比较发现。已经应用的历史脚本不直接修改，应新增版本。回退会删除对应表的数据，不是备份恢复方案。

从 `backend/src/` 运行 `python -m pytest ../tests -v` 包含离线迁移检查。真实 PostgreSQL 用例 `test_migrations_postgres.py` 默认跳过；单独运行前须准备一个全新、可丢弃的临时 PostgreSQL 数据库及独立 `.env`，并将其绝对路径放入进程变量 `ZHIJU_MIGRATION_TEST_ENV`。测试要求 `APP_ENV=test`、库名以 `zhiju_migration_test_` 开头、用户为 `migration_test` 且初始无表；配置还需提供自己的主机、端口和随机密码。

```powershell
python -m pytest ../tests/test_migrations_postgres.py -v
```

此集成测试创建验证表，覆盖升级、重复升级、模型差异检查、唯一/外键/CHECK 约束、ORM 默认值和更新时间、回退再升级及非托管表保留。它会删除自己创建的业务表，必须使用临时库；结束后由调用方销毁该临时环境。常规 CI 不运行这一需要真实服务的用例。

### 初始化第一个管理员

先完成数据库迁移，当前 Python 环境需要已声明的 `pwdlib[argon2]==0.3.1`。从 `backend/src/` 在交互终端（例如 PyCharm Terminal）执行：

```powershell
python -m zhiju.cli.init_admin --env-file ../../.env
```

核对显示的环境、主机端口和数据库名，再输入用户名与两次密码；目标不符时按 Ctrl+C 取消。用户名为 3～64 位小写英文字母、数字或下划线，以字母开头。密码为 6～128 个可打印字符，可包含空格和中文，不能全为空白；不会裁剪首尾空格。密码输入时不回显，也不会显示星号；不接受密码命令参数或管道输入。若终端无法禁止回显，命令会退出，请在交互终端重新运行。

`cli/init_admin.py` 负责交互、配置及退出码；`auth/bootstrap.py` 负责账号校验、Argon2id 哈希与创建事务；ORM 和连接仍归 `db/`。实现使用 [pwdlib 官方接口](https://frankie567.github.io/pwdlib/)，随机盐由库生成；按照 [getpass 的回显行为](https://docs.python.org/3.14/library/getpass.html) 将回显不可用警告转为失败。成功后仅输出用户名和 UUID；数据库保存哈希，不保存明文密码。初始化事务使用 PostgreSQL 表锁串行执行，任何现存管理员（包括停用账号）或同名账号都会导致拒绝，不覆盖密码、不提升已有账号权限。

退出码 0 表示创建成功，1 表示校验或操作失败，130 表示用户取消。数据库连接中断等故障只输出脱敏说明；若在提交附近断开连接，应先核对账号是否已写入。命令不自动建表、不运行迁移，也不是密码重置或管理员恢复工具。执行者必须是持有目标数据库凭据的本地维护人员，不能把此命令暴露为公开接口。应用登录密码与 PostgreSQL 连接密码相互独立。

此命令只创建账号，登录与权限由后文的独立 API 提供。真实 PostgreSQL 测试在前述临时库中另外验证首次创建、正确/错误密码核验、重复与同名拒绝、停用管理员仍阻止初始化，以及并发初始化只有一个成功；常规测试验证输入、取消及错误脱敏。

依赖清单的解析与预编译包可用性检查不替代运行验收。新环境安装后仍需执行导入、启动、数据库连接、队列与当前功能的样本验证；OCR 等后续能力不因依赖已声明而视为完成。哈希用于核对包文件，不代表软件不存在漏洞。


### 文本向量索引与独立检索

先配置独立的 `EMBEDDING_BASE_URL/API_KEY/MODEL/DIMENSIONS` 与 `QDRANT_URL/API_KEY`，并启动 `tasks`、`search` profile。Embedding 默认直连，不读取系统代理。需要代理时显式设置 `EMBEDDING_PROXY_URL`。API、worker 必须使用相同模型与切分配置。

Docker Desktop 的容器出站代理与应用代理分别配置。若宿主直连成功、容器 TLS 握手失败，可核对容器是否继承了宿主代理，再按部署网络决定直连或显式设置代理。容器代理配置会影响其他容器，请保留 TLS 证书校验。参见 [Docker 代理设置](https://docs.docker.com/desktop/settings-and-maintenance/settings/)。

| 接口 | 权限及结果 |
| --- | --- |
| `POST /uploads/{upload_id}/index` | 管理员，JSON `{ "document_id": null, "product_version": "2.0" }` 创建逻辑文档；传已有文档 ID 更新；版本省略为未知；202 返回索引代次 |
| `GET /index-generations/{generation_id}` | 管理员，查看真实任务状态和安全错误码 |
| `POST /index-generations/{generation_id}/retry` | 管理员，失败任务重新排队，保持代次及片段 ID |
| `POST /index-generations/{generation_id}/cancel` | 管理员，取消 queued/building/failed 候选并撤销租约；已取消时幂等返回 |
| `POST /index-generations/{generation_id}/rollback` | 管理员，JSON `{ "expected_current_generation_id": "当前代次UUID" }`，校验完整性后回退到指定旧代次 |
| `GET /knowledge-bases/{knowledge_base_id}/documents` | 列出开放库的有效逻辑文档，未发布文档仅管理员和原件提交人可见 |
| `GET /knowledge-bases/{knowledge_base_id}/stats` | 返回可见文档总数 `document_count`、可检索数 `searchable_count`、处理中及失败任务数 `processing_count` 和 `failed_count`。按全库统计，普通成员仅统计自己提交的任务 |
| `POST /retrieval/search` | 启用账号，JSON `{ "query": "问题", "knowledge_base_ids": ["库 UUID"], "top_k": 5 }`；至少选择一个库 |
| `POST /retrieval/debug` | 管理员，沿用搜索请求，另返回两路排名、分数、阶段耗时和请求 ID |
| `GET /documents/{document_id}/source?generation_id={generation_id}` | 启用账号，读取明确的当前或保留历史代次；响应头 X-Source-State 为 current/historical；删除、归档、未发布或跨文档代次返回404 |
| `DELETE /documents/{document_id}` | 管理员，202立即隐藏；后台处理物理清理，代次状态展示结果 |

迁移 `0014` 增加自动入库请求与管理操作审计。新批准的上传在解析完成且通过必要的 OCR 复核后，由调度器自动提交索引，解析片段会发送给向量化服务，可能计费。上传列表和详情用 `auto_index_pending` 表示已解析且正在等候调度，用 `index_status` 展示最近一次索引的状态。升级前已解析的文件、另行发起的 PDF 重新解析和网页快照仍由管理员手动建索引。

如果权限、配置或目标文档有变导致自动任务无法建立，已解析文本保留，管理员可修正后手动建立索引。已建立的任务从 `queued`、`building` 转为 `published` 或 `failed`。同一文档同时最多一个候选。新代次失败时旧发布指针仍有效，成功后旧代次标为 `retired`。任务租约可恢复，自动尝试最多三次。

当前索引切分长度按字符数计算（默认1000、重叠100），不冒充精确 token 数。代次记录真实原文偏移、行号、标题路径、切分版本、模型空间签名及产品/词法版本。结果的 `score_kind` 区分 cosine、bm25、rrf、rerank，不能跨模式比较数值，也不是答案可信概率；正文来自 PostgreSQL，Qdrant 只提供点 ID 和分数。模型地址、名称、维度、预处理变化时拒绝搜索混合空间，应重建并完成发布。独立检索不调用回答模型，可按下节配置调用重排服务与扩展相邻原文。

删除先撤销可见性，再等待在途租约窗口后清理向量、片段、无其他有效文档引用的原件与解析正文；`deleting` / `delete_failed` 不等同于物理删除完成。清理独立任务每10秒尝试一代次，全局数据库非阻塞锁防重入，135/150秒软/硬时限；清理等待或Qdrant故障不阻塞解析投递。按到期时间重试，已删除代次保留墓碑周期复扫以消除迟到写入。共享原件在最后一个有效引用删除后清理。整个库删除同样等待索引清理后才结束。

### 生命周期、历史来源与恢复

正常修订后，旧代次及其原文保留到管理员显式删除整个文档，不自动按天数清除。检索和新问答仍只使用当前代次；已经完成的回答可按原代次打开历史来源，页面标明“历史版本”。历史读取继续检查账号、库、文档、代次归属和原文状态；不读取待审/未发布内容，不跳转同名新文件。多轮会话通过该接口读取保留的历史引用。

管理员在「文档管理」的「版本与任务」中查看旧代次并回退。回退要求旧代次已发布过，原文与片段完整、模型空间/切分参数/词法格式与当前配置兼容、向量和关键词数量完整，并且没有在建候选。页面提交所见当前代次作为冲突条件，服务在外部检查前后复核。如果期间更新、删除或撤权，则拒绝回退。检查失败保持现有版本，重复成功请求不产生新代次。若旧配置不兼容，应通过已批准原件重新建立代次。

索引取消不删除原件或当前已发布版本。服务撤销领取令牌，候选变为 `cancelled`，后台复扫清除它的迟到派生写入；如需继续，从该上传条目“重新建立索引”，会生成新代次，不能重用已取消的领取权。解析任务也使用独立 UUID 领取令牌与到期检查，手动重试次数归零不会让旧进程重新获得写入权限。异常退出的任务由持久租约恢复，最多自动尝试三次，耗尽后明确失败。

重复删除不会推迟原有清理时间。`vector_cleanup_failed` 表示向量阶段失败，`source_cleanup_failed` 表示文件阶段失败，状态保留并自动重试。没有索引的知识库也会重试原件清理。网页删除前说明全部版本和历史来源都会停用，返回202仅代表已隐藏，实际清理结果从后台任务查看。取消记录和删除墓碑保留用于反复消除迟到写入，未设置自动墓碑过期；规模增长时需按最大在途请求窗口制定压缩策略。

API 响应使用 `Cache-Control: no-store`，当前不缓存检索结果或原文。每次点击引用（包括同一引用）重新授权读取；切换范围、回退、删除和失效错误清除相关页面展示。已经发送的内容不能远程撤回；文档删除不声称清除了用户截图、下载副本或所有备份。备份保留与恢复清除策略应由部署方单独管理。

迁移 `0006` 增加解析领取令牌和索引取消状态。部署时先停止旧 worker/scheduler、备份数据库，再升级到 head 并启动新镜像，避免新旧任务代码混用。降级会把 cancelled 转为 failed，保留记录；恢复旧业务代码后，管理员须重新核对任务状态，不能把降级当作恢复已删除文档。隔离测试覆盖迁移往返、并发更新、回退竞争、读写锁顺序、发布事务失败后的租约恢复、取消/删除后迟到写入及文件失败重试；真实进程重启验证使用注入的过期持久租约，不宣称随机崩溃覆盖或长期稳定性保证。

`test_vector_store.py` 使用内存 Qdrant 检查稠密向量写入幂等、过滤和维度。`test_indexing_postgres.py`、`test_hybrid_postgres.py` 需要已迁移的独立测试数据库及真实 Qdrant 1.20：显式提供 `ZHIJU_TEST_QDRANT_URL=http://127.0.0.1:临时端口` 和 `ZHIJU_TEST_QDRANT_KEY`，不能指向开发数据。覆盖更新失败、租约抢占、发布事务故障、权限撤销、筛选、双路完整性、旧格式拒绝和删除重试。内存 Qdrant 不支持本项目的原生全文打分；这些测试仍用虚构嵌入向量验证业务状态，不表示语义质量验收。

### 混合检索与筛选

独立检索与 `/chat/stream` 均接受可选的 `options`，例如 `{"mode":"hybrid","project_tag":"项目名","product_version":"2.0","document_types":["markdown","pdf"]}`。`mode` 支持 `vector`、`keyword`、`hybrid`，省略时使用 `RETRIEVAL_MODE`（默认 `vector`）。`unknown_version: true` 只查未标注产品版本的资料，与 `product_version` 互斥。`document_types` 支持 `txt`、`markdown`、`pdf`、`docx`、`html`。状态只接受 `active`，普通检索不能通过筛选读取归档、删除或旧代次。项目标签与产品版本精确匹配。

Qdrant 1.20 原生 BM25 使用应用规范化的中文相邻双字及英文完整标识符/子词；原文不受影响。单字中文查询不保证命中多字正文。混合模式每路取至少20个候选，按 RRF（k=60、两路等权）融合；任何一路故障返回错误，不静默降级。keyword 查询不调用 Embedding，索引构建仍需要 Embedding。BM25 统计包含集合/分片中的待发布和待清理点，可能影响打分；实际返回始终只允许当前授权的已发布代次。

迁移不会自动重新发送旧资料到模型：旧代次可继续向量检索，选关键词/混合时返回409提示重建。管理员在已解析的旧上传条目点击“重建关键词索引”，新代次双路完整后才替换当前版本。迁移前排队/失败的旧格式任务由新 worker 拒绝，需重建代次，重试旧格式不会修复。API 支持同一逻辑文档切回曾用过的产品版本，会新建代次，不能让退役代次冒充当前版本。

网页「资料检索」和「知识问答」共用 `knowledge_base_ids` 与筛选条件。勾选多个库后，一次请求带上所有已选 ID，结果和引用通过 `knowledge_base_id` 区分同名资料。切换知识库范围会取消在途请求并清除旧结果。仅调整检索筛选会清空独立检索结果，新条件在下次问答时生效，当前问答可继续。管理员诊断可查看两路名次及耗时。[跨库请求示例与排序原理](../docs/rag.md#先确定问题的范围)

从 backend 执行 `python -m evaluation.run_retrieval --help` 查看对照评测入口，参数包括 API URL、测试管理员用户名、库 ID 和仓库外输出路径，密码交互输入。公开样本 `tests/fixtures/hybrid_cases.json` 保留20题基线并增加14题，新增文档与 `retrieval_cases.json` 的原始文档共同构成语料；只导入 documents，不导入问题/预期答案。三模式交错调用同一语料，逐题保存排名、Hit@5、MRR@5、分类和耗时；费用及人工语义质量缺少可靠数据时标为 unknown/not_scored。仅用于开发对比，不作为独立盲测结论。

### 可选重排与上下文组织

检索和问答共用 `options.rerank`、`options.expand_context`：true 启用，false 关闭，省略/null 遵循服务配置。网页提供对应三态选项。两者默认关闭，既有向量检索默认不变；扩展不要求重新建立索引。管理员 `/retrieval/debug` 返回候选原始/重排名次、`context_preview` 与预算诊断，使用和问答相同的上下文组织函数；普通检索不返回候选诊断。

重排采用千问 DashScope 原生 text-rerank 协议。例如 `RERANK_BASE_URL=https://maas.qianwenaiapi.com/api/v1`、`RERANK_MODEL=qwen3.7-text-rerank`，`RERANK_API_KEY` 必须属于对应服务，不能填写回答模型的其他平台密钥。`RERANK_ENABLED` 控制默认开关，`RERANK_CANDIDATE_COUNT` 默认20、范围5～50，实际候选数至少满足请求 top_k。HTTPX 各操作超时由 `RERANK_TIMEOUT_SECONDS` 控制，默认5秒；这不是整个请求的严格总时限。直连或显式 `RERANK_PROXY_URL`，不继承系统代理，不跟随重定向。

API 服务在应用生命周期内复用直连 HTTP 连接。同步嵌入和重排共享传输池，异步回答使用当前事件循环中的独立传输池。连接按目标地址复用，空闲连接最长保留 60 秒，服务端可提前断开。鉴权头、Cookie 和超时由每次请求的客户端管理。显式代理、独立 worker 和传入专用传输的任务沿用独立连接。应用关闭时先等待在途问答结束，再释放连接池。

只有已授权且属于当前有效代次的候选可以发送到重排服务；调用结束后再次检查。关闭/空候选不调用；超时、服务错误、非法排列、输入超限时保留原排名，响应 `rerank_status=fallback_*`，页面提示降级；取消或撤权不转成正常回退。服务仅使用返回索引/有限分数，不采纳外部返回正文。单段输入暂按4000 UTF-8字节保守限制，问题重复计入批量120000字节上限；超限降级，不暗中截断重排材料。重排会把问题和候选正文发送到所配置平台。

`CONTEXT_EXPAND_ENABLED` 控制默认扩展；扩展取命中片段同代次的前后相邻片段原文，`CONTEXT_EXPANSION_CHARACTERS` 默认3000，保留命中锚点和真实偏移。单次检索成功重排且存在向量名次时，问答与调试预览都优先保留重排前两段和向量第一篇文档中重排最高的片段。混合检索还根据尚未覆盖的查询词补选证据，在重排倒数名次上加上按新匹配词占比加权的关键词倒数名次。没有关键词名次时仍交替采用重排片段与向量文档。只调整已授权结果的入模顺序，不新增搜索、不改变供应商分数或名次。未应用重排或没有向量名次时保留原顺序。深入模式在每次搜索后分别处理，跨查询仍按轮次交替合并，不比较不同查询的向量名次。调试预览受该次检索返回数量限制，不能将不同top_k的预览当作相同输入。

混合检索补选时会在本地匹配文件名、产品版本和正文中的查询词。上下文随后去除同代次重叠或高度相似的内容。已逐查询排序的命中直接按序取用，其他命中交替取原排名片段和不同文档的首个片段。最多取5段和6000字符。选定证据后，系统从实际送入模型的原文中提取跨片段重复的引号名称和字母数字编号。最多附加 8 个名称与片段编号的对应关系，帮助核对角色、规则和适用条件。共有名称仅供定位，不能证明关系。空间不足时省略这份索引，保留原证据顺序和正文。诊断字段 `shared_mention_count` 表示附加的线索数。该策略用于兼顾排序和跨文档证据保留，是否改善回答仍须实测；不能把向量或重排分数视为事实正确性保证。

`CONTEXT_MAX_TOKENS` 默认为4096证据估算 tokens，`CONTEXT_WINDOW_TOKENS` 默认为16384。完整系统提示词、问题和 JSON 证据共同计数，再预留256协议 tokens 与 `LLM_MAX_OUTPUT_TOKENS`，不能超过窗口；超长问题明确返回预算错误，不截断用户问题。片段截断保持原文前缀及定位一致。窗口是本项目配置值，不声明它等于供应商模型上限。

`CONTEXT_TOKENIZER_PATH` 可指向匹配回答模型的本地 tokenizer.json，相对路径从 app/ 解析；文件由部署方提供，程序不自动下载或执行模型代码。已配置但无法加载时报错；未配置时采用 UTF-8 字节保守估算。诊断区分 `local_tokenizer_estimate` 和 `utf8_bytes_conservative`，记录文件哈希；本地计数仍为估算，供应商实际 usage 为准。模型切换需要重新核对 tokenizer 与窗口。

对比入口：从 backend 执行 `python -m evaluation.run_retrieval --comparison rerank --help`。公开 `tests/fixtures/rerank_cases.json` 保留原34题并新增6题，与 `retrieval_cases.json` 的原始 documents 和本文件 additional_documents 合并导入；另有 `rerank_acceptance.json` 的6题独立验收样本。禁止导入问题/答案文件作为语料。报告分别比较 hybrid、hybrid+rerank、再加扩展，保存排名、上下文要点存在性、耗时、重排 usage、配置指纹；HTTP失败按失败保留。要点存在性不代表回答正确率，费用和人工质量没有可靠依据时仍标为 unknown/not_scored。

### 流式问答与网页

回答模型采用 LangChain 的 `langchain-deepseek` 集成。官方服务设置 `LLM_BASE_URL=https://api.deepseek.com`，密钥与模型名由部署环境提供；示例可用模型名应按 [DeepSeek 官方文档](https://api-docs.deepseek.com/) 核对。`LLM_TIMEOUT_SECONDS` 默认 60 秒。思考与正文共用输出额度。未显式设置 `LLM_MAX_OUTPUT_TOKENS` 时，`off`、`low`、`high` 分别默认 1,024、2,048、4,096 token。环境中显式设置或管理员已发布的上限优先，窗口检查与请求预留均使用生效值。默认直连，需要代理时显式填写 `LLM_PROXY_URL`。通过 `LLM_REASONING_EFFORT` 设置最终问答的[思考模式](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)，支持 `off`（默认）、`low`、`high`。检索规划、结构提取和连通性探测始终关闭思考。网关只交付答案正文及用量，不保存思考内容，默认关闭外部 tracing。回答模型与 Embedding 配置独立，切换回答模型不会重建向量索引。

启用高强度推理时，思考和答案共用输出预算。可在支持该模式且已配置模型凭据的环境中使用下面的组合，重启 API 后生效。已保存的管理员配置会覆盖对应的输出上限与重排开关。启用重排会向配置的重排服务发送问题和已授权的候选片段。

```dotenv
LLM_REASONING_EFFORT=high
LLM_MAX_OUTPUT_TOKENS=4096
RETRIEVAL_MODE=hybrid
RERANK_ENABLED=true
```

启动 tasks/search 配套服务后，从 frontend 执行 `pnpm dev`，登录已启用账号。管理员可创建库、批准上传并自动入库。普通成员可提交上传和查询已发布文档。上传仅 parsed 时还不可检索。页面刷新后恢复有效会话，任务状态从服务器重新读取。默认多轮对话保存问答和来源，临时单轮模式只展示本轮回答。问答并发数由 `CHAT_MAX_CONCURRENT` 控制，按 API 进程计算，默认 5 个，每账号最多 1 个。多进程部署若要求全局上限，需要共享并发控制。

同一账号已有问答在执行或收尾、进程名额已满时，服务分别提示账号忙或服务繁忙，直接返回 HTTP 429。此时尚未打开事件流，拒绝记录可在 HTTP 日志中按请求 ID 查找。客户端不会自动重发。

独立检索 `/retrieval/search` 和管理员诊断 `/retrieval/debug` 共用每进程 5 个名额，每账号最多 1 个，实际检索退出后归还。与问答分别计数，底层数据库、向量库和模型服务仍然共享。问答和独立检索并发满额时均返回 429，不承诺固定恢复时间。登录限频仍返回 `Retry-After: 60`。单次模型预算超限可缩小范围重新提问，账号日预算按 UTC 自然日结算。

生成服务发生故障时，同一 API 进程内按回答模型地址与模型名共享熔断状态。下表中的 HTTP 状态来自上游，已打开的问答流用 `error` 事件通知客户端。

| 触发条件 | 首次错误码 | 暂停时间 |
| --- | --- | --- |
| 上游 HTTP 402，需检查账户余额或计费状态 | `payment_required` | 60 秒 |
| 上游 HTTP 429 | `rate_limited` | 15 秒 |
| 连续 3 次上游 5xx、连接错误或模型调用超时 | `model_unavailable` 或 `model_timeout` | 30 秒 |

冷却期间新问答在检索前收到 `circuit_open`，避免继续消耗查询嵌入和重排额度。冷却结束后只允许一个实际生成请求试探恢复，成功后放行，服务仍故障则再次暂停。等待上游流时触发的生成总时限也计入模型超时。用户取消、深入检索总时限、下游队列阻塞、空回答和长度截断不会触发服务熔断。独立检索、无需生成模型的版本比较和范围摘要、管理员连接测试仍可使用。已在途的请求可能继续执行或产生费用。

`POST /chat/stream` 接受浏览器会话或脚本的 Bearer 令牌。最小请求示例为 `{"question":"如何配置？","knowledge_base_ids":["知识库UUID"]}`。问题最多 4,096 字符，范围列表 1～100 项。禁止请求覆盖模型、服务地址或提交证据。先召回候选再按上节规则组织最多 5 段证据，同时约束字符与估算 token 预算。`GET /knowledge-bases/{id}/index-generations` 仅管理员可读，返回最近 100 项任务供页面恢复状态。

响应为 `text/event-stream`：start（request_id）、status、evidence、delta，最后为 done 或 error。done 包含最终正文、经过归属校验的引用ID、结果状态、可获得的 usage 和耗时。answered、insufficient_evidence、needs_clarification、conflicting_evidence、citation_invalid 分别表示有依据、缺少依据、需澄清、证据冲突、引用未通过；ID合法不等于语义支持。流式中正文视为草稿，未知引用不能生成可点击假链接。无指代线索且检索为空时直接提示无证据，不调用回答模型；有潜在指代时可进入同一次自然回答，由模型结合原问决定具体澄清或说明缺证，仍计入调用和 token 预算。空证据不能产生通过引用检查的 answered。存储或模型故障不能伪装成无证据。

用 fetch 流读取以支持 POST 和 Authorization；停止/离页使用 AbortController。服务端关闭上游流，不启动后续调用；已发出的同步检索请求只能在限定超时内结束，实际工作结束后才释放配额。无 done/error 的 EOF 是异常断流；已输出部分内容也应标记未完成。服务端尽力取消在途调用，不能承诺供应商已取消计费。未返回 usage 或未配置可靠单价时，费用记为 unknown。

会话和来源在生成前、期间及完成前重新检查。来源更新、删除或账号/会话失效会中止回答，错误事件带 clear_evidence，页面清除旧证据。引用打开使用 `/documents/{id}/source?generation_id=...` 再次授权并按真实行号定位；已完成回答可以读取保留的历史代次，生成中的草稿仍要求当前有效代次。删除或归档后的旧链接不可用，不跳转到新版本冒充旧引用。已经发送到浏览器或模型的内容无法撤回。Markdown 禁用原始 HTML 和远程图片，代码只展示不执行。

结构化问答诊断只记录 request_id、模型/提示词版本、阶段耗时、命中数、状态与可获得的 usage；不记录完整问题、原文、密钥或推理内容。提示词 `zhiju/chat/prompts/grounded.txt` 随 wheel 分发。

### 对象澄清与目标一致性候选

默认提示引导模型先给简短的 JSON 状态对象，再逐段输出 Markdown，短答同样优先采用此方式。服务端按完整 JSON 对象的边界解析，支持状态和正文同一行、状态跨行和流式分包。`clarification` 为 `null`、空串、空数组或空对象时按未提供候选处理。普通回答也可省略只有空属性和空选项的占位对象。含实际选择的候选只适用于补问，不能混入普通回答。可读取用 Markdown 围栏包裹的 JSON，也兼容短答字符串内的直接换行。非空短答带有行内引用或单列来源时可省略 `answered`，补问、缺证和冲突仍需写明状态。状态名忽略首尾空白及大小写。单独的 `content` 可作短答 `answer`，单独的 `citations` 可代替 `sources`，来源字符串可以逗号或顿号分隔，编号仍逐项校验。未知状态、响应截断或传输失败仍会报错。

多跳或计算问题可在一个 JSON 对象内先写完整短答 `answer`，再按照答复写 `status`。短答在完整对象到达后通过同一条流式接口交付。若状态头之后又收到相同状态的完整短答对象，或对象带有明确来源但省略重复的状态，正文只显示一次，两处所选来源合并检查。超过状态头上限（2048 字符）的长答应使用状态在前的 Markdown 格式。

两种格式都可用正文内的 `[E1]` 标记引用，也可在 JSON 中提供 `sources`，例如 `["E2","E1"]`。正文结束时服务端只追加模型选中且未显示的来源编号。模型正文还可使用 `【E1】`、`［E1］` 或 `{{E1}}` 表示明确的来源编号，这些形式在行内代码和代码围栏内保留原样。两种引用统一对照本轮授权片段检查。追问可依据指代、与当前任务共享的主题词或独立版本和条件片段，沿用同一资料范围内的用户原问。也会在本地比对上一轮实际引用片段与本轮问题的词项。命中只提示可能的任务关联，旧回答和旧引用原文不会因此成为本轮证据。明确换题会退出旧任务。明确切换版本时沿用最近选择，跨版本比较时保留双方和显式排除项。补充用量或调整条件时，可从同一任务的连续提问中找回比较对象和已有条件。若用量和单位明确，检索背景会移除被本轮替换的旧值。同单位多值且对象不明确时保留原问。历史原问仅用于定位。多版本按适用时间、对象和条件区分，表格按行列、单位和注释核对。默认提示鼓励在事实后就近引用，同一来源支持的相邻事实可合引。跨文档推断分别注明各步依据，保留原文中的适用条件、时间、否定和确定程度。缺证时点明缺口，尽量省去无关信息。普通问答只生成一次，不再发起模型审核。编号有效只表示本轮确有该片段，语义支持程度仍需结合原文判断。

默认提示建议先确认计算条件、在依据后给一次结果，可选本地算式或直接给出自然语言结果。短答 `answer` 和 Markdown 正文可用 `{{=ceil(17/4)}}` 等标记在输出前计算数值。支持十进制数字、括号、四则运算、正除数求余 `%`、`ceil`、`floor` 及 `coverage(开始,结束,周期,持续长度)`。时段计算以某次活动开始为零点，所有参数用相同单位，按每个周期起始处的活动与查询区间的交集累计时长，包括不完整的首尾两段。算式按精确分数求值，不执行任意代码，不调用外部工具。两种格式都保留 `{{=...}}` 作为代算语法，流式输出只暂存未完成的标记。代算支持全角数字和常用全角运算符，以及 `×`、`÷`、`−`。百分号后为表达式结尾、右括号、逗号或乘除号时，可用 `15%` 表示 `15/100`。涉及加减或可能与求余混淆时，请写成除以 100。其他 Markdown 文本保持原文。规则选择、参数、单位和普通文字中的数字仍由模型负责。

对象存在歧义时，回答模型可以在 `needs_clarification` 状态对象中携带 `clarification: {attribute, options}`，候选为当前问题、本轮实际提供的同范围用户历史或授权证据中的 2～4 个不同名称。服务端生成编号，保存原问题、所问属性和候选；在同一会话与检索范围内，用户回复 `2`、`第二个`、`后者` 或唯一对象名称后，继续检索原任务并绑定所选对象。历史指代所依赖的文档与代次身份随轮次保存，生成、保存及续选均复核；普通回答也保留依赖，来源失效后隐藏派生回答，历史内容不成为事实引用。刷新页面不丢失已完成的澄清；无效编号重新显示选项，不调用模型。切换范围、来源失效或提出完整新问题会结束旧澄清，中英文明确换话题同样退出旧选项。明确纠正或否认旧候选会回到自然回答，保留有界原任务供解释，不强迫用户继续选旧选项。

合法的 2～4 项澄清元数据在供应商正常结束、候选来源与权限校验通过后，即使没有末尾换行或模型正文，也可由服务端生成选择正文，诊断记录 `clarification_recovery: metadata_only`。这不放宽字段、候选来源和传输完整性校验；没有有效选项的空正文仍是错误。返回的引用编号只对应最终展示的正文。候选逐字存在不保证歧义或属性语义正确。`attribute` 应是原问最终属性或操作，选项应是实体；版本、环境、档位等条件不足使用开放补问。

开放补问使用不带候选元数据的 `needs_clarification`。若模型误附合法的 0～1 项候选元数据，服务端仅在完整流、非空正文、来源和引用均通过校验后，保留原始补问正文及其有效引用，忽略不完整的选项列表，并记录 `clarification_recovery: insufficient_candidates`。不生成可编号选择的目标状态。其他协议错误、来源不符或中断仍按错误处理。开放补问后补充对象、版本或条件，可从最近同范围可见轮次恢复最多 6 条、1200 字符的真实用户原问链。连续补充和后续明确纠正同样保留原任务，不继承助手正文。不完整或超预算的链整体不传入，不截掉部分条件，也不将检索改写当成已确认目标。该接续不新增数据库字段。部署时仍须执行 `alembic upgrade head`。迁移 `0013` 的独立 JSON 列保存普通回答与澄清的历史来源依赖，旧记录默认空列表，无法补回升级前未记录的依赖。

自然回答按交付内容选择状态：完整条件分支已满足问法，或多个独立所问项部分可答时使用 `answered` 并说明具体缺口；仍需用户确定对象或必需条件时使用 `needs_clarification`。对象和条件明确但所有最终所问项缺据才使用 `insufficient_evidence`，同对象、属性和条件下的证据冲突使用 `conflicting_evidence`。这些语义由回答提示约束，服务端不会凭正文关键词自动改判，提示也不保证模型每次判断正确。

自然回答提示要求遵循用户指定的顺序。用户要求先确认一个对象时，先问是否确认。用户明确要比较多个分支时，直接分述。跨文档回答需核对关系方向、别名及属性归属，缺少必要前提时说明缺口。普通检索无命中且无指代线索时，服务端仍直接返回缺证提示。深入检索收到已确认的短选时，首轮使用原问、所选对象和原属性一起检索，避免单独检索编号或“后者”。

`TARGET_GUARD_ENABLED` 默认 `false`。启用后，问句规划仅接收问题，再用本轮证据提取关系两端、目标和属性所属对象；程序核对方向、名称、逐字摘录和所属对象，并直接渲染完整摘录，失败返回 `target_mismatch`，不展示未核验答案或自动重试。当前仅支持有明确原文顺序的单关系、单属性；条件或否定关系会拒绝，复杂问题返回原回答流程，不能把该流程标为已验证全部语义。规划通常增加一次模型调用，不支持的问句也会消耗规划调用；所有调用计入既有预算。用户已明确选择对象时跳过规划，只执行一次绑定对象的回答调用。

属性引文要求对象位于主句开头，允许保留以 `Comparable to`、`Compared to/with`、`Like` 或 `Unlike` 引导并以逗号结束的短比较语；整句照录，不把句内提及某对象当作属性归属。跨语言或改写谓词在证据中没有逐字对应时，跳过结构提取并走原回答路径，终态标记 `target_guard: unsupported`，不计作目标校验通过。

关系回答未提取出桥接证据时，返回 `target_extraction_failed` 错误，不生成正常缺证答案：提取失败不能证明资料中不存在关系。已确定目标但未提取到所问属性时，仍以 `insufficient_evidence` 表示尚不足以形成已核验回答，正文明确不能确认资料中不存在答案，`target_guard` 标记为 `attribute_unresolved`，不能计为属性验证通过。`target_plan_invalid`、`target_extraction_failed` 和 `target_mismatch` 在流式 error 与执行记录中保留各自错误码，不归类为网络不可用；不会自动重试。空检索结果仍走原有无证据分支。

关系引文可以是原文中的连续片段；程序先定位并补齐其所在原文行，再检查方向、端点及已支持的否定/条件形式。若同一片段落在内容不同的多个原文行、没有逐字命中，或补齐后超过 1200 字，则拒绝；不会挑选一个更有利的上下文。属性引文仍要求原文完整摘录。补齐仅恢复本轮证据中已有文本，不增加模型调用，也不是对所有限定条件的语义证明。

问句入口先提取 `direct_entity/subject/relation/object/asked_attribute`。直问只填写 `direct_entity`；单关系只填写原问中已知的主语或宾语，未知一端必须为 `null`，由程序确定锚点和方向，不再接受模型给出的 `known_role` 标签。主宾两端同时已知、同时未知、混入直问字段、名称或谓词重复导致定位不唯一、槽位与原问文字顺序冲突，均拒绝。此顺序规则只适用于原问顺序明确的单关系，不是通用句法解析；改写、倒装等未覆盖句式可能拒绝。关系另一端未知是正常情况，不要求规划模型提前猜出答案对象；入口不接受模型直接返回 `kind: unsupported` 或空结构。真正歧义返回 `clarification`，多个独立子问返回 `subquestions`：必须有 2～4 段原问中的有序、不重叠完整片段，各自含中英疑问短语；片段须覆盖原问，由问句结束标点、分号或明确并列连接词分隔，单独逗号或空格不够。不能把关系定语从句当成另一个问题，也不能遗漏实体或限定条件。计划无效返回 `target_plan_invalid`，不继续调用回答。复杂回退与非逐字关系分别标记 `target_guard_reason: multiple_questions/non_literal_relation`。复杂单问多跳、未覆盖句式无法形成有效结构时会拒绝；该候选并不覆盖任意自然语言任务，疑问短语与分隔检查也不能证明独立子问的完整语义。

长原问追加确认信息若超过 4096 字检索上限，检索保留原问全文，所选对象仍以独立服务端字段传给回答步骤，不截去用户限制条件。候选来源在重发与后续模型调用前再次检查；文档更新后旧选择不能继续复用。

该开关是待真实模型验证的候选能力。结构校验与模型替身测试不能证明关系理解、属性语义或真实答案质量已达标；当前完整名称边界检查针对拉丁名称/标识符，不能代替中文分词或自然语言语义判断。启用前应在自己的模型和开发题上验证正确目标、反向关系、缺证与正常问题，之后另做独立验收。

从 backend 执行 `python -m evaluation.run_answers --help` 查看公开样本评测入口；交互输入测试账号密码，结果路径必须在代码仓库外。`tests/fixtures/answer_cases.json` 引用原纯向量20题并补充8项不足/歧义/冲突/注入/修订场景。只导入文档部分，禁止把答案要点文件当语料。逐题保存输出、来源、状态、计数、样本指纹及失败；语义支持率和正确率需要单独复核，程序不根据引用ID直接编造质量分数。这是开发集，不是独立盲测或最终生产验收。

### 原生 PDF / DOCX / HTML

支持 UTF-8 TXT、Markdown、HTML，以及原生文本 PDF、DOCX。管理员批准前可下载原件核对，解析后可点击“预览提取文本”。新上传文件会自动建索引，含 OCR 的文件等待管理员复核。文件类型筛选支持 txt/markdown/pdf/docx/html。

- PDF 保留物理页码。原生文本页上由水平和垂直实线构成的闭合网格，按单元格组织原文。行列合并用 ↑ 和 ← 表示。相邻页底、页顶的表格按边界与分隔线对应关系判断是否续表，各页分别引用。扫描页、无框表格、旋转页面及未能确认网格的版式仍需核对原件。默认关闭 OCR，无文本页和加密文件会报告错误。
- DOCX：标题路径、正文段落号、表格号、普通行列与常用列表编号；不承诺 Word 页码。嵌套表格及不支持的自定义列表编号明确失败。表格合并格重复文本用于保留列位置，不能据此推断原始合并关系；正文外文本框、批注、页眉页脚和嵌入对象不属于本批提取范围。
- HTML：本地文件，不抓取链接、图片或样式；保留标题、锚点、pre/code 缩进和语言、列表及普通表格。合并/嵌套表格、表格内列表明确失败，需先展开或拆分再上传。忽略 script/style/iframe 等内容，预览作为纯文本显示；不模拟浏览器 CSS 隐藏和排版。

#### 从引用定位 PDF 单元格

在现有来源地址后加 `/tables`，用同一个 `generation_id` 读取网格。可直接传入引用的文档字符区间 `[start_offset, end_offset)`，筛出与之相交的整张表。该接口和正文走相同的权限与历史代次检查。旧解析结果无网格时返回空列表，重新解析并发布新索引后才有坐标。

```http
GET /documents/{document_id}/source/tables?generation_id={generation_id}&start_offset=120&end_offset=500
```

网格仅存位置，文字由同一代次的 `/source` 正文取得。页码和文档内表号 `number` 从 1 开始。单元格的 `row` 与 `column` 从 0 开始。按 Unicode 码点截取单元格的 `[start_offset, end_offset)` 可核对原文，偏移相同表示空单元格。以 MediaBox 左上角为原点，坐标采用 PDF 用户空间单位，向右、向下递增。物理矩形的左右边界为 `x[column]`、`x[column + column_span]`，上下边界为 `y[row]`、`y[row + row_span]`。续表的 `header_page` 指向同表首张网格所在页，`header_columns` 将当前页每条竖边映射到首张网格的列边界。

问答和调试预览按原文偏移合并同代次、同一 PDF 页内相连的片段，去掉重叠字符。未指定 `options.expand_context` 且常规扩展关闭时，在检索的最终授权事务内一次读出 PDF 命中前后各四块及同一代次的开头两块和末块。相连的同页片段可补入表头、数据行和适用条件。带表号的续表通过同一代次的表号与表头页关联，旧索引仍按相邻页首尾的多列布局判断，续表按页分别引用。邻块不计入检索排名，不额外请求模型。显式关闭扩展时只合并已有命中，已按常规扩展的片段保留原范围。单段合并仍受 `CONTEXT_EXPANSION_CHARACTERS` 限制，所有片段共享问答预算。合并后若预算截断会挤掉同页最优命中，则回到原命中起点选段。复杂合并单元格、跨页布局或缺失表头仍可能无法可靠对齐。

在上述默认 PDF 邻块路径中，系统批量读取已授权上传记录的网格。数值表按同一代次、表号与表头页分组，在可见的各页中共同确定数值区起点和指定子项。即使某行的首个值是文字或空格，也沿用同表的列边界。优先配齐目标行和表头。提问包含年份、年月、日期或 v 版本号时，优先覆盖文件名、版本字段或原文能对应的各版资料。没有直接命中行名的 PDF 条款问题也可以从对应版本的原始命中补充同版正文。日期匹配只用于排序，实际适用范围仍需核对原文。补充条款时按已选正文尚未覆盖的词项选段，表格内提到术语并不代表已取到定义。

合并格按物理跨度展开，续页通过首张表的列边界对齐。只有在表头和数据所在片段均完整入模时才提供 `table_rows` 读表提示。单行按上层列名分组，多行共享列序，∅ 表示原格为空。跨页提示以 `[E1][E2]` 这样的原文引用组合开头，模型可直接合引，用到其他条款时另引其出处。提示最多 1,200 个字符，计入总窗口预算，空间不足时先舍弃提示。原始证据保持不变。纯文本表、跨越过多分块的大表和缺少表头的片段沿用已有的原文检索路径。

引用的行号对应**提取后的规范文本**，格式定位见标题路径。原始文件保持不可变；原件附件 `/uploads/{id}/original` 只向申请人和管理员开放，不因发布就公开待审材料；公共引用复用代次授权来源接口。

解析限额：单文件沿用 UPLOAD_MAX_BYTES（默认20 MiB），PDF最多300页，DOCX最多2000个ZIP成员、总解压64 MiB、单成员压缩比100倍，提取结果最多200万字符；复杂解析子进程60秒超时，Linux子进程768 MiB地址空间/50秒CPU上限。达到限制明确失败，不截断后报成功；这些是保护阈值，不是容量验收结论。Windows开发进程只实施超时，生产解析使用Linux worker。

固定公开虚构样例在 `backend/tests/fixtures/formats/`；格式边界测试为 `test_format_parsing.py`，真实服务链路为 `test_formats_postgres.py`。本批未声称全部复杂版式准确，扫描支持另行实现。


### 私人会话、个人记忆与版本比较

网页默认开启多轮对话，首次发送时创建会话，后续请求携带 `conversation_id`。选择「临时问答」时不带会话 ID，不写入历史对话。用户可切换、改名、分页查看和删除自己的会话。完整轮次保留原问题、检索问句、选择范围、状态、最终答案和证据。读取历史时重新检查来源，文档删除或库归档后隐藏相应的检索改写、答案及引用。失败和取消的轮次只展示原问及状态。管理员也只能读取本人的会话。

恢复历史对话时，网页重新选择上次使用的整组知识库，并恢复筛选项和任务范围。如果目录中缺少所选库，页面会要求重新选库。用户主动更换范围后，后续提问按新范围检索。版本比较和限定摘要使用选定的 `generation_ids`。

更新条件时，检索背景按完整版本号或明确标为版本的日期处理，保留参与比较的原条件和普通日历日期。多轮检索只使用同范围内最近的本人原问作为指代候选，最多 6 条、1200 字符；不完整或超预算的历史链整体不传入，当前问题不截断。代词、多个名称或没有历史都不会在检索前直接触发通用澄清，无会话与空会话采用相同规则。自然回答优先理解当前完整问题，再按需结合候选历史和本轮证据；检索改写不代表所指对象已经确认。历史与检索问句一起计入完整提示词预算，词法判断和提示词不能保证模型语义正确。切换范围或明确换话题不继承旧历史。技术结论仍须来自当轮授权证据；相关的个人偏好或工作环境也可随本轮提问送给已配置的回答模型。可以在会话中查看本轮原问和检索问句。

自动提取对新旧账号默认开启，只处理本人明确陈述的长期偏好或工作环境。用户也可输入“记住：我的工作环境是 Linux”。在“个人记忆”面板可查看、添加、纠正、删除或关闭自动提取。关闭只停止后续自动写入，已保存的条目仍可按相关性调用，显式保存仍可用。删除会话会删除该会话全部轮次；长期记忆可单独删除。每人最多 200 条，每条最多 240 字，单轮最多选取 3 条。敏感信息识别使用规则过滤常见凭据和联系方式。

选择“版本比较”或“范围摘要”后，勾选文档代次，或用版本按钮一次选取该版本的文档。API 接受显式知识库及代次 ID，历史版本可读性按现行授权复核。比较需要 2～8 份，摘要需要 1～8 份；每次最多检查 24 个索引块、12,000 个证据字符。超出上限时会请求缩小范围。对照按同名字段、小节或原句组织，可核对共同项、差异、缺失项和明确冲突；排查步骤按版本分别列出。摘要是带覆盖清单与引用的分段摘录。两种任务使用本地已发布文本，普通技术问答继续调用回答模型。

| 接口 | 用途 |
| --- | --- |
| POST / GET `/conversations` | 新建、列出本人会话 |
| GET / PATCH / DELETE `/conversations/{id}` | 查看历史、改名、删除 |
| GET / POST `/memories` | 查看开关和条目、显式添加 |
| PATCH `/memories/settings` | 设置 `auto_enabled` |
| PATCH / DELETE `/memories/{id}` | 修改或删除本人条目 |
| GET `/knowledge-bases/{id}/comparison-sources` | 分页列出库内可核对的当前与保留代次 |
| POST `/chat/stream` | 可选 `conversation_id`，`task` 取 `qa`、`compare` 或 `summary`。范围任务同时传 `generation_ids` 与 `knowledge_base_ids` |

升级到迁移 `0007` 后使用。数据库会话、问答轮次和个人记忆各自独立。降级 `0007` 将删除私人会话、轮次及记忆表，操作前应备份。真实凭据与用户内容不能用于公开评测。

## 深入检索

在问答页选择「深入检索」，或向 `POST /chat/stream` 提交 `deep_search: true`，并传入问题和所选知识库。支持原有检索筛选和个人会话。省略此字段时沿用普通问答。版本比较与范围摘要使用各自的任务入口。

服务端先拆分子问题，仅搜索选定范围内当前可见的证据。复合问题有首轮证据时，规划模型最多作一次决策，从已有证据进入综合回答，或选择一个子问题并指定已出现的短词补查。每题至多 3 轮、6 次搜索，查询文本累计最多 4096 个 UTF-8 字节。SSE 中的 `status.stage=deep_search` 提供轮次、已尝试的搜索词、规划次数、停止原因及尚待核对的子问题。后续 `evidence` 事件替换上一次来源快照。只有最终回答引用的来源才作为答案引用。

总时限为 60 秒，含检索、规划和生成。用户可以停止请求。在途同步调用退出前仍占用并发名额。预算耗尽或检索工具失败时，`search_incomplete` 返回可复核的已取得来源与待查内容。到总时限以 `deep_timeout` 结束，使用最近一次授权的来源快照。账号或来源失效会要求页面清除证据。

数据库需升级至 `0008`。深入模式在调用 Embedding、重排、规划或回答模型前预留估算 token。默认每题上限 `DEEP_REQUEST_TOKEN_BUDGET=131072`，每账号 UTC 自然日上限 `DEEP_DAILY_TOKEN_BUDGET=1000000`。设为 0 会拒绝相应计费动作。账号日预留量持久保存在 PostgreSQL，失败与取消保留已预留额度，以涵盖供应商在途消耗。该值以 UTF-8 输入字节及输出余量保守估算。实际模型用量以供应商返回的 usage 为准，货币金额未知时记录为 unknown。

## 扫描 PDF 与质量复核

扫描 PDF 使用本地 CPU RapidOCR 3.10.0 / ONNX Runtime 1.31.0，PDFium 5.14.0 负责逐页渲染。工作进程镜像按 `deploy/worker-runtime-requirements.txt` 安装 OCR 依赖。完整的 `requirements/documents.txt` 另含可选的 Docling 依赖。

1. 从锁定的 RapidOCR 3.10.0 发行包 `rapidocr/models/` 提取 `PP-OCRv6_det_small.onnx`、`PP-OCRv6_rec_small.onnx`、`ch_ppocr_mobile_v2.0_cls_mobile.onnx` 到仓库外目录；保留来源版本与 SHA-256。不能将模型权重加入 Git。解析任务仅读取本地模型，不自动下载、不把文档发送到 OCR 云服务。
2. 设置 `OCR_ENABLED=true`。Compose 用 `OCR_MODELS_HOST_PATH` 只读挂载到容器 `/opt/zhiju/ocr-models`；单独运行解析时设置 `OCR_MODEL_DIR`。默认 `OCR_MIN_NATIVE_CHARS=20`、`OCR_LOW_SCORE=0.85`、`OCR_FORCE=false`。原生文字不足，或检测到单幅图像覆盖至少 25% 页面积时执行 OCR；这是保守启发式，并非识别全部复杂页面的保证。
3. 上传审批后自动解析。只要有 OCR 页，状态就是 `needs_review`：管理员下载原件、查看提取预览、逐页核对数字、代码、表格及页码，再选择“已核对，允许索引”或取消。质量复核与原件的业务审批分开；普通成员不能确认。置信分数是模型行分数，不是正确率；低分行保留并提示，空白/无结果页明确标记。
4. “新版本：自动检测 / 整页 OCR”创建新的上传处理记录与原件副本，递增 `processing_version`，不会覆盖旧提取文本及已发布引用。若需替换已有文档，复核后在索引目标中选择该文档；新代次发布前旧版继续可用。强制 OCR 在 OCR 被禁用时明确失败。

| 接口 | 用途 |
| --- | --- |
| GET `/uploads/{id}/preview` | 申请人及管理员查看已解析或待复核的纯文本 |
| POST `/uploads/{id}/quality-review` | 管理员传 `decision: approve/reject`，确认质量或取消 |
| POST `/uploads/{id}/reparse` | 管理员传 `mode: auto/force`，创建独立处理版本 |

普通解析时限 60 秒；开启 OCR 的解析子进程时限 300 秒。Linux 子进程地址空间上限 3 GiB、CPU 时间 280 秒，每页渲染前限制 1600 万像素；Celery 文档任务软/硬时限 320/330 秒，解析租约 360 秒。最多 300 页、总提取文本 200 万字符，超限失败而不是静默截断。这些是保护阈值，不是已经测得的容量。Windows 不提供同等内存/CPU 隔离；部署使用 Linux worker。

取消、撤权、归档或租约失效均阻止发布结果；已经运行的解析可继续收尾直到子进程时限。未执行复杂表格结构恢复，不保证代码缩进和阅读顺序；原件始终是核对依据。0009 迁移保留旧记录；若已有多个有效处理版本，降级恢复旧唯一约束将失败并回滚，不能为降级删除用户版本。

可重复检查：普通 `pytest tests` 使用替身测试权限、状态及边界；显式设置 `ZHIJU_TEST_OCR_MODELS` 后，`pytest tests/test_ocr.py` 执行公开中英、混合、低质量和空白固定样本的真实识别。PostgreSQL 用例只接受独立测试库配置，不使用开发数据。

## 受控网页导入

管理员在知识库侧栏输入单个公开 HTTPS 文档网址，点击“抓取单页并预览”，打开提取文本核对后选择“保存网页快照”，最后显式建立索引。没有确认的 `url_preview` 内容不能进入检索或问答。此阶段只处理 UTF-8 静态 HTML，不递归抓取、不执行 JavaScript、不访问登录网站、不绕过访问限制，也不向站点发送账号凭据或 Cookie。

`URL_ALLOWED_HOSTS` 是精确域名的 JSON 列表，默认 `[]` 表示禁用，例如 `["docs.python.org","fastapi.tiangolo.com"]`。子域名和重定向目标都需显式加入；只允许 HTTPS 标准443端口，拒绝 URL 内嵌用户名/密码和IP字面量。部署应使用可信DNS并结合独立网络出口限制。抓取检查全部A/AAAA结果，拒绝私网/回环/链路本地/元数据地址及映射、隧道和NAT64地址，TLS直接连接已检查IP并验证原域名证书，防止检查后再次DNS解析。默认不使用任何环境代理。

默认 `URL_MAX_BYTES=2097152`（2MiB）、`URL_TIMEOUT_SECONDS=15`、`URL_MAX_REDIRECTS=3`。抓取与HTML提取在隔离子进程内完成，父进程另给2秒启动/收尾；DNS和慢响应也受总时限约束。只接受未压缩HTML，拒绝超大、非完整、非UTF-8或非HTML响应；不自动重试。每API进程最多2个在途抓取，超限429。Linux限制子进程768MiB地址空间和45秒CPU；这些是保护阈值，不是已测容量。生产多实例总体配额需结合部署配置。

| 接口 | 用途 |
| --- | --- |
| POST `/knowledge-bases/{id}/url-preview` | 管理员传 `url`、可选`product_version`，得到预览记录及`unchanged` |
| POST `/uploads/{id}/url-confirm` | `decision: approve/reject`，确认不可变预览或取消 |
| POST `/uploads/{id}/url-refresh` | 从已保存原网址手动抓取，不改变旧快照 |

快照保存原URL、最终URL、抓取时间、原HTML哈希、标题及可得的版本元数据。确认只使用已经预览的内容，不再次访问网页。相同内容与最新预览/快照一致时返回该记录；A→B→A会生成新预览，确认后可再次发布A，不能把历史内容恢复误报为“未变化”。新快照默认关联同知识库、同原URL的现有逻辑文档，新索引发布前旧版继续有效。若要更新其他已有文档，管理员显式选择索引目标。

来源面板展示引用当时的内部快照、抓取时间和哈希，以及原网址外链；原网页后续变化不影响旧引用。外链另开页面并禁止发送Referer，只有合法HTTPS链接会显示。待确认网页原件只供管理员/申请人访问；已经发布的内部来源沿用现有公共库权限。网络或解析失败只返回脱敏原因，不删除旧版本。

解析优先提取可见的main/article或role=main区域，复用现有标题、代码和表格处理；隐藏模板、脚本等不作为主体。复杂合并表格会明确失败；登录页识别为启发式（密码输入/登录标题），不能证明任意站点都能准确分类。动态页面可能没有可用正文，管理员必须核对预览，不承诺任意网站兼容。URL应为允许公开的文档地址，不把临时签名或私有凭据写入URL。

自动化安全用例见 `tests/test_url_fetch.py`；快照权限、撤权、重复刷新、A→B→A与历史引用一致性见独立PostgreSQL/Qdrant的 `tests/test_url_imports_postgres.py`。


## 管理、模型配置与反馈

管理员登录后选择「管理与运行」。可管理账号启用/角色、编辑知识库信息及归档/恢复、设置默认模型和运行限额、检查依赖、查看执行记录、处理反馈。资料与问答工作区保留上传/审批/预览/索引/检索/引用/会话/记忆等入口。普通成员没有管理入口，接口也执行相同权限检查。

模型服务地址与凭据由部署环境提供；配置页面只修改回答/Embedding/重排模型名、向量维度、超时、上下文/输出预算和可选重排/扩展，不接受密钥或任意服务地址。保存写入非敏感配置修订，API每请求、worker每索引任务读取一次；在途调用继续原快照。配置历史可恢复，恢复会追加修订而非删除历史。提交携带原配置指纹，冲突需刷新。首次编辑保存环境基线，因此可以恢复初始值；数据库存在有效修订后同名环境参数不再覆盖它。凭据轮换仍从环境进行，需按部署方式重启相应进程。

更换回答模型无需重建索引。更换 Embedding 模型或维度后，管理员在“已建立的文档”中点击“按当前配置重建”。系统沿用该文档当前发布的原件及产品版本，已有匹配代次时复用。构建新代次会调用向量化服务，可能计费。检索范围内仍有不兼容的代次时，检索会明确拒绝。回退配置不会自动回退文档，需要显式选择匹配代次。回答生成不自动重试。页面显示的是本应用的输入和上下文上限。

「测试连接」会发送固定公开短句，可能计费，不发送知识库内容，不自动保存配置。费用未知应以服务商账单核对。模型凭据无效/无权限、限流、不支持的模型或参数、超时均返回脱敏原因，不返回供应商响应正文。更换服务地址或供应商仍需部署者更新私有配置并核对适配器兼容性；当前回答适配为DeepSeek，Embedding为OpenAI兼容接口，重排为DashScope文本重排。

每个HTTP响应含服务端生成的`X-Request-ID`；HTTP失败另有稳定的`X-Error-Code`。问答SSE起始事件沿用同一ID，完成事件包含`execution`统计。管理员可按请求ID定位执行阶段、状态、耗时、证据代次、配置指纹与token用量；默认不保存临时问题、回答、片段、密钥或完整请求。既有持久会话保存规则不变。未知用量为null、费用为unknown，无价格来源时不显示金额或0元。入库任务以申请/代次ID追踪，解析与索引结果保存无正文运行摘要，历史任务未采集的字段保持未知。HTTP存活检查不证明依赖可用，管理页单独检查数据库、Redis和Qdrant；模型不自动计费探测，Redis可连接也不证明worker存活。

用户可在本次回答或自己的历史轮次提交五类反馈及最多1000字意见，明确分享给管理员；管理员仅看到意见和运行元数据，不因此获得私人会话正文。重复提交更新本条反馈并重置待处理状态，管理员可标记已核对/已解决。反馈不自动入库。运行记录及反馈默认只提供最近30天，清理入口删除到期记录及级联反馈；会话删除会清理关联记录。普通应用日志只输出ID/路由模板/状态/耗时，不输出参数或正文；部署者仍须设置日志轮转、限制日志及备份访问并按部署保留策略清理，生产策略见部署文档。

接口摘要（分页offset≥0、limit≤100）：
- `GET /operations/audit` 仅管理员可用，按倒序返回最近 50 条管理变更，包含时间、操作者、动作和目标。记录随业务事务提交，不记录密码、密钥、文档正文或模型配置值。审计表与问答执行记录分开保留。
- `GET/POST /operations/models`：管理员查看/保存配置；`POST /operations/models/{id}/restore`恢复。
- `POST /operations/models/test`：管理员显式测试一个组件，固定公开输入。
- `GET /operations/traces`、`GET /operations/traces/{id}`：本人或管理员读取无正文摘要；可按turn_id过滤。
- `POST /operations/feedback`：仅本人trace可提交；`GET /operations/feedback`及`PATCH /operations/feedback/{id}`为管理员队列。
- `GET /operations/summary`、`GET /operations/readiness`：管理员查看任务/问答计数及无计费依赖状态。
- `DELETE /operations/history`：管理员清理30天前诊断记录及反馈，不删除资料或会话。

相关验证可运行 `python -m pytest tests/test_runtime_configuration.py tests/test_observation.py tests/test_readiness.py -q`，隔离数据库运行 `tests/test_operations_postgres.py`，前端运行 `pnpm exec vitest run tests/operations.test.ts`。运行观测表由迁移 `0011` 引入，部署时仍须升级到 head。真实连接与完整服务验证需要独立配置和明确的外部模型凭据。


## 综合评测与预算约束

`MODEL_REQUEST_TOKEN_BUDGET`（默认2,000,000）和`MODEL_DAILY_TOKEN_BUDGET`（默认10,000,000）约束同一账号的全部模型入口：普通/深入问答、独立检索、索引Embedding和管理员连接探测。单位是保守预留token，按UTC自然日累计，沿用`deep_usage`表保留历史消耗，不需新迁移。深入模式再取`DEEP_*`上限与通用上限中更小者，因此普通模式消耗也可能使深入模式日额度提前耗尽。设为0可禁止新计费动作；无模型调用的关键词检索仍可用。失败、取消、重试不返还可能已消耗的额度；新的重试重新预留。该机制不是货币金额封顶，价格未配置或供应商未提供费用时显示unknown。额度在数据库原子累计，可跨API/worker进程；并发名额属于单个API进程。

修改通用预算后，重启 API 并用更新的 Compose 配置重新创建 worker 和 scheduler，使索引与问答使用同一额度设置。仅重启原容器不会更新环境变量。

`CHAT_MAX_CONCURRENT` 默认为 5，可配置 1～32。同一账号始终最多 1 项。取消后底层在途工作退出前仍占名额。SSE 以 `model_budget_exceeded` 表示额度不足，以 `model_timeout` 区分回答模型或传输超时。

可复用评测位于`backend/evaluation/`：`run_acceptance.run_suite`接收已认证httpx客户端、分开的开发/验收知识库ID、候选JSON和仓库外输出目录；每题落盘，保留失败，最多200整题/230轮，另含预先声明的18次重复对照。只有经过授权才连接真实模型服务。`acceptance.evidence_score`使用必要证据组与可替代来源，`semantic_summary`只汇总明确人工复核记录；回答正确率分母为可回答项，多轮需所有轮正确。引用支持、覆盖按事实数而非引用ID计，空分母返回null；`latency_summary`采用nearest-rank P95并包含失败/超时耗时。

`tests/fixtures/s15/`是公开虚构候选集，不是经人工批准的自然问题集。它包含分开的来源组和100/100题，但组内模板重复、资料短且仅Markdown；必须复核代表性、标注及近重复后才能用于最终验收。调参或修复使用过的验收题不能继续声称是未见盲测。原始输出和人工复核材料应保存在仓库外，禁止覆盖历史失败结果。

### 公开人工标注基准与辅助评分

可在隔离测试环境使用 CMRC 2018 的中文人工问题、参考答案和原文位置，
以及 ALCE 的公开人工引用评分。数据下载时固定官方提交并保留许可：
CMRC 2018 为 CC-BY-SA-4.0，ALCE 仓库为 MIT；第三方全文及运行输出保存在
仓库外的数据目录，不能夹带私有开发资料。官方来源：
[CMRC 2018](https://github.com/ymcui/cmrc2018)、
[ALCE 人工评测](https://github.com/princeton-nlp/ALCE/tree/main/human_eval)。

`evaluation/public_benchmark.py` 提供完整回答的归一化精确匹配、字符袋 F1、
参考答案出现率及二元评分一致性统计。字符 F1 不是官方 CMRC 的分词/LCS F1；
关键词出现率不能证明答案语义正确，否定句可能仍含关键词。人工参考答案也不等于
真人已经审阅本应用的新回答。无预测保留在一致性准确率分母，报告 Wilson 95% 区间。

AI 辅助事实复核必须保留实际回答中的事实摘录、实际引用 ID、原文证据和理由。
末尾引用标记可包含在连续原文摘录内；跨事实合并中间引用、借用其他句子的引用和
无法唯一定位的摘录不通过校验。离线调整格式校验时应另存结果并保留原始评分。
支持判定需要精确原文，不能只有一个有效编号。自动校验只证明摘录可追溯，不能保证
语义判断无误；评分器应先对不包含人工标签的输入盲评，并独立报告与人工标签的差异。
同一供应商自评和英文校准迁移到中文均存在限制，不能把输出标为 `human_reviewed`。

性能与质量可以复用同一次问答输出，但应在同一真实语料库执行完整
HTTP→Embedding→检索→模型→SSE 链路，分别保留预热和正式样本、失败、超时、
无首字样本及实际输出长度。数据冻结后不按结果筛题；“本项目未见”不保证底座模型训练未见。

### Ragas 官方证据支持评分（独立环境）

知据在独立评测进程中调用 [Ragas 0.4.3](https://github.com/vibrantlabsai/ragas/releases/tag/v0.4.3) 的官方指标，使用 Apache-2.0 许可下的固定依赖。用户正常问答时不会触发评测。指标适用条件和实际样本数见[评价协议](evaluation/README.md#2-各项评价与边界)和[历史开发批示例](evaluation/README.md#ragas-开发批示例)。

| 诊断 | 评分输入与参数 | 代码入口 | 每条请求上限 |
| --- | --- | --- | --- |
| `Faithfulness` | 问题、答复、实际上下文。逐条判断回答中的事实是否有依据 | [类型检查](evaluation/ragas_protocol.py) · [评分](evaluation/ragas_evaluation.py) | 2 次生成 |
| `AnswerRelevancy` | 问题与答复。使用 `strictness=3` 生成反向问题并计算向量相似度 | [回答相关性](evaluation/ragas_product.py) | 3 次生成、2 次向量化 |
| `FactualCorrectness` | 答复与完整参考答案。使用 `mode=f1`、`atomicity=high`、`coverage=high` | [事实 F1](evaluation/ragas_product.py) | 4 次生成 |

[批量入口](evaluation/product_scoring.py)先核对回答类型与输入绑定。纯拒答记为不适用，事实与拒答混合或类型未知的回答保留待复核状态。短答案无法提供完整事实清单时，不计算事实 F1。以下安装方式适用于三项指标。

评测依赖组是 `backend/pyproject.toml` 中的 `evaluation`，完整带哈希锁为
`requirements/evaluation.txt`（Windows x86_64 / Python 3.14.9）。它使用独立虚拟环境。
datasets 的 fsspec 约束与业务锁不兼容；Ragas 0.4.3 需要固定
langchain-community 0.4.1 的旧导入路径。不要把这份锁安装到 API/worker 环境。
在项目根目录运行：

```powershell
uv venv <评测环境目录> --python <已有Python3.14.9路径> --no-python-downloads
uv pip install --python <评测环境目录>/Scripts/python.exe --require-hashes --only-binary :all: -r requirements/evaluation.txt
uv pip check --python <评测环境目录>/Scripts/python.exe
```

重新生成锁时在 `backend/` 执行：

```powershell
uv pip compile --group evaluation --python-version 3.14.9 --python-platform x86_64-pc-windows-msvc --only-binary :all: --no-python-downloads --generate-hashes --default-index https://pypi.org/simple -o ../requirements/evaluation.txt
```

评测环境的 Python 在 `backend/` 运行 `-m pytest evaluation/tests -q` 可完成
真实 Ragas/Instructor/SDK 流程的离线 HTTP 测试，不需模型密钥。
后端 CI 的独立 evaluation job 使用同一锁和测试，业务 job 的类型检查将这部分
交给 evaluation job，业务依赖保持原有组合。

单独计算忠实度时使用 `score_response_faithfulness`。该适配器只发送问题、待评回答和证据正文，人工标签不外发。Ragas 使用统计关闭。SDK、Instructor 和传输层均无自动重试。
输出截断、无事实、判定缺项、非 0/1 判定或失败均记录为未知，不能当成0分或通过。
开始标记先持久化；已有样本目录不可重新执行。模型原始响应及用量保存在调用者提供的
仓库外目录，不记录 Authorization。批量执行方还必须事先取得调用预算授权并限制总量。

官方比例分数与人工全支持标签对比时，只有分数1.0映射为“全部支持”，未知保留分母。
这项指标不等于答案正确性、完整性或引用绑定正确性。事实提取也可能遗漏或改变原意，
因此采用官方实现仍需人工标注校准；小样本开发对照通过不等于独立验收或中文业务通过。
