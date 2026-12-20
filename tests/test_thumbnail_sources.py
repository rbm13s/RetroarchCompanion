"""Tests for thumbnail source routing, GitHub small-batch limits, and rate-limit handling."""

from __future__ import annotations

import os
from pathlib import Path

import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import PNG_MAGIC, LibretroClient, RateLimitError, RepoIndex
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.workers import MAX_UNAUTHENTICATED_GITHUB_FILES, DownloadWorker

_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication([])
        return _QAPP
    _QAPP = inst  # type: ignore[assignment]
    return _QAPP


def test_app_config_thumbnail_source_validation_and_persistence(tmp_path: Path) -> None:
    cfg_path = tmp_path / "cfg.json"
    cfg = AppConfig(thumbnail_source="libretro")
    cfg.save(cfg_path)
    loaded = AppConfig.load(cfg_path)
    assert loaded.thumbnail_source == "libretro"

    cfg_path.write_text('{"thumbnail_source": "invalid_value"}', encoding="utf-8")
    assert AppConfig.load(cfg_path).thumbnail_source == "auto"


def test_libretro_client_source_routing_negative_cache_and_rate_limit(
    tmp_path: Path, monkeypatch
) -> None:
    client = LibretroClient(cache_dir=tmp_path / "cache")
    fake_png = PNG_MAGIC + b"\x00\x00\x00\rIHDR"

    class _Resp:
        def __init__(self, status: int, content: bytes = b"", headers: dict | None = None):
            self.status_code = status
            self.content = content
            self.headers = headers or {}

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                err = requests.HTTPError(f"HTTP {self.status_code}")
                err.response = self  # type: ignore[assignment]
                raise err

    # 1. Offline mode never hits network
    calls: list[str] = []

    class _FakeSess:
        def get(self, url, **_kw):
            calls.append(url)
            if url == "https://thumbnails.libretro.com/":
                return _Resp(503)
            return _Resp(200, fake_png)

    monkeypatch.setattr(client, "_get_session", lambda: _FakeSess())
    client.thumbnail_source = "offline"
    assert client.download_preview_bytes("Nintendo_-_SNES", "Named_Snaps", "Mario") is None
    assert calls == []

    # 2. Libretro-only mode never falls back to GitHub when CDN is down
    client.thumbnail_source = "libretro"
    assert client.download_preview_bytes("Nintendo_-_SNES", "Named_Snaps", "Mario") is None
    assert all("raw.githubusercontent.com" not in u for u in calls)

    # 3. Auto mode falls back to GitHub when CDN is down and caches 404s
    calls.clear()
    raw_calls = 0

    def _fake_raw_missing(*_a, **_kw):
        nonlocal raw_calls
        raw_calls += 1
        return None

    monkeypatch.setattr(client, "_fetch_raw_png", _fake_raw_missing)
    monkeypatch.setattr(client, "_fetch_wayback_png", lambda *_a, **_kw: None)
    monkeypatch.setattr("retroarch_companion.libretro_client.time.sleep", lambda _s: None)
    client.thumbnail_source = "auto"
    assert client.download_preview_bytes("Nintendo_-_SNES", "Named_Snaps", "Missing") is None
    assert client.download_preview_bytes("Nintendo_-_SNES", "Named_Snaps", "Missing") is None
    assert raw_calls == 1

    # 4. HTTP 429 from raw.githubusercontent.com raises RateLimitError
    def _fake_raw_429(*_a, **_kw):
        resp = _Resp(429, headers={"Retry-After": "60"})
        resp.raise_for_status()

    monkeypatch.setattr(client, "_fetch_raw_png", _fake_raw_429)
    try:
        client.download_preview_bytes("Nintendo_-_SNES", "Named_Snaps", "Blocked")
        raise AssertionError("Expected RateLimitError")
    except RateLimitError as exc:
        assert "429" in str(exc)


