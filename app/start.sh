#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

compose() {
    docker compose --env-file deploy/images.env --env-file .env --profile app "$@"
}

echo '[1/4] 检查 Docker 和本地配置'
if ! docker compose version >/dev/null 2>&1 || [[ $(docker info --format '{{.OSType}}' 2>/dev/null) != linux ]]; then
    echo '请启动 Docker，确认能运行 Linux 容器并安装 Compose v2.20.2 或更高版本。' >&2
    exit 1
fi
if [[ ! -e .env ]]; then
    if [[ -d ../.local/development/postgres || -d ../.local/development/files ]]; then
        echo '检测到原有数据，但缺少 .env。请先恢复与数据配套的 .env，或换到独立目录安装。' >&2
        exit 1
    fi
    echo '首次启动需要联网下载镜像。请按提示配置模型，也可以暂时跳过。'
    setup_image=$(sed -n 's/^PYTHON_IMAGE=//p' deploy/images.env)
    docker run --rm -it --network none --user "$(id -u):$(id -g)" \
        -v "$PWD:/project" -w /project "$setup_image" python -B deploy/setup_local.py
fi

compose config --quiet
api_container=$(compose ps --all --quiet api)
if [[ -z $api_container ]]; then
    echo '[2/4] 构建知据并启动存储服务，首次下载可能需要几分钟'
    compose build api web worker
    compose up -d --wait postgres redis qdrant
    # Linux 首次挂载时 Docker 会创建 root 所有的空目录，只调整这个空目录本身。
    compose run --rm -T --no-deps --user 0 --entrypoint sh api -ec '
        dir=/var/lib/zhiju/files
        if [ -z "$(ls -A "$dir")" ]; then chown 10001:10001 "$dir"; fi
    '
    echo '[3/4] 初始化数据库和管理员'
    compose run --rm --no-deps api python -m alembic -x env_file=/app/container.env upgrade head
    compose run --rm --no-deps api python -m zhiju.cli.init_admin --env-file /app/container.env --if-needed
elif [[ -z ${DATA_ROOT:-} && ! -d ../.local/development/postgres ]] && grep -Fxq 'DATA_ROOT=../.local/development' .env; then
    echo '已有应用容器，但找不到原来的数据目录。请将项目移回原位置，或按部署手册恢复数据。' >&2
    exit 1
fi

echo '[4/4] 启动知据，等待网页就绪'
compose up -d --wait --no-build
address=$(compose port web 80)
url="http://$address/"
echo "知据已启动，请访问 $url"
if [[ ${ZHIJU_NO_BROWSER:-0} != 1 && -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]] && command -v xdg-open >/dev/null; then
    xdg-open "$url" >/dev/null 2>&1 &
fi
