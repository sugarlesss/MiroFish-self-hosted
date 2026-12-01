FROM node:22-bookworm-slim AS frontend
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN npm ci --prefix frontend
COPY locales ./locales
COPY frontend ./frontend
RUN npm run build --prefix frontend

FROM nginx:1.28-alpine AS web
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=frontend /app/frontend/dist /usr/share/nginx/html

FROM python:3.12-slim-bookworm AS backend-base
ENV PYTHONUNBUFFERED=1
WORKDIR /app/backend

FROM scratch AS wheels

FROM backend-base AS backend-deps
# psutil is built from source on ARM64 with the existing dependency lock.
RUN sed -i "s|http://deb.debian.org|https://deb.debian.org|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv --mount=type=bind,from=wheels,target=/wheels <<'SH'
set -eu
if [ -z "$(find /wheels -maxdepth 1 -name '*.whl' -print -quit)" ]; then
    uv sync --frozen --no-dev --no-install-project
    exit
fi

# Use local wheels only for versions already in the lock file.
uv export --quiet --frozen --no-dev --no-emit-project -o /tmp/requirements.txt
python - <<'PYTHON'
import re
from pathlib import Path

path = Path("/tmp/requirements.txt")
requirements = path.read_text()
for wheel in sorted(Path("/wheels").glob("*.whl")):
    name, version, *_ = wheel.name.split("-")
    package = name.lower().replace("_", "-")
    spec = re.escape(f"{package}=={version}")
    requirements, matches = re.subn(
        rf"(?m)^{spec}(?=\s|;|$)", f"{package} @ {wheel.as_uri()}", requirements
    )
    if matches != 1:
        raise SystemExit(f"Local wheel does not match one locked requirement: {wheel.name}")
path.write_text(requirements)
PYTHON
uv venv
uv pip sync --require-hashes /tmp/requirements.txt
SH

# Supply the OASIS token counters with the encodings from the locked tiktoken release.
ENV TIKTOKEN_CACHE_DIR=/app/tiktoken-cache
RUN .venv/bin/python -c 'import tiktoken; tiktoken.get_encoding("o200k_base"); tiktoken.get_encoding("cl100k_base")'

FROM backend-base AS api
COPY --from=backend-deps /app/backend/.venv ./.venv
COPY --from=backend-deps /app/tiktoken-cache /app/tiktoken-cache
ENV TIKTOKEN_CACHE_DIR=/app/tiktoken-cache
COPY backend ./
COPY locales /app/locales
RUN mkdir -p uploads logs
EXPOSE 5001
CMD [".venv/bin/python", "run.py", "--production"]