def _make_playlist(tmp_path: Path, count: int) -> tuple[PlaylistInfo, RepoIndex]:
    pl_name = "Nintendo - Super Nintendo Entertainment System"
    games = [
        GameEntry(
            label=f"Game {i:03d}",
            sanitized_name=f"Game {i:03d}",
            path=f"/roms/snes/Game {i:03d}.sfc",
            playlist_name=pl_name,
            core_path="DETECT",
            core_name="DETECT",
            crc32="",
            db_name=f"{pl_name}.lpl",
        )
        for i in range(count)
    ]
    pl = PlaylistInfo(
        name=pl_name,
        file_path=tmp_path / "playlists" / f"{pl_name}.lpl",
        games=games,
        repo_name="Nintendo_-_Super_Nintendo_Entertainment_System",
    )
    snaps = {f"Game {i:03d}" for i in range(count)}
    idx = RepoIndex(
        repo_name=pl.repo_name,
        branch="master",
        snaps=snaps,
        titles=set(),
        boxarts=set(),
        all_names=sorted(snaps),
        fetched_at=1.0,
    )
    return pl, idx


def test_download_worker_caps_unauthenticated_github_batch_to_40_and_stops_on_429(
    tmp_path: Path, monkeypatch
) -> None:
    _ensure_qapp()
    pl, idx = _make_playlist(tmp_path, 55)
    from retroarch_companion.matcher import GameMatcher

    matcher = GameMatcher(idx)
    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        enabled_types=["Named_Snaps"],
        github_token="",
        thumbnail_source="auto",
        download_workers=4,
    )
    client = LibretroClient(cache_dir=tmp_path / "cache")
    client.thumbnail_source = "auto"
    monkeypatch.setattr(client, "libretro_cdn_available", lambda: False)

    downloaded: list[str] = []

    def _fake_dl(_repo, _ttype, stem, dest: Path, branch="master", on_github_request=None):
        if on_github_request is not None:
            on_github_request()
        downloaded.append(stem)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(PNG_MAGIC + b"ok")
        return True

    monkeypatch.setattr(client, "download_thumbnail", _fake_dl)

    worker = DownloadWorker(
        client,
        cfg,
        [(pl, list(range(55)))],
        ["Named_Snaps"],
        existing_matchers={pl.repo_name: matcher},
    )
    summaries = []
    worker.finished_summary.connect(summaries.append)
    worker.run()
    assert len(summaries) == 1
    s = summaries[0]
    assert s.downloaded_files == MAX_UNAUTHENTICATED_GITHUB_FILES
    assert s.batch_limit_reached == MAX_UNAUTHENTICATED_GITHUB_FILES
    assert len(downloaded) == MAX_UNAUTHENTICATED_GITHUB_FILES

    # With GitHub token, all 55 files download without truncation
    downloaded.clear()
    cfg_tok = AppConfig(
        retroarch_dir=str(tmp_path),
        enabled_types=["Named_Snaps"],
        github_token="ghp_testtoken123",
        thumbnail_source="auto",
    )
    worker2 = DownloadWorker(
        client,
        cfg_tok,
        [(pl, list(range(55)))],
        ["Named_Snaps"],
        existing_matchers={pl.repo_name: matcher},
    )
    summaries2 = []
    worker2.finished_summary.connect(summaries2.append)
    worker2.run()
    assert summaries2[0].downloaded_files == 15
    assert summaries2[0].skipped_existing == 40
    assert summaries2[0].batch_limit_reached == 0

    # RateLimitError stops batch cleanly and sets summary.rate_limited
    def _raise_429(*_a, **_kw):
        raise RateLimitError("HTTP 429")

    monkeypatch.setattr(client, "download_thumbnail", _raise_429)
    worker3 = DownloadWorker(
        client,
        cfg_tok,
        [(pl, [0, 1, 2])],
        ["Named_Snaps"],
        overwrite=True,
        existing_matchers={pl.repo_name: matcher},
    )
    summaries3 = []
    worker3.finished_summary.connect(summaries3.append)
    worker3.run()
    assert summaries3[0].rate_limited is True


def test_download_worker_offline_mode_skips_network(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    pl, _idx = _make_playlist(tmp_path, 3)
    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        enabled_types=["Named_Snaps"],
        thumbnail_source="offline",
    )
    client = LibretroClient(cache_dir=tmp_path / "cache")
    client.thumbnail_source = "offline"
    monkeypatch.setattr(
        client,
        "get_repo_index",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Should not hit network")),
    )
    worker = DownloadWorker(client, cfg, [(pl, [0, 1, 2])], ["Named_Snaps"])
    summaries = []
    worker.finished_summary.connect(summaries.append)
    worker.run()
    assert summaries[0].downloaded_files == 0
    assert summaries[0].errors


