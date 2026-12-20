"""Background QThread workers for indexing and downloading thumbnails."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QImage

from .config import AppConfig, PROJECT_ROOT, parse_manual_match
from .i18n import tr
from .libretro_client import (
    BatchLimitError,
    LibretroClient,
    LibretroError,
    RateLimitError,
    RepoIndex,
)
from .matcher import GameMatcher
from .models import (
    DownloadSummary,
    GameEntry,
    MissingReportEntry,
    PlaylistInfo,
    is_filesystem_corruption_error,
)
from .operation_history import OperationHistory
from .thumbnail_checker import check_single_game

logger = logging.getLogger(__name__)

MAX_UNAUTHENTICATED_GITHUB_FILES = 40

_SOURCE_DISPLAY_LABELS: dict[str, str] = {
    "libretro_cdn": "Libretro CDN",
    "web_archive": "Web Archive",
    "github": "GitHub",
}


class CdnProbeWorker(QThread):
    """One-shot background probe checking whether thumbnails.libretro.com is usable."""

    probe_finished = pyqtSignal(bool)

    def __init__(self, client: LibretroClient, parent=None) -> None:
        super().__init__(parent)
        self.client = client

    def run(self) -> None:
        available = False
        try:
            available = self.client.libretro_cdn_available(force_refresh=True)
        except Exception as exc:  # noqa: BLE001
            logger.debug("CDN startup probe failed: %s", exc)
        self.probe_finished.emit(available)


class IndexWorker(QThread):
    """Fetch or refresh a RepoIndex in a background thread."""

    finished_index = pyqtSignal(str, object)  # repo_name, RepoIndex
    error_occurred = pyqtSignal(str, str)  # repo_name, error_message

    def __init__(
        self,
        client: LibretroClient,
        repo_name: str,
        force_refresh: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.repo_name = repo_name
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            idx = self.client.get_repo_index(
                self.repo_name, force_refresh=self.force_refresh
            )
            self.finished_index.emit(self.repo_name, idx)
        except Exception as exc:
            logger.exception("IndexWorker failed for %s", self.repo_name)
            self.error_occurred.emit(self.repo_name, str(exc))


class OrgReposWorker(QThread):
    """Fetch list of repositories in libretro-thumbnails GitHub organization."""

    finished_repos = pyqtSignal(object)  # list[str]
    error_occurred = pyqtSignal(str)  # error_message

    def __init__(
        self,
        client: LibretroClient,
        force_refresh: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            repos = self.client.get_org_repos(force_refresh=self.force_refresh)
            self.finished_repos.emit(repos)
        except Exception as exc:
            logger.exception("OrgReposWorker failed")
            self.error_occurred.emit(str(exc))


class DownloadWorker(QThread):
    """Download missing or selected thumbnails in background."""

    progress = pyqtSignal(int, int, str)  # current, total, status_text
    log_message = pyqtSignal(str, str)  # level, message
    game_updated = pyqtSignal(str, int)  # playlist_name, game_index
    matcher_ready = pyqtSignal(str, object)  # repo_name, GameMatcher
    finished_summary = pyqtSignal(object)  # DownloadSummary

    def __init__(
        self,
        client: LibretroClient,
        config: AppConfig,
        tasks: list[tuple[PlaylistInfo, list[int]]],
        thumb_types: list[str],
        overwrite: bool = False,
        explicit_remote_name: str | None = None,
        explicit_repo_name: str | None = None,
        existing_matchers: dict[str, GameMatcher] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.config = config
        self.tasks = tasks
        self.thumb_types = thumb_types
        self.overwrite = overwrite
        self.explicit_remote_name = explicit_remote_name
        self.explicit_repo_name = explicit_repo_name
        self._existing_matchers = dict(existing_matchers) if existing_matchers else {}
        self._cancelled = False
        self._cancel_reason = ""

    def cancel(self) -> None:
        """Request graceful cancellation."""
        self._cancelled = True

    def run(self) -> None:
        summary = DownloadSummary()
        try:
            self._run_impl(summary)
        except Exception as exc:
            logger.exception("Unexpected error in DownloadWorker")
            summary.aborted = True
            if is_filesystem_corruption_error(exc):
                summary.fs_corruption_error = str(exc)
            summary.errors.append(str(exc))
            self.log_message.emit("ERROR", tr("Критическая ошибка загрузки: {error}", error=exc))
        finally:
            self.finished_summary.emit(summary)

    def _run_impl(self, summary: DownloadSummary) -> None:
        total_games = sum(len(indices) for _, indices in self.tasks)
        processed = 0
        matcher_cache: dict[str, GameMatcher | None] = dict(self._existing_matchers)
        index_cache: dict[str, RepoIndex | None] = {
            repo: m.index for repo, m in self._existing_matchers.items()
        }

        if total_games == 0:
            return

        source_mode = (getattr(self.client, "thumbnail_source", "auto") or "auto").strip().lower()
        if source_mode == "offline":
            msg = tr(
                "Включён режим «Только офлайн-паки». Используйте «Импорт из пака...» "
                "или измените источник эскизов в Настройках."
            )
            summary.errors.append(msg)
            self.log_message.emit("INFO", msg)
            return

        runtime_gh_lock = threading.Lock()
        runtime_gh_used = [0]

        def _consume_github_budget() -> None:
            if self.config.github_token:
                return
            with runtime_gh_lock:
                if runtime_gh_used[0] >= MAX_UNAUTHENTICATED_GITHUB_FILES:
                    raise BatchLimitError("Unauthenticated GitHub batch limit reached")
                runtime_gh_used[0] += 1

        for playlist, indices in self.tasks:
            if self._cancelled:
                summary.cancelled = True
                break

            repo_name = playlist.repo_name or self.client.resolve_repo_name(
                playlist.name, self.config.repo_overrides
            )
            has_cross_repo = bool(self.explicit_remote_name and self.explicit_repo_name) or any(
                parse_manual_match(
                    self.config.get_manual_match(playlist.name, playlist.games[idx].label) or "",
                    None,
                )[0]
                is not None
                for idx in indices
            )
            if not repo_name and not has_cross_repo:
                self.log_message.emit(
                    "WARNING",
                    tr(
                        "[{playlist}] Репозиторий libretro-thumbnails не задан — пропуск ({count} игр).",
                        playlist=playlist.name,
                        count=len(indices),
                    ),
                )
                for idx in indices:
                    if self._cancelled:
                        summary.cancelled = True
                        break
                    game = playlist.games[idx]
                    status = playlist.statuses.get(idx)
                    if status is None:
                        status = check_single_game(self.config.thumbnails_dir, playlist.name, game)
                    missing = (
                        list(self.thumb_types)
                        if self.overwrite
                        else status.missing_types(self.thumb_types)
                    )
                    if missing:
                        summary.games_not_found += 1
                        summary.not_found_entries.append(
                            MissingReportEntry(
                                playlist_name=playlist.name,
                                game_index=idx,
                                game_label=game.label,
                                rom_path=game.path,
                                missing_types=missing,
                                reason=tr("Не задан репозиторий на сервере"),
                            )
                        )
                    processed += 1
                    self.progress.emit(
                        processed,
                        total_games,
                        tr("{playlist}: пропуск", playlist=playlist.name),
                    )
                continue

            # Load index (once per repo)
            if repo_name and repo_name not in index_cache:
                self.progress.emit(
                    processed,
                    total_games,
                    tr("Загрузка индекса {repo}...", repo=repo_name),
                )
                try:
                    repo_idx = self.client.get_repo_index(repo_name)
                    matcher = GameMatcher(repo_idx)
                    index_cache[repo_name] = repo_idx
                    matcher_cache[repo_name] = matcher
                    self.matcher_ready.emit(repo_name, matcher)
                    self.log_message.emit(
                        "INFO",
                        tr(
                            "Индекс {repo} загружен ({count} игр).",
                            repo=repo_name,
                            count=len(repo_idx.all_names),
                        ),
                    )
                except RateLimitError as exc:
                    index_cache[repo_name] = None
                    matcher_cache[repo_name] = None
                    summary.errors.append(str(exc))
                    self.log_message.emit(
                        "WARNING",
                        tr(
                            "{error} Попытка прямой загрузки по точному имени без индекса.",
                            error=exc,
                        ),
                    )
                except LibretroError as exc:
                    index_cache[repo_name] = None
                    matcher_cache[repo_name] = None
                    summary.errors.append(str(exc))
                    self.log_message.emit("ERROR", f"[{playlist.name}] {exc}")
                except Exception as exc:
                    index_cache[repo_name] = None
                    matcher_cache[repo_name] = None
                    summary.errors.append(str(exc))
                    self.log_message.emit(
                        "ERROR",
                        tr(
                            "[{playlist}] Ошибка загрузки индекса {repo}: {error}",
                            playlist=playlist.name,
                            repo=repo_name,
                            error=exc,
                        ),
                    )

            repo_idx = index_cache.get(repo_name) if repo_name else None
            matcher = matcher_cache.get(repo_name) if repo_name else None

            # Prepare download jobs for this playlist
            # Each job: (game_idx, game, status_obj, target_repo, remote_stem, types_to_get, match_note)
            download_jobs: list[
                tuple[int, GameEntry, object, str, str | None, list[str], str]
            ] = []

            for idx in indices:
                if self._cancelled:
                    break
                game = playlist.games[idx]
                status = playlist.statuses.get(idx)
                if status is None:
                    status = check_single_game(self.config.thumbnails_dir, playlist.name, game)
                    playlist.statuses[idx] = status
                types_needed = (
                    list(self.thumb_types)
                    if self.overwrite
                    else status.missing_types(self.thumb_types)
                )
                if not types_needed:
                    summary.skipped_existing += 1
                    processed += 1
                    self.progress.emit(processed, total_games, game.label)
                    continue

                if self.explicit_remote_name:
                    target_repo = self.explicit_repo_name or repo_name
                    if not target_repo:
                        summary.games_processed += 1
                        summary.games_not_found += 1
                        summary.not_found_entries.append(
                            MissingReportEntry(
                                playlist_name=playlist.name,
                                game_index=idx,
                                game_label=game.label,
                                rom_path=game.path,
                                missing_types=types_needed,
                                reason=tr("Не задан репозиторий на сервере"),
                            )
                        )
                        processed += 1
                        self.progress.emit(processed, total_games, game.label)
                        continue
                    note = (
                        tr("Ручной выбор ({repo})", repo=target_repo)
                        if target_repo != repo_name
                        else tr("Ручной выбор")
                    )
                    download_jobs.append(
                        (
                            idx,
                            game,
                            status,
                            target_repo,
                            self.explicit_remote_name,
                            types_needed,
                            note,
                        )
                    )
                    continue

                manual_raw = self.config.get_manual_match(playlist.name, game.label)
                if manual_raw:
                    target_repo, manual_name = parse_manual_match(manual_raw, repo_name)
                    if target_repo and manual_name:
                        note = (
                            tr("Ручной выбор ({repo})", repo=target_repo)
                            if target_repo != repo_name
                            else tr("Ручной выбор")
                        )
                        download_jobs.append(
                            (
                                idx,
                                game,
                                status,
                                target_repo,
                                manual_name,
                                types_needed,
                                note,
                            )
                        )
                        continue

                if not repo_name:
                    summary.games_processed += 1
                    summary.games_not_found += 1
                    summary.not_found_entries.append(
                        MissingReportEntry(
                            playlist_name=playlist.name,
                            game_index=idx,
                            game_label=game.label,
                            rom_path=game.path,
                            missing_types=types_needed,
                            reason=tr("Не задан репозиторий на сервере"),
                        )
                    )
                    processed += 1
                    self.progress.emit(processed, total_games, game.label)
                    continue

                if matcher is None:
                    # Direct fallback without index
                    download_jobs.append(
                        (
                            idx,
                            game,
                            status,
                            repo_name,
                            game.sanitized_name,
                            types_needed,
                            tr("Прямое совпадение (без индекса)"),
                        )
                    )
                    continue

                candidates = matcher.match(game, required_types=types_needed, top_n=1)
                if not candidates:
                    summary.games_processed += 1
                    summary.games_not_found += 1
                    summary.not_found_entries.append(
                        MissingReportEntry(
                            playlist_name=playlist.name,
                            game_index=idx,
                            game_label=game.label,
                            rom_path=game.path,
                            missing_types=types_needed,
                            reason=tr("Нет совпадений в репозитории"),
                        )
                    )
                    processed += 1
                    self.progress.emit(processed, total_games, game.label)
                    continue

                best = candidates[0]
                if best.score < self.config.fuzzy_threshold:
                    summary.games_processed += 1
                    summary.games_not_found += 1
                    summary.not_found_entries.append(
                        MissingReportEntry(
                            playlist_name=playlist.name,
                            game_index=idx,
                            game_label=game.label,
                            rom_path=game.path,
                            missing_types=types_needed,
                            reason=tr(
                                "Низкая уверенность ({score} < {threshold})",
                                score=f"{best.score:.0%}",
                                threshold=f"{self.config.fuzzy_threshold:.0%}",
                            ),
                            best_suggestion=best.remote_name,
                            best_score=best.score,
                        )
                    )
                    self.log_message.emit(
                        "WARNING",
                        tr(
                            "[{playlist}] Не найдено: '{label}' (лучшее: '{best}', {score})",
                            playlist=playlist.name,
                            label=game.label,
                            best=best.remote_name,
                            score=f"{best.score:.0%}",
                        ),
                    )
                    processed += 1
                    self.progress.emit(processed, total_games, game.label)
                    continue

                # Check which types exist in the matched remote entry
                available_types = [
                    t for t in types_needed if repo_idx is None or repo_idx.has_type(best.remote_name, t)
                ]
                missing_on_server = [
                    t for t in types_needed if t not in available_types
                ]

                if not available_types:
                    summary.games_processed += 1
                    summary.games_not_found += 1
                    summary.not_found_entries.append(
                        MissingReportEntry(
                            playlist_name=playlist.name,
                            game_index=idx,
                            game_label=game.label,
                            rom_path=game.path,
                            missing_types=types_needed,
                            reason=tr("Найдено название, но отсутствуют выбранные типы PNG на сервере"),
                            best_suggestion=best.remote_name,
                            best_score=best.score,
                        )
                    )
                    processed += 1
                    self.progress.emit(processed, total_games, game.label)
                    continue

                if missing_on_server:
                    summary.not_found_entries.append(
                        MissingReportEntry(
                            playlist_name=playlist.name,
                            game_index=idx,
                            game_label=game.label,
                            rom_path=game.path,
                            missing_types=missing_on_server,
                            reason=tr(
                                "Частично отсутствует на сервере для '{name}'",
                                name=best.remote_name,
                            ),
                            best_suggestion=best.remote_name,
                            best_score=best.score,
                        )
                    )

                download_jobs.append(
                    (
                        idx,
                        game,
                        status,
                        repo_name or "",
                        best.remote_name,
                        available_types,
                        f"{best.reason} ({best.score:.0%})",
                    )
                )

            if self._cancelled:
                summary.cancelled = True
                break

            # Execute file downloads concurrently (avoid mutating ThumbStatus across threads)
            def _download_one(
                job: tuple[int, GameEntry, object, str, str | None, list[str], str],
            ) -> tuple[int, GameEntry, object, str, list[str], list[str], list[str], bool, list[str]]:
                g_idx, g, status_obj, job_repo, remote_stem, t_list, note = job
                downloaded_types: list[str] = []
                used_sources: list[str] = []
                failed_404: list[str] = []
                errs: list[str] = []
                hit_rate_limit = False
                if not remote_stem or not job_repo or self._cancelled:
                    return g_idx, g, status_obj, note, downloaded_types, failed_404, errs, hit_rate_limit, used_sources
                job_idx_obj = index_cache.get(job_repo)
                job_branch = job_idx_obj.branch if job_idx_obj else "HEAD"
                for t_type in t_list:
                    if self._cancelled:
                        break
                    dest: Path = status_obj.path_for(t_type)  # type: ignore[attr-defined]
                    try:
                        ok = self.client.download_thumbnail(
                            job_repo,
                            t_type,
                            remote_stem,
                            dest,
                            branch=job_branch,
                            on_github_request=_consume_github_budget,
                        )
                        if ok:
                            downloaded_types.append(t_type)
                            raw_src = str(getattr(self.client, "last_download_source", "") or "")
                            if raw_src:
                                lbl = _SOURCE_DISPLAY_LABELS.get(raw_src, raw_src)
                                if lbl not in used_sources:
                                    used_sources.append(lbl)
                        else:
                            failed_404.append(t_type)
                    except BatchLimitError:
                        summary.batch_limit_reached = MAX_UNAUTHENTICATED_GITHUB_FILES
                        self._cancelled = True
                        break
                    except TypeError:
                        # Compatibility with tests/mocks that omit on_github_request
                        ok = self.client.download_thumbnail(
                            job_repo, t_type, remote_stem, dest, branch=job_branch
                        )
                        if ok:
                            downloaded_types.append(t_type)
                            raw_src = str(getattr(self.client, "last_download_source", "") or "")
                            if raw_src:
                                lbl = _SOURCE_DISPLAY_LABELS.get(raw_src, raw_src)
                                if lbl not in used_sources:
                                    used_sources.append(lbl)
                        else:
                            failed_404.append(t_type)
                    except RateLimitError as exc:
                        hit_rate_limit = True
                        self._cancelled = True
                        errs.append(f"{g.label} [{t_type}]: {exc}")
                        break
                    except Exception as exc:
                        if is_filesystem_corruption_error(exc):
                            self._cancelled = True
                            raise
                        errs.append(f"{g.label} [{t_type}]: {exc}")
                return g_idx, g, status_obj, note, downloaded_types, failed_404, errs, hit_rate_limit, used_sources

            if download_jobs:
                cache_root = Path(getattr(self.client, "cache_dir", PROJECT_ROOT / "cache"))
                history = OperationHistory(cache_root / "operation_history.json")
                targets = [
                    job[2].path_for(thumb_type)  # type: ignore[attr-defined]
                    for job in download_jobs for thumb_type in job[5]
                ]
                with history.capture(tr("Загрузка эскизов"), targets):
                    workers = self.config.download_workers
                    pool = ThreadPoolExecutor(max_workers=workers)
                    try:
                        futures = [pool.submit(_download_one, job) for job in download_jobs]
                        for fut in as_completed(futures):
                            if fut.cancelled():
                                continue
                            g_idx, g, status_obj, note, dl_types, failed_404, errs, hit_rate_limit, used_sources = fut.result()
                            if hit_rate_limit:
                                summary.rate_limited = True
                                self._cancelled = True
                                self._cancel_reason = tr("GitHub ограничил загрузку; пакет остановлен.")
                            for t_type in dl_types:
                                status_obj.set_has(t_type, True)  # type: ignore[attr-defined]
                            dl_count = len(dl_types)
                            if self._cancelled and dl_count == 0 and not errs and not failed_404:
                                continue
                            summary.games_processed += 1
                            summary.downloaded_files += dl_count
                            summary.errors.extend(errs)
                            if dl_count > 0:
                                self.game_updated.emit(playlist.name, g_idx)
                                src_label = ", ".join(used_sources) if used_sources else "—"
                                self.log_message.emit(
                                    "INFO",
                                    tr(
                                        "[{playlist}] Скачано ({count}) [{source}]: '{label}' — {note}",
                                        playlist=playlist.name,
                                        count=dl_count,
                                        source=src_label,
                                        label=g.label,
                                        note=note,
                                    ),
                                )
                            if failed_404 and not self._cancelled:
                                summary.games_not_found += 1
                                summary.not_found_entries.append(
                                    MissingReportEntry(
                                        playlist_name=playlist.name,
                                        game_index=g_idx,
                                        game_label=g.label,
                                        rom_path=g.path,
                                        missing_types=failed_404,
                                        reason=tr("Файл не найден на сервере (HTTP 404)"),
                                    )
                                )
                                self.log_message.emit(
                                    "WARNING",
                                    tr(
                                        "[{playlist}] 404 для '{label}' ({types})",
                                        playlist=playlist.name,
                                        label=g.label,
                                        types=", ".join(failed_404),
                                    ),
                                )
                            for err in errs:
                                self.log_message.emit("ERROR", err)
                            processed += 1
                            self.progress.emit(processed, total_games, g.label)
                            if self._cancelled:
                                for f in futures:
                                    f.cancel()
                                if self._cancel_reason:
                                    summary.errors.append(self._cancel_reason)
                                    break
                                if summary.batch_limit_reached > 0:
                                    # Keep draining already-running futures so summary counts match disk.
                                    continue
                                summary.cancelled = True
                                break
                    finally:
                        pool.shutdown(wait=True, cancel_futures=True)
                if summary.batch_limit_reached > 0:
                    break


class MatchWorker(QThread):
    """Compute fuzzy GameMatcher results off the GUI thread in small batches."""

    batch_ready = pyqtSignal(int, str, object)  # generation, playlist_name, list[int]

    def __init__(
        self,
        generation: int,
        playlist_name: str,
        matcher: GameMatcher,
        items: list[tuple[int, GameEntry]],
        required_types: tuple[str, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.playlist_name = playlist_name
        self.matcher = matcher
        self.items = items
        self.required_types = required_types
        self._cancelled = False

    def cancel(self) -> None:
        """Request early termination."""
        self._cancelled = True

    def run(self) -> None:
        batch: list[int] = []
        last_emit = time.monotonic()
        for game_idx, game in self.items:
            if self._cancelled:
                return
            self.matcher.match(
                game,
                required_types=self.required_types,
                top_n=1,
                allow_fuzzy=True,
            )
            if self._cancelled:
                return
            batch.append(game_idx)
            now = time.monotonic()
            if len(batch) >= 10 or (now - last_emit) >= 0.08:
                self.batch_ready.emit(self.generation, self.playlist_name, batch)
                batch = []
                last_emit = now
        if batch and not self._cancelled:
            self.batch_ready.emit(self.generation, self.playlist_name, batch)


class LocalPreviewWorker(QThread):
    """Load and decode local PNG thumbnails into QImage off the GUI thread."""

    loaded = pyqtSignal(int, object)  # generation, list[(thumb_type, path, QImage | None, size_kb)]

    def __init__(
        self,
        generation: int,
        items: list[tuple[str, Path]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.items = items
        self._cancelled = False

    def cancel(self) -> None:
        """Request early termination."""
        self._cancelled = True

    def run(self) -> None:
        results: list[tuple[str, Path, QImage | None, float]] = []
        for thumb_type, path in self.items:
            if self._cancelled:
                return
            raw = b""
            try:
                raw = path.read_bytes()
            except OSError:
                raw = b""
            if self._cancelled:
                return
            if raw:
                img = QImage()
                if img.loadFromData(raw) and not img.isNull():
                    results.append((thumb_type, path, img, len(raw) / 1024.0))
                else:
                    results.append((thumb_type, path, None, 0.0))
            else:
                results.append((thumb_type, path, None, 0.0))
        if not self._cancelled:
            self.loaded.emit(self.generation, results)
