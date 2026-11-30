import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tiny_tiktok_downloader import sync as s
from tiny_tiktok_downloader import timer
from tiny_tiktok_downloader.config import Settings
from tiny_tiktok_downloader.notify import Notifier
from tiny_tiktok_downloader.progress import Progress


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "c.txt").write_text("")
    return Settings(tmp_path / "c.txt", tmp_path / "out", tmp_path / "state" / "a.sqlite3", "me")


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1][0] != "Z"
    except FileNotFoundError:
        return False


# silent process with a child of its own that also ignores SIGTERM
STUBBORN = """
import signal, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c",
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(30)"],
    stdout=subprocess.PIPE)
child.stdout.readline()
print("pid", child.pid, flush=True)
time.sleep(30)
"""


def test_cancel_stops_silent_process_and_its_children(settings, monkeypatch):
    monkeypatch.setattr(s, "GALLERY_DL", [sys.executable, "-c", STUBBORN])
    monkeypatch.setattr(s, "STOP_GRACE", 1)
    cancel, lines = threading.Event(), []

    def on_line(line):
        lines.append(line)
        if line.startswith("pid "):
            threading.Timer(0.3, cancel.set).start()

    began = time.monotonic()
    assert s.sync(settings, ("likes",), cancel=cancel, on_line=on_line) == s.CANCELLED
    assert time.monotonic() - began < 8
    child = int(next(line for line in lines if line.startswith("pid ")).split()[1])
    time.sleep(0.3)
    assert not alive(child)
    assert not settings.state_file.exists()      # not marked as backfilled


def test_cancel_before_start_runs_nothing(settings, monkeypatch):
    monkeypatch.setattr(s, "GALLERY_DL", ["/nonexistent"])
    cancel = threading.Event()
    cancel.set()
    assert s.sync(settings, cancel=cancel, on_line=lambda line: None) == s.CANCELLED


def test_error_while_reading_stops_the_process(settings, monkeypatch):
    monkeypatch.setattr(s, "GALLERY_DL", [sys.executable, "-c",
                        "import os, time; print(os.getpid(), flush=True); time.sleep(30)"])
    pids = []

    def on_line(line):
        if line.isdigit():
            pids.append(int(line))
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        s.sync(settings, ("likes",), on_line=on_line)
    assert pids and not alive(pids[0])


def test_second_sync_is_refused_but_dry_run_is_not(settings, monkeypatch):
    monkeypatch.setattr(s, "GALLERY_DL", [sys.executable, "-c", "pass"])
    settings.archive.parent.mkdir(parents=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
         "fcntl.flock(f, fcntl.LOCK_EX); print(flush=True); time.sleep(30)",
         str(settings.archive.with_name("sync.lock"))], stdout=subprocess.PIPE)
    try:
        holder.stdout.readline()
        with pytest.raises(ValueError, match="already running"):
            s.sync(settings, on_line=lambda line: None)
        assert s.sync(settings, dry_run=True, on_line=lambda line: None) == 0
    finally:
        holder.kill()
        holder.wait()
    assert s.sync(settings, on_line=lambda line: None) == 0     # lock died with its process


def test_state_write_is_atomic(settings, monkeypatch):
    settings.archive.parent.mkdir(parents=True)
    s._save_state(settings, {"a": 1})
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("crash")))
    with pytest.raises(OSError):
        s._save_state(settings, {"a": 2})
    assert s._load_state(settings) == {"a": 1}


def test_plain_http_alert_targets_are_named_without_their_url():
    warnings = Notifier(gotify_url="HTTP://h/secret", gotify_token="tok", ntfy_url="https://n/t",
                        webhook_url="http://h/message?token=abc").insecure_warnings()
    assert len(warnings) == 2 and "Gotify" in warnings[0] and "webhook" in warnings[1]
    assert not any(x in " ".join(warnings) for x in ("secret", "tok=", "abc"))
    assert Notifier(webhook_url="https://h").insecure_warnings() == []
    progress = Progress()
    progress.feed("[notify][warning] " + warnings[0])
    assert progress.downloaded == 0


@pytest.mark.parametrize("bad", ["99:99", "24:00", "4", "04:00\nExecStart=x", ""])
def test_install_timer_rejects_bad_time_before_writing(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(timer, "UNIT_DIR", tmp_path / "units")
    with pytest.raises(ValueError):
        timer.install_timer(bad, enable=False)
    assert not (tmp_path / "units").exists()


def test_install_timer_normalizes_time(tmp_path, monkeypatch):
    monkeypatch.setattr(timer, "UNIT_DIR", tmp_path)
    timer.install_timer(" 4:5", enable=False)
    assert "OnCalendar=*-*-* 04:05:00" in (tmp_path / "tiny-tiktok-downloader.timer").read_text()