def test_cdn_empty_index_detected_as_unavailable() -> None:
    class _R:
        def __init__(self, code: int, text: str):
            self.status_code = code
            self.text = text

    empty_apache = (
        "<html><head><title>Index of /</title></head><body><h1>Index of /</h1>"
        '<table><tr><th><a href="?C=N;O=D">Name</a></th></tr>'
        "<tr><th colspan='5'><hr /></th></tr>"
        "<tr><th colspan='5'><hr /></th></tr></table></body></html>"
    )
    populated_apache = (
        "<html><head><title>Index of /</title></head><body><h1>Index of /</h1>"
        '<table><tr><td><a href="Nintendo%20-%20Nintendo%2064/">N64/</a></td></tr></table>'
        "</body></html>"
    )
    assert LibretroClient._is_usable_cdn_root_response(_R(200, empty_apache)) is False
    assert LibretroClient._is_usable_cdn_root_response(_R(200, populated_apache)) is True
    assert LibretroClient._is_usable_cdn_root_response(_R(503, "")) is False


def test_runtime_github_fallback_budget_enforced_even_if_cdn_probe_lies(
    tmp_path: Path, monkeypatch
) -> None:
    _ensure_qapp()
    pl, idx = _make_playlist(tmp_path, 55)
    from retroarch_companion.matcher import GameMatcher

    matcher = GameMatcher(idx)
    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        enabled_types=["Named_Snaps"],
        github_token="",
        thumbnail_source="auto",
        download_workers=1,
    )
    client = LibretroClient(cache_dir=tmp_path / "cache")
    client.thumbnail_source = "auto"
    # Simulate a false-positive CDN root probe (200 OK) while actual images fall back to GitHub
    monkeypatch.setattr(client, "libretro_cdn_available", lambda: True)

    gh_calls = 0

    def _fake_dl(_repo, _ttype, _stem, dest: Path, branch="master", on_github_request=None):
        nonlocal gh_calls
        if on_github_request is not None:
            on_github_request()
        gh_calls += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(PNG_MAGIC + b"ok")
        return True

    monkeypatch.setattr(client, "download_thumbnail", _fake_dl)
    worker = DownloadWorker(
        client,
        cfg,
        [(pl, list(range(55)))],
        ["Named_Snaps"],
        existing_matchers={pl.repo_name: matcher},
    )
    summaries = []
    worker.finished_summary.connect(summaries.append)
    worker.run()
    assert gh_calls == MAX_UNAUTHENTICATED_GITHUB_FILES
    assert summaries[0].downloaded_files == MAX_UNAUTHENTICATED_GITHUB_FILES
    assert summaries[0].batch_limit_reached == MAX_UNAUTHENTICATED_GITHUB_FILES
    assert summaries[0].cancelled is False


