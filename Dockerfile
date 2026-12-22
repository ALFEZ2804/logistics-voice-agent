# Imagen del worker de voz para LiveKit Cloud. La web se despliega en Vercel (pyproject).

FROM python:3.12-slim

# libgomp1: runtime de onnxruntime usado por el retriever opcional de embeddings.
# ca-certificates: TLS.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# uv (gestor de entorno/deps).
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
RUN adduser --disabled-password --gecos "" --uid 10001 appuser

WORKDIR /app
# /app nace de root: sin esto, appuser no puede crear .venv en el `uv sync` posterior.
RUN chown appuser:appuser /app

# Deps primero (capa cacheable): solo lockfile + manifiesto.
COPY --chown=appuser:appuser pyproject.toml uv.lock README.md ./
COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser data ./data
USER appuser
ENV PYTHONUNBUFFERED=1
RUN uv sync --frozen --no-dev --extra voice

# LiveKit Cloud requires a fixed command that starts the worker directly.
CMD ["uv", "run", "--no-sync", "ops-agent", "start"]
