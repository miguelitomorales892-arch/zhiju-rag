# 单机部署与恢复

[七个服务的分工](architecture.md#单机部署拓扑) · [并发与故障排查](reliability.md) · [备份](#备份) · [隔离恢复](#恢复到隔离位置) · [小样本恢复结果](validation.md#跨库与恢复测试)

## 一键本地启动

拿到源码后可以在自己的电脑独立部署。准备一台 x86-64 电脑和运行 Linux 容器的 [Docker](https://docs.docker.com/compose/install/)，Compose 版本需为 v2.20.2 或更高。完整解压到可写位置，首次构建需要联网。图示见[新手指南](getting-started.pdf)第 6 页。

1. Windows 启动 Docker Desktop，双击项目根目录的 `启动知据.bat`。Linux 在项目根目录运行 `./start.sh`，解压后没有执行权限可运行 `bash start.sh`。无需先复制或修改模板。
2. 首次运行会在本地生成 `.env`，为存储服务设置三个独立随机凭据，并生成本实例的 Compose 项目名和镜像标签。模型配置向导使用镜像清单里的 Python 容器，输入密钥时不回显，也不会测试或调用模型。需要完整体验请准备[两项模型服务](#3-接入模型)。可在 DeepSeek 密钥提示处直接回车，稍后编辑 `.env` 补齐模型项再启动。
3. 等待构建、存储启动、数据库迁移。按提示创建首位管理员，用户名以小写英文字母开头，使用 3～64 位小写英文字母、数字或下划线。密码 6～128 位，输入两次，不回显。没有预设账号。如果在这一步中断，重新运行即可继续。
4. 服务就绪后自动打开浏览器。无桌面环境或浏览器未打开时按终端输出的地址访问，默认是 [http://127.0.0.1:8080/](http://127.0.0.1:8080/)。用刚创建的管理员账号登录，按[试用](#试用)发布第一份资料。用自己的电脑部署时无需团队网址。

**下次启动**仍用同一个脚本。已有 `.env` 会直接沿用，已有应用容器时跳过构建和初始化。设置环境变量 `ZHIJU_NO_BROWSER=1` 可关闭自动打开浏览器。暂停服务用 `docker compose --env-file deploy/images.env --env-file .env --profile app stop`。换版本请按[维护](#维护)先备份再升级，日常启动不会自动更新现有镜像。

**遇到问题**时先看终端的错误。端口冲突请在 `.env` 修改对应端口，现有配置不完整请按下文补齐。默认数据位于仓库上一级的 `../.local/development`。如果发现已有数据却缺少配置，请恢复匹配的 `.env`，不要重新生成凭据。仅移动源码文件夹会改变相对数据路径，已有容器却找不到默认数据库目录时请将项目移回原处。换电脑并保留原资料请先[备份](#备份)，再[恢复到隔离位置](#恢复到隔离位置)。分享项目请用干净源码，勿打包运行目录。

### 服务启动后如何连接

[![本机入口、7 个服务与模型请求范围](assets/deployment.svg)](assets/deployment.svg)

浏览器只需打开 Web 入口。API 和 worker 共用原件、数据库和检索索引。图中虚线是模型调用。是否发送给外部服务取决于端点配置。[各组件职责](architecture.md#单机部署拓扑) · [调用模型的条件](environment.md#模型与可选功能)

## 手动部署

已用脚本启动的用户可跳过本节。需要自定义端口、数据位置、模型参数或生产环境时，按下面的分步命令操作。

### 1. 准备机器与源码

- 镜像清单固定为 Linux amd64。Windows x64 使用 Docker Desktop 的 Linux 容器和 PowerShell 7.4+。Linux x86-64 使用 Docker Engine 和 Bash。两者都需要 [Docker Compose](https://docs.docker.com/compose/install/) v2.20.2+。执行 `docker version` 应看到服务端信息，`docker compose version` 应能显示版本。
- 宿主机无需安装 Python 或 Node.js。首次构建要能下载容器镜像、Python 包和前端依赖。源码 ZIP 不含镜像。默认占用本机端口 8080、5432、6379、6333。
- 拿到源码 ZIP 就完整解压，进入同时含有 `compose.yaml`、`.env.example` 和 `deploy/images.env` 的目录。也可以用有仓库权限的账号执行下面的命令。没有权限时向维护者索取干净的源码包。

```text
git clone https://github.com/miguelitomorales892-arch/zhiju-rag.git
```

克隆后在 PowerShell 执行 `Set-Location zhiju-rag`，或在 Bash 执行 `cd zhiju-rag`。后续命令均在这个目录运行。以下默认一台新机器只部署一个实例。已有实例时请先区分 Compose 项目名、数据目录、凭据、镜像标签和宿主端口，避免共用原有数据。

### 2. 创建并编辑私有配置

只选一组命令。已有 `.env` 时保留原文件。Linux 可以用自己熟悉的编辑器替换 nano。

**Windows · PowerShell**

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

**Linux · Bash**

```bash
test -f .env || cp .env.example .env
chmod 600 .env
nano .env
```

在 `.env` 中找到对应行填入值，保存为 UTF-8 纯文本，检查文件名没有多出 `.txt`。

| 配置 | 首次部署要做什么 |
| --- | --- |
| `POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`QDRANT_API_KEY` | 用密码管理器分别生成三个不同的随机值，例如各 32 位英文字母和数字。三项都要填，供存储服务内部使用。网页管理员稍后单独创建。 |
| `DATA_ROOT` | 默认 `../.local/development` 相对源码根目录解析。选独立、可长期写入的目录。下次启动沿用原路径和凭据。 |
| `WEB_PORT` | 默认 8080。冲突可改为 18080，后续网址和代理上游端口随之修改。更改存储宿主端口时使用 `POSTGRES_PORT`、`REDIS_PORT`、`QDRANT_PORT`。 |

Linux 普通 Docker 使用默认路径时，在启动前为上传文件准备**新的空目录**。修改过 `DATA_ROOT` 时同步替换路径。使用其他用户映射的环境需按实际映射给容器用户 10001 写权限。

```bash
sudo install -d -o 10001 -g 10001 -m 750 ../.local/development/files
```

### 3. 接入模型

只看登录与管理页可以暂时留空模型项。要完成入库、检索和问答，先在各自的模型服务开通 API，取得服务地址、对应地域的密钥和可用的模型 ID。以下是两组独立示例，请编辑原有行，替换所有占位内容。模型名和地址以自己账号的控制台为准。

**生成回答**用 [DeepSeek API](https://api-docs.deepseek.com/zh-cn/)，地址不带 `/chat/completions`。

```dotenv
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
LLM_API_KEY=替换为自己的回答服务密钥
```

**建立向量索引和语义检索**用支持 `dimensions` 和浮点向量的 OpenAI 兼容接口。以下为[阿里云百炼](https://help.aliyun.com/zh/model-studio/embedding)北京地域示例，把整个 `{WorkspaceId}` 换成工作空间 ID，或直接用控制台的兼容接口根地址。程序自动追加 `/embeddings`。维度填 1 至 4096 之间且服务实际支持并返回的值。

```dotenv
EMBEDDING_BASE_URL=https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
EMBEDDING_MODEL=text-embedding-v4
EMBEDDING_DIMENSIONS=1024
EMBEDDING_API_KEY=替换为自己的向量服务密钥
```

两个地址都需为容器可访问的 HTTPS 地址。先保留重排和 OCR 关闭。启用 OCR 前准备好只读模型目录 `OCR_MODELS_HOST_PATH`。提供 `CONTEXT_TOKENIZER_PATH` 时应指向可读的 tokenizer.json，空值使用保守估算。服务可能收费，入库会发送文档片段，问答会发送问题与相关资料。先用公开样例。私有配置、运行数据、备份和密钥均不得随源码分发。

### 4. 定义当前终端的命令

按系统选一组，整段复制。每次新开终端时回到源码根目录重新定义。

**Windows · PowerShell**

```powershell
function zhiju_compose {
    docker compose --env-file deploy/images.env --env-file .env --profile app @args
}
```

**Linux · Bash**

```bash
zhiju_compose() {
    docker compose --env-file deploy/images.env --env-file .env --profile app "$@"
}
```

### 5. 构建、初始化、启动

两个系统共用以下命令。逐行执行，报错时先处理当前步骤。`config --quiet` 成功时通常无输出，它不能确认密钥有效。避免打印带私密值的完整配置。

```text
zhiju_compose config --quiet
zhiju_compose build api web worker
zhiju_compose up -d --wait postgres redis qdrant
```

存储服务就绪后，迁移数据库并在交互终端创建首个管理员。用户名以小写英文字母开头，只含小写英文字母、数字、下划线，共 3 至 64 位。密码 6 至 128 位，输入两遍，输入时不显示。已有管理员时跳过第二行。

```text
zhiju_compose run --rm --no-deps api python -m alembic -x env_file=/app/container.env upgrade head
zhiju_compose run --rm --no-deps api python -m zhiju.cli.init_admin --env-file /app/container.env
```

```text
zhiju_compose up -d --wait --no-build
zhiju_compose ps
```

应看到 postgres、redis、qdrant、api、worker、scheduler、web 七个服务运行。用部署机浏览器访问 [数据库检查](http://127.0.0.1:8080/api/health/database)，`status` 和 `database` 都应为 `ok`。这一步没有调用模型。打开[知据](http://127.0.0.1:8080/)，用刚刚创建的管理员登录，按[试用](#试用)发布第一份文档。远程服务器没有浏览器时，先按下一节设置访问入口。

## 让其他人访问

默认 Web 端口只绑定部署机的 `127.0.0.1`。同事电脑上的这个地址指向同事自己。只改 `WEB_PORT` 或把本机链接发给同事都无法跨机使用。

**已有 SSH 权限的个人临时使用**。默认开发配置下，在自己的电脑执行下方 [SSH 本地转发](https://man.openbsd.org/ssh.1#L)命令。把 `user@server` 改成服务器的 SSH 用户和主机名，末尾的 8080 与远端 `WEB_PORT` 一致。保持终端打开，在自己电脑访问 [http://127.0.0.1:18080/](http://127.0.0.1:18080/)，结束时按 Ctrl+C。

```text
ssh -N -L 127.0.0.1:18080:127.0.0.1:8080 user@server
```

**团队长期使用**。在内网或有身份验证的网关内配置团队域名和可信 HTTPS 证书。使用独立的生产数据目录与凭据，设置 `APP_ENV=production`，按上方步骤初始化生产实例。使用同机反向代理转发整个站点，页面和 `/api/` 必须同源。这里给出已有 HTTPS 站点、已限制访问范围、代理直接运行在宿主机上的 [Nginx 示例](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)，放在对应 `server` 内。上传上限按实际批量需求调整。

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header Connection "";
    proxy_set_header Authorization "";
    proxy_buffering off;
    proxy_read_timeout 330s;
    client_max_body_size 410m;
}
```

若网关使用自己的 Authorization 头，完成校验后移除该头，让站点使用自己的登录 Cookie。不要把存储端口开放给成员。检查代理配置后重载，在另一台获准的设备上用真实 HTTPS 网址注册并登录，刷新后确认仍在线。将这个网址和指南发给成员即可。**注册后能访问所有开放库并消耗模型额度**，请先限制入口再分享。

## 试用

新用户点「注册账号」，填写用户名和密码，点「注册并登录」即可直接以普通成员身份进入工作区。管理员可在「管理与运行 → 账号与知识库」管理角色或停用账号。文档上传仍需管理员审批。

任何能访问注册入口的人都可以创建账号，登录后即可阅读所有开放库的已发布内容并使用问答额度。部署时请将访问范围限定在受信任的网络或已有身份验证的网关内。

已有账号需要重置密码时，由管理员在账号行点「重置密码」，通过可信渠道交付新密码，并提醒本人登录后在「个人中心」改密。改密和重置都会撤销该账号全部登录会话。网页通过同源 `/api/` 使用 HttpOnly Cookie。生产模式需要 HTTPS，刷新不会延长 `SESSION_TTL_SECONDS` 规定的有效期。

管理员登录后在「文档管理」新建知识库，上传一份允许外发的 Markdown 文件。在「上传与审批」核对文件，选择新建文档或更新目标，按需填写产品版本，点「批准并入库」。系统会自动解析、建立索引并发布。含 OCR 的文件须先通过质量复核。左侧显示文档总数、可检索文档、处理中和失败任务，普通成员仅看自己的任务。旧版已解析的文件和网页快照仍需手动建立索引。

可以使用[星桥网关运维手册](examples/星桥网关运维手册.md)（虚构样例）。上传该文件并批准入库后，在「资料检索 → 筛选条件」选择「关键词检索」、关闭重排，检索 `HTTP 401`。在「知识问答」提问「星桥网关收到 HTTP 503 最多重试几次，每次等多久？」，点回答下方的文件名和行号核对原文。文档写明最多重试 3 次，每次等待 5 秒，首次请求另计。再追问「HTTP 401 也一样吗？」，应核对到不自动重试。

看到「已发布」后，用普通成员登录，在「知识问答」提问和点击引用。发送第一条消息时系统会自动创建对话。点击左侧历史标题可继续追问，窄屏下先展开「历史对话」。不希望保存本次问答时，请在发送之前点右上角「临时问答」。管理员可在「管理与运行 → 运行与反馈 → 管理操作审计」查看最近 50 条管理变更。

建立索引会将解析后的片段发给向量服务。向量或混合检索会发送检索词，启用重排时还会发送候选片段。生成服务会收到问题、选中的证据和适用的上下文。服务可能收费。缺少凭据时仍可登录管理，模型功能需配置后使用。

## 维护

日常启动或修改模型配置后执行 `zhiju_compose up -d --wait --no-build`，暂停用 `zhiju_compose stop`。容器按 `unless-stopped` 策略随 Docker 服务重启，手动停止后需再次启动。后台保存过的模型和维度优先于环境变量。更换向量地址、模型或维度后到「文档管理 → 文档列表」按当前配置重建索引。已有数据库改密码须同步变更数据库中的实际凭据。

- 查看 `zhiju_compose logs --tail 60 api worker scheduler web` 和「管理与运行」。API 存活检查为 `/api/health`，数据库连接检查为 `/api/health/database`。入库卡住时检查 Redis、worker 和 scheduler。上传完成后需审批、解析和索引发布才能检索。
- Web 服务通过 Nginx 转发 `/api/`，不对外暴露 API 容器端口。Nginx 覆盖转发来源头，API 信任内部代理。不要将不受信任的容器加入此网络。跨机器部署前需配置 HTTPS 和可信代理边界，保留 SSE 路由的 `proxy_buffering off`。外部端口冲突时修改 `WEB_PORT`。
- 日志每个容器最多保留 3 份、每份 10 MiB。运行记录和反馈的清理规则见[管理接口](../backend/README.md#管理模型配置与反馈)。不要输出展开后的 Compose 配置，其中包含密钥。
- 升级前先备份，保留旧代码、镜像标签、依赖清单和对应私有配置。为新版本选择新 `ZHIJU_TAG` 后构建三个镜像。在写入暂停期间执行上面的迁移命令，确认 `zhiju_compose run --rm --no-deps api python -m alembic -x env_file=/app/container.env current` 显示 `head` 后再启动应用。迁移失败时保留现场，用上一版镜像和可兼容的数据库重新启动。无法确认兼容时在新目录从备份恢复。

## 备份

### Windows 每日在线备份

[![日备份先生成受限保存的 ZIP，再恢复到隔离环境，确认权限、检索和引用后才切换](assets/restore.svg)](assets/restore.svg)

适用于本机 Compose 实例。宿主机需有[项目后端 Python 环境](environment.md)及 Docker CLI。确认 `.env` 中 `POSTGRES_HOST`、`POSTGRES_PORT`、`QDRANT_URL` 和 `DATA_ROOT` 指向此实例的本机端口和目录。运行服务期间即可备份。ZIP 包含原件、数据库、配置密钥和已发布及历史版本的向量，本身未加密。使用仓库外、仅当前账号和系统可读写的专用目录。异机存放时另行加密。

从仓库根目录激活项目 Python 环境后运行。以下示例使用新目录，已有受限目录可直接赋给 `$backupDir`。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$backupDir = (New-Item -ItemType Directory -Path '../.local/backups/daily').FullName
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent()
icacls $backupDir /inheritance:r /grant:r ("*" + $user.User.Value + ":(OI)(CI)F") '*S-1-5-18:(OI)(CI)F'
$py = (Get-Command python.exe).Source
$source = (Resolve-Path 'backend/src').Path
Push-Location $source
try { & $py -B -X utf8 -m zhiju.cli.backup save $backupDir } finally { Pop-Location }
```

首次验证后注册一次计划任务。使用当前 Windows 登录会话，电脑需开机且 Docker 可用。错过计划时间时尝试补跑，失败后每隔 10 分钟最多重试 3 次。可通过 `Get-ScheduledTaskInfo` 查看最近结果，0 表示成功。

```powershell
$taskName = 'ZhiJu-DailyBackup'
$action = New-ScheduledTaskAction -Execute (Join-Path (Split-Path $py) 'pythonw.exe') -WorkingDirectory $source -Argument ('-B -X utf8 -m zhiju.cli.backup save "' + $backupDir + '"')
$trigger = New-ScheduledTaskTrigger -Daily -At '03:00'
$account = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10) -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $account -Settings $options
Get-ScheduledTaskInfo -TaskName $taskName
```

每天生成 `zhiju-YYYY-MM-DD.zip`，同日成功后替换当日副本，按日期保留最近 7 个成功备份日。数据库导出和原件、向量清单共用同一只读快照。缺件、向量缺失或归档校验失败时不发布新包。仅轮换带本工具标记的日备份，升级前请将需要长期保留的副本另存。以最近成功包内 `backup-time.txt` 为恢复点，连续关机或任务失败时可能丢失超过一天的变更。

### 手工停机备份

只使用 Docker 的单机环境可以在维护窗口备份。把 `$data` 改为本实例 `DATA_ROOT` 的实际位置，使用仅管理员可访问的备份目录。确认没有活动的问答、上传、索引和删除任务，暂停其他写入程序。以下备份与恢复命令使用 PowerShell 7.4+。

```powershell
$dc = @('compose', '--env-file', 'deploy/images.env', '--env-file', '.env', '--profile', 'app')
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$data = (Resolve-Path '../.local/development').Path
$backup = Join-Path '../.local/backups' (Get-Date -Format 'yyyyMMdd-HHmmss')
New-Item -ItemType Directory -Path $backup -ErrorAction Stop | Out-Null
try {
    docker @dc stop web api scheduler worker qdrant
    docker @dc exec -T postgres sh -ec 'pg_dump -Fc --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$backup/database.dump"
    Copy-Item -LiteralPath "$data/files" -Destination "$backup/files" -Recurse
    tar -czf "$backup/qdrant.tar.gz" -C $data qdrant
    Copy-Item -LiteralPath '.env' -Destination "$backup/development.env"
    Copy-Item -LiteralPath 'deploy/images.env' -Destination $backup
} finally {
    docker @dc up -d --wait --no-build
}
```

PowerShell 7.4+ 才可在这里用 `>` 保留二进制输出。数据库包含账号、权限、会话、配置版本和文档记录，直接复制原件和索引目录时须暂停写入。Redis 只承担任务派发，由调度器根据数据库状态恢复。私有配置和数据库备份均含敏感信息。请一并保存实际版本的源码、OCR 资源和 tokenizer。Windows 挂载目录上的 Qdrant 原生在线快照可能下载成功却无法还原。日备份按片段导出向量，不依赖原生快照。

## 恢复到隔离位置

使用备份对应的代码、镜像和配置版本。先建立新的私有配置文件 `../.local/restore.env`，设置新的项目名、空数据目录、数据库名、独立凭据和未占用的 PostgreSQL、Redis、Qdrant、Web 宿主端口。确保 `QDRANT_URL` 指向独立实例的回环地址和新端口，`DATA_ROOT` 与下面的 `$target` 相同。恢复演练应清空外部模型凭据并将模型日预算设为 0。

日备份使用以下命令选取最新 ZIP，解压到新的受限目录。手工停机备份直接用对应的 `$backup` 目录，跳过解压。两种方式均从仓库根目录执行。

```powershell
$archive = (Get-ChildItem -LiteralPath $backupDir -File -Filter 'zhiju-????-??-??.zip' | Sort-Object Name -Descending | Select-Object -First 1).FullName
$backup = (New-Item -ItemType Directory -Path (Join-Path $backupDir 'restore-copy')).FullName
Expand-Archive -LiteralPath $archive -DestinationPath $backup
```

```powershell
$target = '../.local/restored'
if (Test-Path -LiteralPath $target) { throw '请指定未使用的恢复目录' }
New-Item -ItemType Directory -Path $target | Out-Null
$restore = @('compose', '-p', 'zhiju-restored', '--env-file', "$backup/images.env", '--env-file', '../.local/restore.env', '--profile', 'app')
Copy-Item -LiteralPath "$backup/files" -Destination "$target/files" -Recurse
$daily = Test-Path -LiteralPath "$backup/vectors.jsonl"
if (-not $daily) { tar -xzf "$backup/qdrant.tar.gz" -C $target }
docker @restore up -d --wait postgres redis qdrant
docker @restore cp "$backup/database.dump" postgres:/tmp/zhiju.dump
docker @restore exec -T postgres sh -ec 'pg_restore --single-transaction --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/zhiju.dump && rm /tmp/zhiju.dump'
if ($daily) {
    $config = (Resolve-Path '../.local/restore.env').Path
    Push-Location 'backend/src'
    try { & $py -B -X utf8 -m zhiju.cli.backup restore-vectors $archive --env-file $config } finally { Pop-Location }
}
docker @restore run --rm --no-deps api python -m alembic -x env_file=/app/container.env current
docker @restore up -d --wait --no-build
```

在恢复实例核对管理员和成员权限、原件、已发布文档、历史会话及引用，确认已删除内容不可见。可以用关键词检索核对命中。确认恢复结果后再决定切换，原目录保留供回退。同版本恢复向量数据不调用模型。如索引损坏，优先换用已验证的备份。相同配置重复建索引可能直接返回已发布代次，重新向量化需另行核对范围、时间和费用。
