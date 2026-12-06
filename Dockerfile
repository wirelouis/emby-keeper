# Browser libraries are static files; build them on the host architecture.
FROM --platform=$BUILDPLATFORM node:22-bookworm-slim AS web-assets
WORKDIR /ui
COPY scripts/build-web-assets.sh /ui/build-web-assets.sh
RUN sh /ui/build-web-assets.sh /out

FROM python:3.11-bookworm AS builder
WORKDIR /src
COPY . .
COPY --from=web-assets /out/ embykeeperweb/templates/assets/vendor/
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir -U pip setuptools wheel \
    && /opt/venv/bin/python -m pip install --no-cache-dir .

FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tzdata libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /src/scripts/docker-entrypoint.sh /entrypoint.sh
ENV TZ=Asia/Shanghai EK_IN_DOCKER=1 PATH="/opt/venv/bin:$PATH"
WORKDIR /app
RUN chmod +x /entrypoint.sh && touch config.toml
EXPOSE 1818
ENTRYPOINT ["/entrypoint.sh"]
