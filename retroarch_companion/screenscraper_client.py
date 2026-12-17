"""Client for ScreenScraper API v2 search and thumbnail downloads."""

from __future__ import annotations

import logging
import re
import threading
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QImage

from . import APP_SHORT_NAME, USER_AGENT
from .i18n import tr
from .libretro_client import PNG_MAGIC, ThreadSessionBox, write_bytes_atomic

logger = logging.getLogger(__name__)

SCREENSCRAPER_SEARCH_URL = "https://api.screenscraper.fr/api2/jeuRecherche.php"
_SECRET_QUERY_RE = re.compile(
    r"((?:devid|devpassword|ssid|sspassword)=)([^&\s'\"]+)",
    re.IGNORECASE,
)


def _redact_secrets(text: str) -> str:
    return _SECRET_QUERY_RE.sub(r"\1***", text)


SCREENSCRAPER_SYSTEMS: list[tuple[str, str]] = [
    ("", "Все платформы"),
    ("75", "Arcade (MAME / FBNeo)"),
    ("56", "Sega Naomi"),
    ("53", "Sammy Atomiswave"),
    ("23", "Sega Dreamcast"),
    ("57", "Sony PlayStation"),
    ("58", "Sony PlayStation 2"),
    ("61", "Sony PSP"),
    ("1", "Sega Mega Drive / Genesis"),
    ("2", "Sega Master System"),
    ("21", "Sega Game Gear"),
    ("20", "Sega Mega-CD / Sega CD"),
    ("19", "Sega 32X"),
    ("3", "Nintendo NES"),
    ("4", "Super Nintendo (SNES)"),
    ("9", "Nintendo Game Boy"),
    ("10", "Nintendo Game Boy Color"),
    ("12", "Nintendo Game Boy Advance"),
    ("14", "Nintendo 64"),
    ("15", "Nintendo DS"),
    ("13", "Nintendo GameCube"),
    ("26", "Atari 2600"),
    ("40", "Atari 5200"),
    ("41", "Atari 7800"),
    ("28", "Atari Lynx"),
    ("27", "Atari Jaguar"),
    ("31", "PC Engine / TurboGrafx-16"),
    ("114", "PC Engine CD / TurboGrafx-CD"),
    ("142", "SNK Neo Geo"),
]

_PLAYLIST_TO_SS_SYSTEM: dict[str, str] = {
    "autobleem": "57",
    "sony - playstation": "57",
    "sony - playstation 2": "58",
    "sony - playstation portable": "61",
    "sammy - atomiswave": "53",
    "sega - dreamcast": "23",
    "sega - mega drive - genesis": "1",
    "sega - master system - mark iii": "2",
    "sega - game gear": "21",
    "sega - mega-cd - sega cd": "20",
    "sega - 32x": "19",
    "nintendo - nintendo entertainment system": "3",
    "nintendo - super nintendo entertainment system": "4",
    "nintendo - game boy": "9",
    "nintendo - game boy color": "10",
    "nintendo - game boy advance": "12",
    "nintendo - nintendo 64": "14",
    "nintendo - nintendo ds": "15",
    "nintendo - gamecube": "13",
    "atari - 2600": "26",
    "atari - 5200": "40",
    "atari - 7800": "41",
    "atari - lynx": "28",
    "atari - jaguar": "27",
    "nec - pc engine - turbografx 16": "31",
    "nec - pc engine cd - turbografx-cd": "114",
    "snk - neo geo": "142",
    "fbneo - arcade games": "75",
    "mame": "75",
}

_BOXART_TYPE_ORDER = ("box-2D", "box-2D-front", "box-3D", "flyer", "marquee")
_BEZEL_TYPE_ORDER = ("bezel-16-9", "bezel-4-3")
_NAME_REGION_ORDER = ("us", "wor", "eu", "ss", "jp", "en")
_MEDIA_REGION_BASE_ORDER = ("us", "wor", "eu", "ss", "jp")


class ScreenScraperError(Exception):
    """Error raised when querying or downloading from ScreenScraper."""


