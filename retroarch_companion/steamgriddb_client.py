"""SteamGridDB API v2 client for fetching alternative game grids, logos, and heroes."""

from __future__ import annotations

import threading
import urllib.parse
import weakref
from dataclasses import dataclass, field

import requests

from . import USER_AGENT
from .i18n import tr
from .libretro_client import ThreadSessionBox
from .screenscraper_client import ScreenScraperError, convert_to_png_bytes


class SteamGridDBError(Exception):
    """Error raised when querying or downloading from SteamGridDB."""


@dataclass(slots=True)
class SteamGridDBGame:
    """Search result from SteamGridDB with resolved media URLs."""

    game_id: int
    name: str
    types: list[str] = field(default_factory=list)
    boxart_url: str | None = None
    title_url: str | None = None
    snap_url: str | None = None

    @property
    def has_boxart(self) -> bool:
        return bool(self.boxart_url)

    @property
    def has_title(self) -> bool:
        return bool(self.title_url)

    @property
    def has_snap(self) -> bool:
        return bool(self.snap_url)

    def url_for(self, thumb_type: str) -> str | None:
        if thumb_type == "Named_Boxarts":
            return self.boxart_url
        if thumb_type == "Named_Titles":
            return self.title_url
        if thumb_type == "Named_Snaps":
            return self.snap_url
        raise ValueError(f"Unknown thumbnail type: {thumb_type}")


class SteamGridDBClient:
    """Minimal SteamGridDB API v2 client for searching games and downloading PNG assets."""

    BASE_URL = "https://www.steamgriddb.com/api/v2"

    def __init__(self, api_key: str = "", timeout: int = 20) -> None:
        self.api_key = api_key.strip()
        self.timeout = timeout
        self._lock = threading.RLock()
        self._token_version = 0
        self._init_thread_id = threading.get_ident()
        self._thread_local = threading.local()
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()
        self.session = requests.Session()
        self._sessions.add(self.session)
        self.update_api_key(self.api_key)

    def _apply_headers(self, sess: requests.Session, key: str) -> None:
        sess.headers["User-Agent"] = USER_AGENT
        if key:
            sess.headers["Authorization"] = f"Bearer {key}"
        else:
            sess.headers.pop("Authorization", None)

    def _get_session(self) -> requests.Session:
        with self._lock:
            key = self.api_key
            ver = self._token_version
        if (
            threading.get_ident() == self._init_thread_id
            or getattr(self.session.get, "__func__", None) is not requests.Session.get
        ):
            return self.session
        box = getattr(self._thread_local, "session_box", None)
        sess = box.session if box is not None else None
        sess_ver = getattr(self._thread_local, "token_version", -1)
        if sess is None:
            sess = requests.Session()
            self._apply_headers(sess, key)
            self._thread_local.session_box = ThreadSessionBox(sess)
            self._thread_local.token_version = ver
            with self._lock:
                self._sessions.add(sess)
        elif sess_ver != ver:
            self._apply_headers(sess, key)
            self._thread_local.token_version = ver
        return sess

    def close(self) -> None:
        """Close all tracked HTTP sessions."""
        with self._lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for sess in sessions:
            try:
                sess.close()
            except Exception:
                pass

    def update_api_key(self, api_key: str) -> None:
        with self._lock:
            self.api_key = api_key.strip()
            self._token_version += 1
            self._apply_headers(self.session, self.api_key)

    def is_configured(self) -> bool:
        with self._lock:
            return bool(self.api_key)

    def _get_json(
        self,
        path: str,
        params: dict[str, str] | None = None,
        allow_404: bool = False,
    ) -> dict:
        if not self.is_configured():
            raise SteamGridDBError(tr("API-ключ SteamGridDB не задан в Настройках."))
        url = f"{self.BASE_URL}{path}"
        try:
            resp = self._get_session().get(url, params=params, timeout=self.timeout)
            if allow_404 and resp.status_code == 404:
                return {"success": True, "data": []}
            if resp.status_code in (401, 403):
                raise SteamGridDBError(
                    tr(
                        "Ошибка авторизации SteamGridDB (HTTP {code}): проверьте API-ключ.",
                        code=resp.status_code,
                    )
                )
            if resp.status_code == 429:
                raise SteamGridDBError(tr("Превышен лимит запросов SteamGridDB (HTTP 429)."))
            resp.raise_for_status()
            payload = resp.json()
        except SteamGridDBError:
            raise
        except requests.RequestException as exc:
            raise SteamGridDBError(tr("Ошибка сети SteamGridDB: {error}", error=exc)) from exc
        except ValueError as exc:
            raise SteamGridDBError(tr("Некорректный JSON от SteamGridDB: {error}", error=exc)) from exc

        if not isinstance(payload, dict):
            raise SteamGridDBError(tr("Неожиданный формат ответа SteamGridDB."))
        if payload.get("success") is False:
            errs = payload.get("errors") or [tr("Неизвестная ошибка API")]
            raise SteamGridDBError(", ".join(str(e) for e in errs))
        return payload

    def search_games(self, query: str, limit: int = 15) -> list[SteamGridDBGame]:
        """Search SteamGridDB games by autocomplete query."""
        q = query.strip()
        if not q:
            return []
        encoded = urllib.parse.quote(q, safe="")
        data = self._get_json(f"/search/autocomplete/{encoded}")
        items = data.get("data")
        if not isinstance(items, list):
            return []
        results: list[SteamGridDBGame] = []
        for entry in items[:limit]:
            if not isinstance(entry, dict):
                continue
            gid = entry.get("id")
            name = str(entry.get("name") or "").strip()
            if gid is None or not name:
                continue
            try:
                game_id = int(gid)
            except (TypeError, ValueError):
                continue
            types_raw = entry.get("types")
            types_list = [str(t) for t in types_raw] if isinstance(types_raw, list) else []
            results.append(
                SteamGridDBGame(
                    game_id=game_id,
                    name=name,
                    types=types_list,
                )
            )
        return results

    def _first_asset_url(self, endpoint: str) -> str | None:
        data = self._get_json(endpoint, params={"limit": "5"}, allow_404=True)
        items = data.get("data")
        if not isinstance(items, list):
            return None
        for entry in items:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or entry.get("thumb") or "").strip()
            if url:
                return url
        return None

    def fetch_media_urls(
        self, game_id: int
    ) -> tuple[str | None, str | None, str | None]:
        """Fetch (boxart_grid_url, title_logo_url, snap_hero_url) for game_id."""
        boxart = self._first_asset_url(f"/grids/game/{game_id}")
        title = self._first_asset_url(f"/logos/game/{game_id}")
        snap = self._first_asset_url(f"/heroes/game/{game_id}")
        return boxart, title, snap

    def download_media_png(self, url: str) -> bytes:
        """Download image from CDN url without leaking API Authorization header."""
        try:
            resp = self._get_session().get(
                url,
                timeout=self.timeout,
                headers={"Authorization": None},
            )
            resp.raise_for_status()
            return convert_to_png_bytes(resp.content)
        except SteamGridDBError:
            raise
        except (requests.RequestException, ScreenScraperError, ValueError) as exc:
            raise SteamGridDBError(
                tr("Не удалось скачать изображение SteamGridDB: {error}", error=exc)
            ) from exc
