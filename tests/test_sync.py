import json

import pytest

from tiny_tiktok_downloader import sync as s
from tiny_tiktok_downloader.config import Settings, load_env_files


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "c.txt", tmp_path / "out", tmp_path / "state" / "a.sqlite3", "me")


def test_source_urls(settings):
    assert s.source_url("likes", settings) == "https://www.tiktok.com/@me/liked"
    assert s.source_url("bookmarks", settings) == "https://www.tiktok.com/@me/saved"


def test_config_archive_outside_output_and_modes(settings):
    full = s.build_config("likes", settings, incremental=False)["extractor"]
    inc = s.build_config("likes", settings, incremental=True)["extractor"]
    assert full["archive"] == str(settings.archive)
    assert full["tiktok"]["skip"] is True
    assert inc["tiktok"]["skip"] == f"abort:{s.ABORT_AFTER}"
    assert full["tiktok"]["directory"] == ["likes"]


def test_sources_do_not_share_archive_keys(settings):
    prefixes = {s.build_config(src, settings, False)["extractor"]["tiktok"]["archive-prefix"]
                for src in s.SOURCES}
    assert len(prefixes) == len(s.SOURCES)


@pytest.mark.parametrize("source, incremental", [("likes", True), ("bookmarks", False)])
def test_old_state_only_redoes_bookmarks_backfill(settings, monkeypatch, source, incremental):
    settings.archive.parent.mkdir(parents=True)
    settings.state_file.write_text(json.dumps({source: {"backfilled": True}}))
    monkeypatch.setattr(s, "GALLERY_DL", [__import__("sys").executable, "-c", "pass"])
    lines = []
    s.run_source(source, settings, on_line=lines.append)
    assert ("incremental" in lines[0]) is incremental
    lines.clear()
    s.run_source(source, settings, on_line=lines.append)
    assert "incremental" in lines[0]


def test_backfill_state_switches_to_incremental(settings, monkeypatch):
    settings.archive.parent.mkdir(parents=True)
    monkeypatch.setattr(s, "GALLERY_DL", [__import__("sys").executable, "-c", "pass"])
    s.run_source("likes", settings)
    assert json.loads(settings.state_file.read_text())["likes"]["backfilled"] is True
    seen = {}
    real = s.build_config
    monkeypatch.setattr(s, "build_config",
                        lambda src, st, inc: seen.setdefault("inc", inc) and real(src, st, inc) or real(src, st, inc))
    s.run_source("likes", settings)
    assert seen["inc"] is True


def test_failed_run_does_not_mark_backfilled(settings, monkeypatch):
    settings.archive.parent.mkdir(parents=True)
    monkeypatch.setattr(s, "GALLERY_DL", [__import__("sys").executable, "-c", "raise SystemExit(4)"])
    s.run_source("likes", settings)
    assert not settings.state_file.exists()


@pytest.mark.parametrize("before", [{}, {"backfilled": True, "prefix": "tiktok-bookmarks"}])
def test_failed_list_is_a_failure_despite_exit_0(settings, monkeypatch, before):
    settings.archive.parent.mkdir(parents=True)
    settings.state_file.write_text(json.dumps({"bookmarks": before} if before else {}))
    line = ("[tiktok][error] https://www.tiktok.com/@me: failed to retrieve "
            "user/collect/item_list page 1")
    monkeypatch.setattr(s, "GALLERY_DL", [__import__("sys").executable, "-c", f"print({line!r})"])
    assert s.run_source("bookmarks", settings) == 1
    assert "backfilled" not in json.loads(settings.state_file.read_text()).get("bookmarks", {})


def test_retried_page_is_not_a_failure():
    assert not s.LIST_FAILED.search(
        "[tiktok][warning] https://www.tiktok.com/@me: failed to retrieve "
        "user/collect/item_list page 1")


def test_cookie_file_is_never_written(settings):
    assert s.build_config("likes", settings, False)["extractor"]["cookies-update"] is False


def test_env_file_does_not_override(tmp_path, monkeypatch):
    f = tmp_path / "env"
    f.write_text("# c\nX_USERNAME='fromfile'\nX_FOO=bar\n")
    monkeypatch.setenv("TIKTOK_USERNAME", "fromenv")
    monkeypatch.delenv("X_FOO", raising=False)
    load_env_files([f])
    import os
    assert os.environ["TIKTOK_USERNAME"] == "fromenv" and os.environ["X_FOO"] == "bar"
    monkeypatch.delenv("X_FOO")


def test_auth_error_detection():
    from tiny_tiktok_downloader.notify import looks_like_auth_error as f

    assert f("[tiktok][error] AuthRequired: login needed")
    assert f("[tiktok][error] HttpError: '403 Forbidden'")
    assert not f("downloads/likes/name_403_1.mp4")
    assert not f("[tiktok][info] Requesting https://www.tiktok.com/@a/liked")
