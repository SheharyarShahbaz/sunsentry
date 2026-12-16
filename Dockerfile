FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/app/.venv/bin:$PATH \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    MPLBACKEND=Agg
WORKDIR /home/user/app

# dependencies first (cached between builds)
COPY --chown=user pyproject.toml uv.lock .python-version README.md ./
COPY --chown=user src ./src
RUN uv sync --frozen --no-dev

# web API, preloaded demo results and the built website
COPY --chown=user api ./api
COPY --chown=user web/dist ./web/dist

EXPOSE 10000
# Render sets PORT (default 10000); other hosts can set their own.
CMD ["sh", "-c", "uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