def test_wayback_cdx_parse_and_unlimited_mirror_routing(
    tmp_path: Path, monkeypatch
) -> None:
    _ensure_qapp()
    fake_png = PNG_MAGIC + b"\x00\x00\x00\rIHDR"

    # Parse CDX rows prefers newer timestamp for same decoded stem
    rows = [
        ["original", "timestamp"],
        [
            "http://thumbnails.libretro.com/Nintendo%20-%20Nintendo%2064/Named_Snaps/Super%20Mario%2064%20%28USA%29.png",
            "20180813145346",
        ],
        [
            "https://thumbnails.libretro.com/Nintendo%20-%20Nintendo%2064/Named_Snaps/Super%20Mario%2064%20(USA).png",
            "20260924010154",
        ],
    ]
    parsed = LibretroClient._parse_wayback_cdx_rows(rows)
    assert "Super Mario 64 (USA)" in parsed
    assert parsed["Super Mario 64 (USA)"][0] == "20260924010154"

    # Verify Wayback mirror serves PNG without touching on_github_request (no 40-file cap!)
    client = LibretroClient(cache_dir=tmp_path / "cache")
    client.thumbnail_source = "auto"
    client._cdn_available = False
    client._wayback_mem[("Nintendo_-_Nintendo_64", "Named_Snaps")] = parsed

    requested_urls: list[str] = []

    class _Resp:
        def __init__(self, status: int, content: bytes):
            self.status_code = status
            self.content = content

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    class _FakeSess:
        def get(self, url, **_kw):
            requested_urls.append(url)
            return _Resp(200, fake_png)

    monkeypatch.setattr(client, "_get_session", lambda: _FakeSess())
    gh_used = 0

    def _on_gh():
        nonlocal gh_used
        gh_used += 1

    dest = tmp_path / "out.png"
    assert (
        client.download_thumbnail(
            "Nintendo_-_Nintendo_64",
            "Named_Snaps",
            "Super Mario 64 (USA)",
            dest,
            on_github_request=_on_gh,
        )
        is True
    )
    assert dest.read_bytes() == fake_png
    assert client.last_download_source == "web_archive"
    assert gh_used == 0
    assert requested_urls[0].startswith("https://web.archive.org/web/20260924010154id_/")

    # wayback-only mode never falls back to GitHub when image is missing
    client.thumbnail_source = "wayback"
    monkeypatch.setattr(
        client,
        "_fetch_raw_png",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Must not call GitHub")),
    )
    assert (
        client.download_thumbnail(
            "Nintendo_-_Nintendo_64",
            "Named_Snaps",
            "Nonexistent Game",
            tmp_path / "miss.png",
            on_github_request=_on_gh,
        )
        is False
    )
    assert gh_used == 0

    # All 55 files served from Wayback complete without hitting the 40-file GitHub cap
    pl, idx = _make_playlist(tmp_path, 55)
    from retroarch_companion.matcher import GameMatcher

    matcher = GameMatcher(idx)
    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        enabled_types=["Named_Snaps"],
        github_token="",
        thumbnail_source="auto",
        download_workers=2,
    )
    client2 = LibretroClient(cache_dir=tmp_path / "cache2")
    client2.thumbnail_source = "auto"
    client2._cdn_available = False
    monkeypatch.setattr(client2, "_fetch_wayback_png", lambda *_a, **_kw: fake_png)
    worker = DownloadWorker(
        client2,
        cfg,
        [(pl, list(range(55)))],
        ["Named_Snaps"],
        existing_matchers={pl.repo_name: matcher},
    )
    summaries = []
    worker.finished_summary.connect(summaries.append)
    worker.run()
    assert summaries[0].downloaded_files == 55
    assert summaries[0].batch_limit_reached == 0


def test_github_only_mode_and_settings_labels(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    from retroarch_companion.ui.settings_dialog import SettingsDialog

    cfg = AppConfig(thumbnail_source="github")
    cfg_path = tmp_path / "cfg.json"
    cfg.save(cfg_path)
    assert AppConfig.load(cfg_path).thumbnail_source == "github"

    # github-only mode skips CDN and Wayback completely
    client = LibretroClient(cache_dir=tmp_path / "cache")
    client.thumbnail_source = "github"
    client._cdn_available = False
    monkeypatch.setattr(
        client,
        "_fetch_wayback_png",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Must not call Wayback")),
    )
    fake_png = PNG_MAGIC + b"\x00\x00\x00\rIHDR"
    monkeypatch.setattr(client, "_fetch_raw_png", lambda *_a, **_kw: fake_png)
    monkeypatch.setattr("retroarch_companion.libretro_client.time.sleep", lambda _s: None)
    dest = tmp_path / "gh.png"
    assert client.download_thumbnail("Nintendo_-_Nintendo_64", "Named_Snaps", "Mario", dest) is True
    assert client.last_download_source == "github"

    # SettingsDialog lists all 5 sources with status/hints in parentheses
    dlg = SettingsDialog(cfg, client)
    try:
        items = {
            dlg.source_combo.itemData(i): dlg.source_combo.itemText(i)
            for i in range(dlg.source_combo.count())
        }
        assert set(items) == {"auto", "libretro", "wayback", "github", "offline"}
        assert "offline" in items["libretro"].lower()
        assert "(" in items["wayback"] and ")" in items["wayback"]
        assert "(" in items["github"] and ")" in items["github"]
    finally:
        dlg.close()
