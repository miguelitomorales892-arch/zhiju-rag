@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
title 知据 - 本地启动
set "dc=docker compose --env-file deploy/images.env --env-file .env --profile app"

echo [1/4] 检查 Docker 和本地配置
docker compose version >nul 2>&1 || goto docker_error
docker info --format "{{.OSType}}" 2>nul | findstr /b linux >nul || goto docker_error
if exist .env goto configured
if exist "..\.local\development\postgres" goto existing_data
if exist "..\.local\development\files" goto existing_data

echo 首次启动需要联网下载镜像。请按提示配置模型，也可以暂时跳过。
for /f "tokens=2 delims==" %%I in ('findstr /b "PYTHON_IMAGE=" deploy\images.env') do set "setup_image=%%I"
docker run --rm -it --network none -v "%CD%:/project" -w /project "%setup_image%" python -B deploy/setup_local.py || goto failed

:configured
%dc% config --quiet || goto failed
rem 有现成的应用容器时，直接恢复服务并应用 .env 的变化。
for /f %%I in ('%dc% ps --all --quiet api') do goto resume

echo [2/4] 构建知据并启动存储服务，首次下载可能需要几分钟
%dc% build api web worker || goto failed
%dc% up -d --wait postgres redis qdrant || goto failed

echo [3/4] 初始化数据库和管理员
%dc% run --rm --no-deps api python -m alembic -x env_file=/app/container.env upgrade head || goto failed
%dc% run --rm --no-deps api python -m zhiju.cli.init_admin --env-file /app/container.env --if-needed || goto failed
goto launch

:resume
if defined DATA_ROOT goto launch
if exist "..\.local\development\postgres" goto launch
findstr /b /l /c:"DATA_ROOT=../.local/development" .env >nul || goto launch
echo 已有应用容器，但找不到原来的数据目录。请将项目移回原位置，或按部署手册恢复数据。
goto stop

:launch
echo [4/4] 启动知据，等待网页就绪
%dc% up -d --wait --no-build || goto failed
set "address="
for /f %%I in ('%dc% port web 80') do set "address=%%I"
if not defined address goto failed
echo 知据已启动，请访问 http://%address%/
if not "%ZHIJU_NO_BROWSER%"=="1" start "" "http://%address%/"
popd
exit /b 0

:docker_error
echo 请安装并启动 Docker Desktop，切换到 Linux 容器，使用 Compose v2.20.2 或更高版本。
goto stop

:existing_data
echo 检测到原有数据，但缺少 .env。请先恢复与数据配套的 .env，或换到独立目录安装。
goto stop

:failed
echo 启动未完成。请查看上方错误，检查网络、端口或 .env，修复后再次双击。详见 docs\deployment.md。
:stop
popd
pause
exit /b 1
