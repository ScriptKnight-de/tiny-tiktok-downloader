#!/usr/bin/env bash
# Refresh the pinned, hash-checked Python dependencies used by the Docker image and the AppImage.
# Needs uv (pip install uv). Review the diff, run the tests and release to ship the new versions.
set -euo pipefail
cd "$(dirname "$0")/.."
export UV_CUSTOM_COMPILE_COMMAND="packaging/update-lock.sh"

compile() { # output, extra arguments...
    local out="$1"; shift
    uv pip compile pyproject.toml packaging/build-requirements.in \
        --universal --python-version 3.10 --generate-hashes --upgrade --quiet -o "$out" "$@"
}

compile requirements-browser.lock --extra browser                    # Docker image
compile requirements.lock --constraint requirements-browser.lock     # AppImage (no browser)
