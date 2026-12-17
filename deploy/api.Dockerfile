ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp PYTHONPATH=/app/backend/src
WORKDIR /app/backend
COPY requirements-linux.txt /tmp/requirements-linux.txt
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements-linux.txt

# API、迁移和首个管理员命令共用容器内地址。凭据只由部署环境注入。
RUN printf '%s\n' APP_ENV=production API_HOST=0.0.0.0 API_PORT=8000 \
    DATA_ROOT=/var/lib/zhiju POSTGRES_HOST=postgres REDIS_HOST=redis \
    QDRANT_URL=http://qdrant:6333 > /app/container.env
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/src ./src
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "zhiju", "--env-file", "/app/container.env", "--no-reload"]
