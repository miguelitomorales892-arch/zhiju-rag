ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
COPY deploy/worker-runtime-requirements.txt /tmp/worker-requirements.txt
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r /tmp/worker-requirements.txt
COPY --chown=10001:10001 backend/src /app/backend/src
WORKDIR /app/backend/src
USER 10001:10001
CMD ["python", "-m", "zhiju.tasks.worker", "worker"]
