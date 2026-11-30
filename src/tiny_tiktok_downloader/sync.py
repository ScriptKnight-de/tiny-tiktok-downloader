"""Run gallery-dl for the likes and bookmarks timelines."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

from .config import Settings
from .notify import Notifier, cookie_warning, looks_like_auth_error

# default sync order
SOURCES = ("likes", "bookmarks")
# After the first complete run, stop a source after this many consecutive
# already-archived files (timelines are newest-first).
ABORT_AFTER = 30
CANCELLED = 130
# gallery-dl archive key prefix per source. Each needs its own, otherwise a video that
# is both liked and saved only ever lands in likes/. Likes keep gallery-dl's default so
# existing archives stay valid.
ARCHIVE_PREFIX = {"likes": "tiktok", "bookmarks": "tiktok-bookmarks"}

# gallery-dl only logs this when a post list cannot be loaded and still exits with 0
LIST_FAILED = re.compile(r"\[error\] .*failed to retrieve \S+ page \d+")

# Command used to run gallery-dl (overridable in tests)
GALLERY_DL = [sys.executable, "-m", "tiny_tiktok_downloader.gdl"]


def source_url(source: str, settings: Settings) -> str:
    # TikTok's "Liked" tab is /liked; the "Favorites" (saved) tab is /saved
    page = "saved" if source == "bookmarks" else "liked"
    return f"https://www.tiktok.com/@{settings.username}/{page}"


def build_config(source: str, settings: Settings, incremental: bool) -> dict:
    return {
        "extractor": {
            "cookies": str(settings.cookies),
            # never write the cookie file back; it is mounted read-only in Docker
            "cookies-update": False,
            "archive": str(settings.archive),
            "tiktok": {
                "archive-prefix": ARCHIVE_PREFIX[source],
                "base-directory": str(settings.output_dir),
                "directory": [source],
                "filename": "{user}_{id}_{num}.{extension}",
                "videos": True,
                "photos": True,
                "audio": False,
                "skip": f"abort:{ABORT_AFTER}" if incremental else True,
            },
        }
    }


def _load_state(settings: Settings) -> dict:
    try:
        return json.loads(settings.state_file.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(settings: Settings, state: dict) -> None:
    settings.state_file.write_text(json.dumps(state, indent=2))


def run_source(
    source: str,
    settings: Settings,
    full: bool = False,
    dry_run: bool = False,
    on_line: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    state_auth: list[str] | None = None,
) -> int:
    if state_auth is None:
        state_auth = []
    emit = on_line or (lambda line: print(line, flush=True))
    state = _load_state(settings)
    done = state.get(source, {})
    # a backfill made with another archive prefix skipped files, so it has to be redone
    current = done.get("prefix", "tiktok") == ARCHIVE_PREFIX[source]
    incremental = bool(done.get("backfilled")) and current and not full
    cfg = build_config(source, settings, incremental)

    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "gallery-dl.json"
        cfg_path.write_text(json.dumps(cfg))
        cmd = [*GALLERY_DL, "--config-ignore", "--config-json", str(cfg_path)]
        if dry_run:
            cmd.append("--simulate")
        cmd.append(source_url(source, settings))
        emit(f"[{source}] {'incremental' if incremental else 'full backfill'} run")
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        cancelled = list_failed = False
        assert proc.stdout is not None
        for line in proc.stdout:
            emit(line.rstrip("\n"))
            if LIST_FAILED.search(line):
                list_failed = True
            if looks_like_auth_error(line):
                state_auth.append(line.strip())
            if cancel is not None and cancel.is_set():
                cancelled = True
                proc.terminate()
                break
        try:
            code = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait()

    if cancelled:
        return CANCELLED
    if list_failed:
        code = code or 1
        emit(f"[{source}] failed: TikTok did not return the complete list")
        # Posts older than the failed page may be missing, and an incremental run could
        # stop before reaching them, so the next run has to scan everything again.
        if not dry_run and state.get(source, {}).pop("backfilled", None):
            _save_state(settings, state)
    elif code == 0 and not dry_run:
        state.setdefault(source, {}).update(backfilled=True, prefix=ARCHIVE_PREFIX[source])
        _save_state(settings, state)
    return code


def sync(
    settings: Settings,
    sources=SOURCES,
    full=False,
    dry_run=False,
    on_line: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    notifier: Notifier | None = None,
) -> int:
    notifier = notifier if notifier is not None else Notifier.from_env()
    alert = notifier.enabled and not dry_run
    try:
        settings.output_dir.mkdir(parents=True, exist_ok=True)
        settings.archive.parent.mkdir(parents=True, exist_ok=True)
        if not settings.cookies.is_file():
            raise ValueError(f"cookies file not found: {settings.cookies}")
        worst, auth_lines, failed = 0, [], []
        for source in sources:
            code = run_source(source, settings, full, dry_run, on_line, cancel, auth_lines)
            if code == CANCELLED:
                return CANCELLED
            if code:
                failed.append(f"{source} (exit {code})")
            worst = max(worst, code)
    except Exception as exc:
        if alert:
            notifier.send("sync crashed", str(exc))
        raise
    if alert:
        _report(settings, notifier, worst, failed, auth_lines)
    return worst


def _report(settings: Settings, notifier: Notifier, worst: int, failed: list[str],
            auth_lines: list[str]) -> None:
    state = _load_state(settings)
    if auth_lines:
        notifier.send("login expired", "gallery-dl was rejected, the session cookie is no longer "
                      "valid. Export a fresh cookies.txt.\n" + auth_lines[-1][:300])
        state["alert"] = "auth"
    elif worst:
        notifier.send("sync failed", "Failed: " + ", ".join(failed))
        state["alert"] = "failed"
    else:
        warn = cookie_warning(settings.cookies, notifier.warn_days)
        if warn:
            notifier.send("cookie expiring", warn, priority=4)
        if state.get("alert"):
            notifier.send("sync recovered", "The last sync finished without errors.", priority=3)
            state.pop("alert")
    _save_state(settings, state)
