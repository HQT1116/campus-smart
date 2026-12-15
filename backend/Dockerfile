ARG PYTHON_IMAGE=python:3.11-slim
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONNOUSERSITE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
ARG PIP_INDEX_URL=https://pypi.org/simple

COPY requirements.txt requirements-linux.lock.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements-linux.lock.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/.data/rag/chroma \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

# Optional CPU parser/reranker environment. Web dependencies stay in /usr/local.
FROM runtime AS local-rag
USER root
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-pdf.txt requirements-rerank.txt /tmp/rag-requirements/
RUN python -m venv /opt/rag \
    && /opt/rag/bin/pip install --index-url ${PIP_INDEX_URL} --upgrade pip \
    && /opt/rag/bin/pip install --index-url ${TORCH_INDEX_URL} 'torch>=2.6,<3' torchvision \
    && /opt/rag/bin/pip install --index-url ${PIP_INDEX_URL} -r /tmp/rag-requirements/requirements-pdf.txt -r /tmp/rag-requirements/requirements-rerank.txt \
    && /opt/rag/bin/pip check
USER appuser

# The default build remains the smaller HTTP-provider runtime.
FROM runtime AS default
