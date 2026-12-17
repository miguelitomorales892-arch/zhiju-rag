# 本地开发

[系统架构与源码导航](architecture.md#从代码追踪一次操作) · [检索与问答](rag.md) · [运行限制](reliability.md) · [能力与测试](validation.md)

在 Windows 上运行支持热重载的 FastAPI 和 Vue，使用 Docker 的 Linux 容器运行 PostgreSQL、Redis、Qdrant 和后台任务。只想体验应用可直接[一键启动](deployment.md#一键本地启动)。

下列 PowerShell 命令从仓库根目录执行，即包含 `compose.yaml` 的目录。已经跑过整套容器的开发实例，可以沿用其配置和配套服务，直接跳到[运行前后端](#运行前后端)。

## 准备环境

- **后端**使用标准版 CPython 3.14.9 x64。[environment.yml](../environment.yml) 只安装解释器和 pip。首次创建环境可运行 `conda env create -f environment.yml`，已有环境直接运行 `conda activate zhiju-rag`。
- **前端**使用 [.node-version](../frontend/.node-version) 和 [package.json](../frontend/package.json) 指定的 Node.js 与 pnpm 版本。其他工具见[环境准备](environment.md)。
- **配置**按[私有配置说明](deployment.md#2-创建并编辑私有配置)准备根目录的 `.env`，沿用已有文件。保留 `APP_ENV=development`，填好 PostgreSQL、Redis 和 Qdrant 凭据。要建立向量索引或生成回答，还需[接入模型](deployment.md#3-接入模型)。进程环境变量优先于文件，测试和生产应使用独立凭据及数据目录。

仅运行 Windows API 时，在已激活的 Python 环境中执行以下命令。需要 Ruff、mypy 和 pytest 时，改选[开发依赖清单](../backend/README.md#选择安装清单)，各套清单独立安装。

```powershell
python -m pip install --require-hashes --only-binary=:all: -r requirements.txt
```

## 启动配套服务

先启动 Docker Desktop 并切换到 Linux 容器。以下命令适用于新开发库。升级已有库前，请先[备份](deployment.md#备份)并暂停写入。

```powershell
docker compose --env-file deploy/images.env --env-file .env --profile app up -d --wait postgres redis qdrant

Push-Location backend
python -m alembic -x env_file=../.env upgrade head
python -m alembic -x env_file=../.env current
Pop-Location

Push-Location backend/src
python -m zhiju.cli.init_admin --env-file ../../.env --if-needed
Pop-Location
```

API 进程不会自动建表。确认 [Alembic 版本](../backend/README.md#数据库迁移)显示 `(head)` 后，在交互终端[创建管理员](../backend/README.md#初始化第一个管理员)。已有管理员会跳过这一步。

要调试[文档上传和后台解析](../backend/README.md#文档上传审批与后台解析)，还需运行 worker 和 scheduler。两者共用 worker 镜像，修改后台任务代码后需重新构建并启动。

```powershell
docker compose --env-file deploy/images.env --env-file .env --profile app build worker
docker compose --env-file deploy/images.env --env-file .env --profile app up -d --wait --no-build worker scheduler
```

## 运行前后端

**终端一**激活 Python 环境，启动 API。

```powershell
Set-Location backend/src
python -m zhiju --env-file ../../.env
```

访问 [API 存活检查](http://127.0.0.1:8000/health) 和 [数据库连接检查](http://127.0.0.1:8000/health/database)。后者通过只读查询验证 PostgreSQL 连接，失败时返回 HTTP 503。可从根目录执行 `docker compose --env-file deploy/images.env --env-file .env logs --tail 60 postgres` 排查。数据库默认存放在 `../.local/development/postgres/`，修改 `.env` 不会自动更改已初始化的数据库密码。

**终端二**安装前端依赖并启动 Vite。

```powershell
Set-Location frontend
pnpm install --frozen-lockfile
pnpm dev
```

打开 [开发页面](http://127.0.0.1:5173/)。Vite 默认把 `/api/health` 转发到 `http://127.0.0.1:8000/health`。代理目标由 `API_HOST` 和 `API_PORT` 决定，`FRONTEND_PORT` 和 `FRONTEND_API_BASE_PATH` 控制页面端口与请求前缀。修改 `.env` 后重启相应进程。`pnpm preview` 用于预览构建产物，不含开发代理。

## 运行检查

| 执行目录 | 命令 |
| --- | --- |
| `frontend/` | 依次执行 `pnpm typecheck`、`pnpm test`、`pnpm build` |
| `backend/` | `python -m ruff check src tests migrations evaluation` |
| `backend/` | `python -m ruff format --check src tests migrations evaluation` |
| `backend/` | `python -m mypy --config-file pyproject.toml src tests migrations` |
| `backend/src/` | `python -m pytest ../tests -v` |
| 仓库根目录 | `python -m unittest deploy.test_setup_local` |

[前端 CI](../.github/workflows/frontend-ci.yml) 和 [后端 CI](../.github/workflows/backend-ci.yml) 在推送和拉取请求时运行，也可手动触发。后端 CI 还检查评测代码，Ragas 相关检查使用独立环境。常规单测无需真实模型密钥，真实数据库集成测试需单独配置测试库。
