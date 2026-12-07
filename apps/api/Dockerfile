FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.5.14 /uv /uvx /bin/

WORKDIR /workspace

COPY pyproject.toml ./
COPY packages/tenant-core/pyproject.toml packages/tenant-core/pyproject.toml
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml

COPY packages/tenant-core packages/tenant-core
COPY apps/api apps/api
COPY apps/worker apps/worker

RUN uv sync --package connect-api --no-dev

EXPOSE 8000

CMD ["uv", "run", "--package", "connect-api", "uvicorn", "connect_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
