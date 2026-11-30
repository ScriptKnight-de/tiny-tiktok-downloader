# Debian, not Alpine: Playwright's browser does not run on musl
FROM python:3.13-slim

LABEL org.opencontainers.image.title="tiny-tiktok-downloader" \
      org.opencontainers.image.description="Daily sync of media from liked and saved TikTok videos" \
      org.opencontainers.image.source="https://github.com/ScriptKnight-de/tiny-tiktok-downloader" \
      org.opencontainers.image.authors="ScriptKnight" \
      de.scriptknight.donate="https://ko-fi.com/scriptknight"

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/data \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    XDG_CACHE_HOME=/data/cache

# libatomic1: needed by the Node.js that Playwright ships, without it "playwright install" exits 127
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tzdata ca-certificates libatomic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md requirements-browser.lock ./
COPY src ./src
# the headless browser reads the list of saved videos (see gdl.py)
# only the locked, hash-checked versions (refresh with packaging/update-lock.sh)
RUN pip install --require-hashes -r requirements-browser.lock \
    && pip install --no-deps --no-build-isolation . \
    && pip check \
    && HOME=/root XDG_CACHE_HOME=/root/.cache playwright install --with-deps --only-shell chromium \
    && rm -rf /app/src /root/.cache /var/lib/apt/lists/*

# Defaults for container paths; override via compose/.env
ENV TIKTOK_COOKIES=/config/cookies.txt \
    TINY_TIKTOK_DOWNLOADER_OUTPUT_DIR=/downloads \
    TINY_TIKTOK_DOWNLOADER_ARCHIVE=/data/archive.sqlite3

COPY DONATE.md /usr/share/doc/tiny-tiktok-downloader/DONATE.md

RUN mkdir -p /data /downloads /config && chmod 777 /data
VOLUME ["/data", "/downloads"]

ENTRYPOINT ["tiny-tiktok-downloader"]
CMD ["daemon"]
