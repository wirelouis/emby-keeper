# syntax=docker/dockerfile:1
# Static Web assets are independent of application code and the target CPU.
FROM --platform=$BUILDPLATFORM node:22-bookworm-slim AS web-assets
WORKDIR /ui
COPY scripts/build-web-assets.sh /ui/build-web-assets.sh
RUN sh /ui/build-web-assets.sh /out

# Heavy Python dependencies (OCR, OpenCV, ONNX, NumPy) only change when the
# dependency list or base image changes. Keep this venv free of our app code.
FROM python:3.11-bookworm AS dependencies
WORKDIR /deps
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir -U pip setuptools wheel \
    && /opt/venv/bin/python -m pip install --no-cache-dir -r requirements.txt

# Build just the application wheel using the already-installed build tools.
FROM dependencies AS app-wheel
WORKDIR /src
COPY pyproject.toml requirements.txt README.md LICENSE MANIFEST.in ./
COPY embykeeper/ embykeeper/
COPY embykeeperweb/ embykeeperweb/
COPY --from=web-assets /out/ embykeeperweb/templates/assets/vendor/
RUN /opt/venv/bin/python -m pip wheel --no-deps --no-build-isolation --no-cache-dir --wheel-dir /wheels .

FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tzdata libgomp1 \
    && rm -rf /var/lib/apt/lists/*
# Do not copy the app-wheel stage's venv: that would merge the frequently
# changing app with the large dependency layer again.
COPY --from=dependencies /opt/venv /opt/venv
# The wheel is a temporary build mount, not an extra image layer.
RUN --mount=type=bind,from=app-wheel,source=/wheels,target=/wheels,ro \
    /opt/venv/bin/python -m pip install --no-index --no-deps --no-cache-dir /wheels/*.whl \
    && /opt/venv/bin/python -m pip check
COPY --chmod=755 scripts/docker-entrypoint.sh /entrypoint.sh
ENV TZ=Asia/Shanghai EK_IN_DOCKER=1 PATH="/opt/venv/bin:$PATH"
WORKDIR /app
RUN touch config.toml
EXPOSE 1818
ENTRYPOINT ["/entrypoint.sh"]
