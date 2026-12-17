# 单机部署与恢复

从仓库根目录运行。使用 Linux 容器、Docker Compose v2.20.2 或更高版本以及 PowerShell 7.4 或更高版本。默认页面为 [http://127.0.0.1:8080/](http://127.0.0.1:8080/)，仅供本机访问。运行整套服务无需在宿主机安装 Node 或 Python。

## 初次启动

1. 从 [.env.example](../.env.example) 创建私有 `.env`，保留已有配置。填写不同的 `POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`QDRANT_API_KEY`。含特殊字符的值建议用单引号包围。每个实例使用独立的 `DATA_ROOT`，相对路径以仓库根目录为准。Linux 宿主机需让容器用户 10001 可写 `DATA_ROOT/files`。
2. 配置问答和向量服务的地址、密钥、模型名及 `EMBEDDING_DIMENSIONS`。确保维度与服务返回结果一致。重排和 OCR 按需打开。启用 OCR 前准备好只读模型目录 `OCR_MODELS_HOST_PATH`。提供 `CONTEXT_TOKENIZER_PATH` 时应指向可读的 tokenizer.json，空值使用保守估算。
3. 运行以下命令。先启动存储服务，再执行迁移和交互式管理员初始化。已有管理员时跳过初始化。

```powershell
$dc = @('compose', '--env-file', 'deploy/images.env', '--env-file', '.env', '--profile', 'app')
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
docker @dc config --quiet
docker @dc build api web worker
docker @dc up -d --wait postgres redis qdrant
docker @dc run --rm --no-deps api python -m alembic -x env_file=/app/container.env upgrade head
docker @dc run --rm --no-deps api python -m zhiju.cli.init_admin --env-file /app/container.env
docker @dc up -d --wait --no-build
docker @dc ps
Invoke-RestMethod http://127.0.0.1:8080/api/health/database -NoProxy
```

后续终端需重新定义 `$dc`。日常启动只需 `docker @dc up -d --wait --no-build`，暂停使用 `docker @dc stop`。容器按 `unless-stopped` 策略随 Docker 服务重启。手动停止后需再次启动。已发布的资料保存在宿主机，更新配置后应执行 `up -d` 重新创建受影响的容器。

## 试用

新用户点「注册账号」，填写用户名和密码，点「注册并登录」即可直接以普通成员身份进入工作区。管理员可在「管理与运行 → 账号与知识库」管理角色或停用账号。文档上传仍需管理员审批。

任何能访问注册入口的人都可以创建账号，登录后即可阅读所有开放库的已发布内容并使用问答额度。部署时请将访问范围限定在受信任的网络或已有身份验证的网关内。

已有账号需要重置密码时，由管理员在账号行点「重置密码」，通过可信渠道交付新密码，并提醒本人登录后在「个人中心」改密。改密和重置都会撤销该账号全部登录会话。网页通过同源 `/api/` 使用 HttpOnly Cookie。生产模式需要 HTTPS，刷新不会延长 `SESSION_TTL_SECONDS` 规定的有效期。

管理员登录后在「文档管理」新建知识库，上传一份允许外发的 Markdown 文件。在「上传与审批」核对文件，选择新建文档或更新目标，按需填写产品版本，点「批准并入库」。系统会自动解析、建立索引并发布。含 OCR 的文件须先通过质量复核。左侧显示文档总数、可检索文档、处理中和失败任务，普通成员仅看自己的任务。旧版已解析的文件和网页快照仍需手动建立索引。

看到「已发布」后，用普通成员登录，在「知识问答」提问和点击引用。发送第一条消息时系统会自动创建对话。点击左侧历史标题可继续追问，窄屏下先展开「历史对话」。不希望保存本次问答时，请在发送之前点右上角「临时问答」。管理员可在「管理与运行 → 运行与反馈 → 管理操作审计」查看最近 50 条管理变更。

建立索引会将解析后的片段发给向量服务。向量或混合检索会发送检索词，启用重排时还会发送候选片段。生成服务会收到问题、选中的证据和适用的上下文。服务可能收费。缺少凭据时仍可登录管理，模型功能需配置后使用。

## 维护

- 查看 `docker @dc logs --tail 60 api worker scheduler web` 和「管理与运行」。API 存活检查为 `/api/health`，数据库连接检查为 `/api/health/database`。入库卡住时检查 Redis、worker 和 scheduler。上传完成后需审批、解析和索引发布才能检索。
- Web 服务通过 Nginx 转发 `/api/`，不对外暴露 API 容器端口。Nginx 覆盖转发来源头，API 信任内部代理。不要将不受信任的容器加入此网络。跨机器部署前需配置 HTTPS 和可信代理边界，保留 SSE 路由的 `proxy_buffering off`。外部端口冲突时修改 `WEB_PORT`。
- 日志每个容器最多保留 3 份、每份 10 MiB。运行记录和反馈的清理规则见[管理接口](../backend/README.md#管理模型配置与反馈)。不要输出展开后的 Compose 配置，其中包含密钥。
- 升级前先备份，保留旧代码、镜像标签、依赖清单和对应私有配置。为新版本选择新 `ZHIJU_TAG` 后构建三个镜像。在写入暂停期间执行上面的迁移命令，确认 `docker @dc run --rm --no-deps api python -m alembic -x env_file=/app/container.env current` 显示 `head` 后再启动应用。迁移失败时保留现场，用上一版镜像和可兼容的数据库重新启动。无法确认兼容时在新目录从备份恢复。

## 备份

### Windows 每日在线备份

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

只使用 Docker 的单机环境可以在维护窗口备份。把 `$data` 改为本实例 `DATA_ROOT` 的实际位置，使用仅管理员可访问的备份目录。确认没有活动的问答、上传、索引和删除任务，暂停其他写入程序。执行前定义上面的 `$dc` 和两个错误处理变量。

```powershell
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
