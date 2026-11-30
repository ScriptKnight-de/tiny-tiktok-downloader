"""Run gallery-dl for the likes and bookmarks timelines."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import signal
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
# seconds gallery-dl gets to exit after a cancel before it is killed (docker stop waits 10)
STOP_GRACE = 5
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
    # write a temporary file and rename it, so the state file is never half written
    tmp = settings.state_file.with_name(settings.state_file.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    os.replace(tmp, settings.state_file)


@contextlib.contextmanager
def _lock(settings: Settings):
    """Allow only one sync per archive; the lock vanishes with the process."""
    with open(settings.archive.with_name("sync.lock"), "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another sync is already running with this archive") from None
        yield


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, sig)


def _stop(proc: subprocess.Popen) -> None:
    """Terminate gallery-dl and its child processes, killing them if they do not exit."""
    _signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=STOP_GRACE)
    except subprocess.TimeoutExpired:
        pass
    _signal_group(proc, signal.SIGKILL)   # anything left, e.g. a child that ignored SIGTERM


def _stop_on_cancel(proc: subprocess.Popen, cancel: threading.Event,
                    finished: threading.Event) -> None:
    # runs in its own thread: gallery-dl can be silent for a long time
    while not finished.is_set():
        if cancel.wait(0.2):
            if not finished.is_set():
                _stop(proc)
            return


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
        if cancel is not None and cancel.is_set():
            return CANCELLED
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
            start_new_session=True,   # own process group, so all of it can be stopped
        )
        list_failed = False
        finished = threading.Event()
        if cancel is not None:
            threading.Thread(target=_stop_on_cancel, args=(proc, cancel, finished),
                             daemon=True).start()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                emit(line.rstrip("\n"))
                if LIST_FAILED.search(line):
                    list_failed = True
                if looks_like_auth_error(line):
                    state_auth.append(line.strip())
            code = proc.wait()
        finally:
            finished.set()
            if proc.poll() is None:   # we are leaving because of an error or Ctrl+C
                _stop(proc)
        cancelled = cancel is not None and cancel.is_set()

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
    if alert:
        emit = on_line or (lambda line: print(line, flush=True))
        for warning in notifier.insecure_warnings():
            emit(f"[notify][warning] {warning}")
    settings.archive.parent.mkdir(parents=True, exist_ok=True)
    # a dry run writes no state, so it may run next to a real sync
    with contextlib.nullcontext() if dry_run else _lock(settings):
        return _sync(settings, sources, full, dry_run, on_line, cancel, notifier, alert)


def _sync(settings, sources, full, dry_run, on_line, cancel, notifier, alert) -> int:
    try:
        settings.output_dir.mkdir(parents=True, exist_ok=True)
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
