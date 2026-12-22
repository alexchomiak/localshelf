FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates calibre python3 && rm -rf /var/lib/apt/lists/* \
    && mkdir /state /downloads /app && chown 10001:10001 /state
ENV HOME=/state PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen
WORKDIR /app
COPY server/*.py ./server/
USER 10001:10001
EXPOSE 8443
ENTRYPOINT ["python3","/app/server/bridge.py"]
