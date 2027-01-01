# The command runner: a separate container that holds no MallardBot data. See compose.yaml.
FROM python:3.15-slim AS runner
RUN apt-get update && apt-get install -y --no-install-recommends git make nodejs && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest
COPY app/sandbox.py /srv/sandbox.py
RUN mkdir -p /run/runner && chown 10001:10001 /run/runner && chmod 700 /run/runner
CMD ["python", "-I", "/srv/sandbox.py"]

FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MALLARDBOT_DATA_DIR=/data
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ app/
COPY static/ static/
RUN useradd --uid 10001 --create-home mallard && mkdir -p /data && mkdir -p /run/runner && chown mallard:mallard /data /run/runner && chmod 700 /run/runner
USER mallard
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-proxy-headers", "--timeout-graceful-shutdown", "5"]
