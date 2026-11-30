# Debian, not Alpine: Playwright (the client for the browser container) does not support musl
FROM python:3.13-slim

LABEL org.opencontainers.image.title="tiny-tiktok-downloader" \
      org.opencontainers.image.description="Daily sync of media from liked and saved TikTok videos" \
      org.opencontainers.image.source="https://github.com/ScriptKnight-de/tiny-tiktok-downloader" \
      org.opencontainers.image.authors="ScriptKnight" \
      de.scriptknight.donate="https://ko-fi.com/scriptknight"

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/data \
    XDG_CACHE_HOME=/data/cache

# libatomic1: needed by the Node.js that Playwright ships, without it Playwright exits 127
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tzdata ca-certificates libatomic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md requirements-browser.lock ./
COPY src ./src
# only the locked, hash-checked versions (refresh with packaging/update-lock.sh).
# No browser here: it runs in its own container, see docker-compose.yml.
# pip is removed afterwards: the app never runs it, and the old libraries it bundles would
# otherwise ship (and be reported as vulnerable) with every image
RUN pip install --require-hashes -r requirements-browser.lock \
    && pip install --no-deps --no-build-isolation . \
    && pip check \
    && pip uninstall -y pip \
    && rm -rf /app/src /root/.cache

# Defaults for container paths and the browser; override via compose/.env
ENV TIKTOK_COOKIES=/config/cookies.txt \
    TIKTOK_BROWSER_URL=http://browser:9222 \
    TINY_TIKTOK_DOWNLOADER_OUTPUT_DIR=/downloads \
    TINY_TIKTOK_DOWNLOADER_ARCHIVE=/data/archive.sqlite3

COPY DONATE.md /usr/share/doc/tiny-tiktok-downloader/DONATE.md

RUN mkdir -p /data /downloads /config && chmod 777 /data
VOLUME ["/data", "/downloads"]

ENTRYPOINT ["tiny-tiktok-downloader"]
CMD ["daemon"]
