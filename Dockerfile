# syntax=docker/dockerfile:1.7
# Keep the two dependency trees independent of application source.
FROM node:22-bookworm-slim AS dashboard-deps
WORKDIR /ui
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM dashboard-deps AS dashboard
COPY web/index.html ./
COPY web/src ./src
RUN npm run build

# Extract the Debian CLI and its Python modules without installing the desktop
# application's browser, graphics drivers, multimedia stack or build tools.
FROM debian:trixie-slim AS calibre-cli
WORKDIR /packages
RUN set -eux; \
    apt-get update; \
    apt-get download calibre calibre-bin; \
    for deb in *.deb; do dpkg-deb -x "$deb" /extract; done; \
    cd /extract; \
    mkdir -p /cli; \
    cp -a --parents usr/bin/calibredb usr/bin/calibre-parallel usr/lib/calibre usr/share/calibre \
        usr/share/doc/calibre usr/share/doc/calibre-bin /cli; \
    cd /cli/usr; \
    rm -rf share/calibre/content-server share/calibre/mathjax share/calibre/viewer.js \
        share/calibre/builtin_recipes.zip lib/calibre/calibre/gui2; \
    rm -rf /extract /packages/*.deb /var/lib/apt/lists/*

FROM debian:trixie-slim AS runtime-deps
ENV HOME=/state PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates openssl python3 libpython3.13 libicu76 libstemmer0d libuchardet0 \
        libpodofo0.9.8t64 poppler-utils \
        python3-apsw python3-bs4 python3-css-parser python3-cssselect python3-dateutil \
        python3-html5-parser python3-html5lib python3-lxml python3-lxml-html-clean \
        python3-mechanize python3-msgpack python3-pil python3-pycryptodome \
        python3-regex python3-xxhash python3-jwt python3-cryptography; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir /state /downloads /app; chown 10001:10001 /state

FROM runtime-deps AS runtime
COPY --from=calibre-cli /cli/ /
WORKDIR /app
USER 10001:10001
EXPOSE 8443 8080
ENTRYPOINT ["python3","/app/server/bridge.py"]
# Put the smallest, most frequently changed payload last.
COPY server/SHELFBRIDGE-LICENSE ./server/
COPY --link --from=dashboard /ui/dist /app/server/static/
COPY --link server/*.py /app/server/