@dataclass(slots=True)
class ScreenScraperMedia:
    """Single media asset returned by ScreenScraper."""

    media_type: str
    url: str
    region: str = ""
    fmt: str = ""


@dataclass(slots=True)
class ScreenScraperGame:
    """Parsed game search result from ScreenScraper."""

    game_id: str
    title: str
    system_id: str
    system_name: str
    snap_url: str | None = None
    title_url: str | None = None
    boxart_url: str | None = None
    bezel_url: str | None = None
    medias: list[ScreenScraperMedia] = field(default_factory=list)

    @property
    def has_snap(self) -> bool:
        return bool(self.snap_url)

    @property
    def has_title(self) -> bool:
        return bool(self.title_url)

    @property
    def has_boxart(self) -> bool:
        return bool(self.boxart_url)

    @property
    def has_bezel(self) -> bool:
        return bool(self.bezel_url)

    def url_for(self, thumb_type: str) -> str | None:
        if thumb_type == "Named_Snaps":
            return self.snap_url
        if thumb_type == "Named_Titles":
            return self.title_url
        if thumb_type == "Named_Boxarts":
            return self.boxart_url
        raise ValueError(f"Unknown thumbnail type: {thumb_type}")


def guess_screenscraper_system_id(playlist_name: str) -> str:
    """Guess ScreenScraper system ID for a playlist, or '' for broad/arcade search."""
    return _PLAYLIST_TO_SS_SYSTEM.get(playlist_name.strip().casefold(), "")


def convert_to_png_bytes(raw: bytes) -> bytes:
    """Return PNG bytes, converting JPEG/WebP/other image formats via QImage if needed."""
    if not raw:
        raise ScreenScraperError(tr("Получен пустой ответ от сервера изображений"))
    if raw.startswith(PNG_MAGIC):
        return raw

    img = QImage()
    if not img.loadFromData(raw) or img.isNull():
        raise ScreenScraperError(
            tr("Не удалось декодировать изображение (неподдерживаемый формат)")
        )

    ba = QByteArray()
    buf = QBuffer(ba)
    if not buf.open(QIODevice.OpenModeFlag.WriteOnly):
        raise ScreenScraperError(tr("Не удалось открыть буфер для конвертации в PNG"))
    try:
        if not img.save(buf, "PNG"):
            raise ScreenScraperError(tr("Ошибка кодирования изображения в PNG"))
    finally:
        buf.close()
    png_bytes = bytes(ba)
    if not png_bytes.startswith(PNG_MAGIC):
        raise ScreenScraperError(tr("Конвертированный файл не является PNG"))
    return png_bytes


def _normalize_pref_region(preferred_region: str | None) -> str | None:
    if not preferred_region:
        return None
    mapping = {
        "usa": "us",
        "us": "us",
        "europe": "eu",
        "eu": "eu",
        "eur": "eu",
        "japan": "jp",
        "jp": "jp",
        "jpn": "jp",
        "world": "wor",
        "wor": "wor",
    }
    return mapping.get(preferred_region.strip().lower(), preferred_region.strip().lower())


def _region_rank(region: str, preferred_code: str | None) -> int:
    reg = (region or "").strip().lower()
    if preferred_code and reg == preferred_code:
        return 0
    if reg in _MEDIA_REGION_BASE_ORDER:
        return 1 + _MEDIA_REGION_BASE_ORDER.index(reg)
    return 100


def _pick_best_title(noms: Any) -> str:
    if isinstance(noms, dict):
        noms = [noms]
    if not isinstance(noms, list):
        return ""
    best_title = ""
    best_rank = 999
    for item in noms:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        reg = str(item.get("region") or "").strip().lower()
        rank = _NAME_REGION_ORDER.index(reg) if reg in _NAME_REGION_ORDER else 100
        if rank < best_rank:
            best_rank = rank
            best_title = text
    return best_title


