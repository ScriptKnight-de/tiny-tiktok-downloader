#!/usr/bin/env bash
# Build dist/tiny-tiktok-downloader-<version>-x86_64.AppImage
# Bundles a relocatable CPython (with Tk) + the app. Needs: bash, curl, tar, sha256sum.
# Both downloads are pinned to a version and verified against a SHA-256 below.
set -euo pipefail

PBS_TAG=20261110
PBS_FILE="cpython-3.13.18+${PBS_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PBS_SHA256=f2d2199eb25880e07863b391cf7124e7ffa1338b0d65600dfcec117c4223a7fb
AIT_VERSION=1.9.1
AIT_SHA256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build/appimage"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
OUT="$ROOT/dist/tiny-tiktok-downloader-${VERSION}-x86_64.AppImage"

fetch() { # url file sha256
    if [ ! -f "$2" ] || ! echo "$3  $2" | sha256sum -c --quiet 2>/dev/null; then
        curl -fsSL "$1" -o "$2"
        echo "$3  $2" | sha256sum -c --quiet
    fi
}

mkdir -p "$BUILD/cache" "$ROOT/dist"
rm -rf "$BUILD/AppDir"
mkdir -p "$BUILD/AppDir/opt"

fetch "https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/${PBS_FILE//+/%2B}" \
      "$BUILD/cache/python.tar.gz" "$PBS_SHA256"
fetch "https://github.com/AppImage/appimagetool/releases/download/${AIT_VERSION}/appimagetool-x86_64.AppImage" \
      "$BUILD/cache/appimagetool" "$AIT_SHA256"
chmod +x "$BUILD/cache/appimagetool"

tar -xzf "$BUILD/cache/python.tar.gz" -C "$BUILD/AppDir/opt"      # -> opt/python
PY="$BUILD/AppDir/opt/python/bin/python3"
# only the locked, hash-checked versions (refresh with packaging/update-lock.sh)
"$PY" -m pip install --quiet --no-warn-script-location --no-cache-dir --require-hashes -r "$ROOT/requirements.lock"
"$PY" -m pip install --quiet --no-warn-script-location --no-cache-dir --no-deps --no-build-isolation "$ROOT"
"$PY" -m pip check
# the app never runs pip, and the old libraries it bundles would ship with every AppImage
"$PY" -m pip uninstall --quiet --yes pip
"$PY" -c "import tkinter, gallery_dl, tiny_tiktok_downloader"                 # sanity check
find "$BUILD/AppDir/opt/python" -name __pycache__ -type d -prune -exec rm -rf {} +

install -m755 "$ROOT/packaging/AppRun" "$BUILD/AppDir/AppRun"
install -m644 "$ROOT/packaging/tiny-tiktok-downloader.desktop" "$BUILD/AppDir/tiny-tiktok-downloader.desktop"
install -m644 "$ROOT/packaging/tiny-tiktok-downloader.svg" "$BUILD/AppDir/tiny-tiktok-downloader.svg"
install -Dm644 "$ROOT/DONATE.md" "$BUILD/AppDir/usr/share/doc/tiny-tiktok-downloader/DONATE.md"
install -Dm644 "$ROOT/packaging/tiny-tiktok-downloader.desktop" \
    "$BUILD/AppDir/usr/share/applications/tiny-tiktok-downloader.desktop"
install -Dm644 "$ROOT/packaging/tiny-tiktok-downloader.appdata.xml" \
    "$BUILD/AppDir/usr/share/metainfo/tiny-tiktok-downloader.appdata.xml"
ln -sf tiny-tiktok-downloader.svg "$BUILD/AppDir/.DirIcon"

ARCH=x86_64 "$BUILD/cache/appimagetool" --appimage-extract-and-run --no-appstream "$BUILD/AppDir" "$OUT"
echo "built: $OUT"
