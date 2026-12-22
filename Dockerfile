FROM node:22-bookworm-slim AS dashboard
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html ./
COPY web/src ./src
RUN npm run build

FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates calibre python3 && rm -rf /var/lib/apt/lists/* \
    && mkdir /state /downloads /app && chown 10001:10001 /state
ENV HOME=/state PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen
WORKDIR /app
COPY server/*.py ./server/
COPY server/SHELFBRIDGE-LICENSE ./server/
COPY --from=dashboard /ui/dist ./server/static/
USER 10001:10001
EXPOSE 8443 8080
ENTRYPOINT ["python3","/app/server/bridge.py"]