def _pick_media_url(
    medias: list[ScreenScraperMedia],
    type_priority: tuple[str, ...],
    preferred_code: str | None,
) -> str | None:
    candidates: list[tuple[int, int, str]] = []
    for m in medias:
        if m.media_type in type_priority and m.url:
            type_rank = type_priority.index(m.media_type)
            reg_rank = _region_rank(m.region, preferred_code)
            candidates.append((type_rank, reg_rank, m.url))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2]


class ScreenScraperClient:
    """HTTP client for ScreenScraper API v2."""

    def __init__(
        self,
        dev_id: str = "",
        dev_password: str = "",
        user_id: str = "",
        user_password: str = "",
        soft_name: str = APP_SHORT_NAME,
        timeout: int = 25,
    ) -> None:
        self._lock = threading.RLock()
        self._init_thread_id = threading.get_ident()
        self._thread_local = threading.local()
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()
        self.dev_id = dev_id.strip()
        self.dev_password = dev_password.strip()
        self.user_id = user_id.strip()
        self.user_password = user_password.strip()
        self.soft_name = soft_name.strip() or APP_SHORT_NAME
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self._sessions.add(self.session)

    def _get_session(self) -> requests.Session:
        if (
            threading.get_ident() == self._init_thread_id
            or getattr(self.session.get, "__func__", None) is not requests.Session.get
        ):
            return self.session
        box = getattr(self._thread_local, "session_box", None)
        if box is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": USER_AGENT})
            box = ThreadSessionBox(sess)
            self._thread_local.session_box = box
            with self._lock:
                self._sessions.add(sess)
        return box.session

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

    def update_credentials(
        self,
        dev_id: str,
        dev_password: str,
        user_id: str,
        user_password: str,
        soft_name: str = APP_SHORT_NAME,
    ) -> None:
        with self._lock:
            self.dev_id = dev_id.strip()
            self.dev_password = dev_password.strip()
            self.user_id = user_id.strip()
            self.user_password = user_password.strip()
            self.soft_name = soft_name.strip() or APP_SHORT_NAME

    def is_configured(self) -> bool:
        """Return True if mandatory developer credentials are configured."""
        with self._lock:
            return bool(self.dev_id and self.dev_password)

    def _redact(self, text: str) -> str:
        redacted = _redact_secrets(text)
        with self._lock:
            secrets = (self.dev_password, self.user_password)
        for secret in secrets:
            if secret and len(secret) >= 3:
                redacted = redacted.replace(secret, "***")
        return redacted

    def _raise_for_http_error(self, resp: requests.Response) -> None:
        code = resp.status_code
        if code < 400:
            return
        snippet = self._redact(str(resp.text or "").strip()[:300])
        if code in (401, 403):
            raise ScreenScraperError(
                tr(
                    "Ошибка авторизации ScreenScraper (HTTP {code}): "
                    "проверьте Dev ID / Dev Password и логин/пароль. {snippet}",
                    code=code,
                    snippet=snippet,
                )
            )
        if code in (429, 430, 431):
            raise ScreenScraperError(
                tr(
                    "Превышена квота или сервер ScreenScraper перегружен (HTTP {code}). "
                    "Попробуйте позже. {snippet}",
                    code=code,
                    snippet=snippet,
                )
            )
        if code >= 400:
            raise ScreenScraperError(
                tr("Ошибка ScreenScraper API (HTTP {code}): {snippet}", code=code, snippet=snippet)
            )

    def search_games(
        self,
        query: str,
        system_id: str = "",
        preferred_region: str | None = None,
    ) -> list[ScreenScraperGame]:
        """Search ScreenScraper games via jeuRecherche.php."""
        with self._lock:
            dev_id = self.dev_id
            dev_password = self.dev_password
            user_id = self.user_id
            user_password = self.user_password
            soft_name = self.soft_name

        if not (dev_id and dev_password):
            raise ScreenScraperError(
                tr("Не заданы ключи ScreenScraper API (Dev ID и Dev Password) в Настройках.")
            )
        cleaned_query = query.strip()
        if not cleaned_query:
            return []

        params: dict[str, str] = {
            "devid": dev_id,
            "devpassword": dev_password,
            "softname": soft_name,
            "output": "json",
            "recherche": cleaned_query,
        }
        if user_id:
            params["ssid"] = user_id
        if user_password:
            params["sspassword"] = user_password
        if system_id.strip():
            params["systemeid"] = system_id.strip()

        try:
            resp = self._get_session().get(
                SCREENSCRAPER_SEARCH_URL, params=params, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise ScreenScraperError(
                tr("Сетевая ошибка при запросе к ScreenScraper: {error}", error=self._redact(str(exc)))
            ) from exc

        self._raise_for_http_error(resp)

        try:
            payload = resp.json()
        except ValueError as exc:
            snippet = self._redact((resp.text or "").strip()[:300])
            raise ScreenScraperError(
                tr("ScreenScraper вернул некорректный ответ вместо JSON: {snippet}", snippet=snippet)
            ) from exc

        response_obj = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(response_obj, dict):
            return []

        raw_jeux = response_obj.get("jeux")
        if raw_jeux is None:
            return []
        if isinstance(raw_jeux, dict):
            raw_jeux = [raw_jeux]
        if not isinstance(raw_jeux, list):
            return []

        pref_code = _normalize_pref_region(preferred_region)
        games: list[ScreenScraperGame] = []

        for entry in raw_jeux:
            if not isinstance(entry, dict):
                continue
            game_id = str(entry.get("id") or "").strip()
            title = _pick_best_title(entry.get("noms")) or f"Game #{game_id}"
            sys_obj = entry.get("systeme")
            sys_id = ""
            sys_name = ""
            if isinstance(sys_obj, dict):
                sys_id = str(sys_obj.get("id") or "").strip()
                sys_name = str(sys_obj.get("text") or "").strip()

            raw_medias = entry.get("medias")
            if isinstance(raw_medias, dict):
                raw_medias = [raw_medias]
            medias: list[ScreenScraperMedia] = []
            if isinstance(raw_medias, list):
                for m in raw_medias:
                    if not isinstance(m, dict):
                        continue
                    m_url = str(m.get("url") or "").strip()
                    m_type = str(m.get("type") or "").strip()
                    if not m_url or not m_type:
                        continue
                    medias.append(
                        ScreenScraperMedia(
                            media_type=m_type,
                            url=m_url,
                            region=str(m.get("region") or "").strip(),
                            fmt=str(m.get("format") or "").strip(),
                        )
                    )

            snap_url = _pick_media_url(medias, ("ss",), pref_code)
            title_url = _pick_media_url(medias, ("sstitle",), pref_code)
            boxart_url = _pick_media_url(medias, _BOXART_TYPE_ORDER, pref_code)
            bezel_url = _pick_media_url(medias, _BEZEL_TYPE_ORDER, pref_code)

            games.append(
                ScreenScraperGame(
                    game_id=game_id,
                    title=title,
                    system_id=sys_id,
                    system_name=sys_name,
                    snap_url=snap_url,
                    title_url=title_url,
                    boxart_url=boxart_url,
                    bezel_url=bezel_url,
                    medias=medias,
                )
            )

        return games

    def download_image_bytes(self, url: str) -> bytes:
        """Download raw image bytes from a ScreenScraper media URL."""
        try:
            resp = self._get_session().get(url, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ScreenScraperError(
                tr("Ошибка скачивания изображения: {error}", error=self._redact(str(exc)))
            ) from exc
        self._raise_for_http_error(resp)
        if not resp.content:
            raise ScreenScraperError(tr("Получен пустой файл от ScreenScraper"))
        return resp.content

    def download_thumbnail_as_png(self, url: str, dest_path: Path) -> bool:
        """Download an image from ScreenScraper, convert to PNG if needed, and save atomically."""
        raw = self.download_image_bytes(url)
        png_bytes = convert_to_png_bytes(raw)
        write_bytes_atomic(dest_path, png_bytes)
        return True
