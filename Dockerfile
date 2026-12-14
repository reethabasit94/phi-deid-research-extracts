FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip wheel --wheel-dir /wheels .

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    DEID_HOME=/app DEID_DB=/data/warehouse.duckdb DEID_RELEASES=/releases
COPY --from=build /wheels /wheels
RUN pip install /wheels/*.whl && rm -rf /wheels && useradd --create-home svc
WORKDIR /app
COPY catalog ./catalog
COPY reference ./reference
COPY studies ./studies
USER svc
EXPOSE 8670
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8670/healthz')"
# DEID_KEYS comes from the secret store at runtime; it is never baked into the image
CMD ["deid", "serve", "--port", "8670"]
