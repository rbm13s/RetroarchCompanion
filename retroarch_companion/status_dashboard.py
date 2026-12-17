"""Read-only RetroArch installation health checks for the status dashboard."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .bios_manager import scan_bios_status
from .cleanup_manager import (
    find_orphan_game_bezels,
    find_orphan_overlay_configs,
    find_orphan_thumbnails,
)
from .models import PlaylistInfo
from .overlay_manager import parse_input_overlay, parse_overlay_png_path, resolve_retroarch_ref
from .playlist_manager import analyze_playlist_health, load_playlist_document
from .shader_manager import inspect_core_shaders, inspect_global_shader
from .thumbnail_checker import check_playlist_thumbnails


@dataclass(frozen=True, slots=True)
class StatusFinding:
    category: str
    severity: str
    subject: str
    details: str
    action: str
    subject_args: tuple[tuple[str, str], ...] = ()
    details_args: tuple[tuple[str, str], ...] = ()


def scan_retroarch_status(
    retroarch_dir: Path,
    playlists: Sequence[PlaylistInfo],
    enabled_thumbnail_types: Sequence[str],
    *,
    progress_cb: Callable[[str, str], None] | None = None,
) -> list[StatusFinding]:
    """Collect actionable local problems without modifying installation files."""
    root = Path(retroarch_dir)
    findings: list[StatusFinding] = []

    def report_progress(stage: str) -> None:
        if progress_cb:
            progress_cb(stage, stage)

    report_progress("thumbnails")
    for playlist in playlists:
        statuses = check_playlist_thumbnails(
            root / "thumbnails", playlist.name, playlist.games
        )
        for idx, game in enumerate(playlist.games):
            status = statuses[idx]
            missing = [kind for kind in enabled_thumbnail_types if not status.has(kind)]
            if missing:
                findings.append(StatusFinding(
                    "thumbnail", "warning", f"{playlist.name}: {game.label}",
                    "Отсутствуют: {items}",
                    "Открыть вкладку «Эскизы» и загрузить или сопоставить файлы",
                    details_args=(("items", ", ".join(missing)),),
                ))

    report_progress("playlists")
    for playlist in playlists:
        try:
            doc = load_playlist_document(playlist.file_path)
            report = analyze_playlist_health(doc, root)
        except (OSError, ValueError, TypeError):
            continue
        for idx in sorted(report.missing_rom_indices):
            if idx < len(doc.items):
                item = doc.items[idx]
                item_label = item.label or Path(item.path).name or item.path
                findings.append(StatusFinding(
                    "rom", "error", f"{playlist.name}: {item_label}", item.path,
                    "Открыть «Плейлисты» и исправить путь или просканировать папку ROM",
                ))
        for idx in sorted(report.broken_core_indices):
            if idx < len(doc.items):
                item = doc.items[idx]
                item_label = item.label or Path(item.path).name or item.path
                findings.append(StatusFinding(
                    "core", "error", f"{playlist.name}: {item_label}", item.core_path,
                    "Открыть «Плейлисты» и выбрать установленное ядро",
                ))
        if report.default_core_broken:
            findings.append(StatusFinding(
                "core", "error", playlist.name,
                "Ядро по умолчанию отсутствует: {paths}",
                "Открыть «Плейлисты» и заменить ядро по умолчанию",
                details_args=(("paths", ", ".join(report.broken_core_paths)),),
            ))

    report_progress("bios")
    try:
        _system_dir, bios_entries = scan_bios_status(root, playlists, scope="playlists")
        for entry in bios_entries:
            if entry.requirement.optional or entry.status in {"ok", "present"}:
                continue
            findings.append(StatusFinding(
                "bios", "error", entry.requirement.rel_path,
                "{status}; ядро: {core}",
                "Открыть инструмент BIOS для проверки и импорта файла",
                details_args=(("status", {
                    "missing": "Отсутствует", "wrong_case": "Неверный регистр",
                    "bad_md5": "Неверная контрольная сумма",
                }.get(entry.status, entry.status)),
                              ("core", entry.requirement.core_display_name)),
            ))
    except (OSError, ValueError):
        pass

    report_progress("overlays")
    config_files = [root / "retroarch.cfg"]
    config_root = root / "config"
    if config_root.is_dir():
        try:
            config_files.extend(config_root.rglob("*.cfg"))
        except OSError:
            pass
    seen_overlays: set[Path] = set()
    for cfg in config_files:
        overlay_ref = parse_input_overlay(cfg)
        if not overlay_ref:
            continue
        target = resolve_retroarch_ref(root, overlay_ref)
        if target is None:
            key = cfg.resolve()
            if key not in seen_overlays:
                seen_overlays.add(key)
                findings.append(StatusFinding(
                    "overlay", "error",
                    str(cfg.relative_to(root)) if cfg.is_relative_to(root) else cfg.name,
                    "Ссылку {overlay_ref} не удалось сопоставить с локальным файлом",
                    "Открыть вкладку «Оверлеи» и назначить существующий конфиг",
                    details_args=(("overlay_ref", overlay_ref),),
                ))
            continue
        if not target.is_file():
            key = cfg.resolve()
            if key in seen_overlays:
                continue
            seen_overlays.add(key)
            findings.append(StatusFinding(
                "overlay", "error",
                str(cfg.relative_to(root)) if cfg.is_relative_to(root) else cfg.name,
                "Ссылка {overlay_ref} не найдена",
                "Открыть вкладку «Оверлеи» и назначить существующий конфиг",
                details_args=(("overlay_ref", overlay_ref),),
            ))
            continue
        png = parse_overlay_png_path(target)
        if png is None or not png.is_file():
            key = target.resolve()
            if key in seen_overlays:
                continue
            seen_overlays.add(key)
            findings.append(StatusFinding(
                "overlay", "error", str(target), "В конфиге отсутствует или не найден PNG",
                "Открыть вкладку «Оверлеи» и выбрать изображение для конфига",
            ))

    report_progress("cleanup")
    try:
        orphaned = find_orphan_thumbnails(root, list(playlists))
        orphaned.extend(find_orphan_overlay_configs(root, list(playlists)))
        orphaned.extend(find_orphan_game_bezels(root))
        for entry in orphaned:
            findings.append(StatusFinding(
                "cleanup", "warning", entry.rel_path,
                "Файл не связан с текущими плейлистами или конфигурацией RetroArch",
                "Открыть «Очистка и ремонт» и проверить перед перемещением в карантин",
            ))
    except (OSError, ValueError):
        pass

    report_progress("shaders")
    shader_state = inspect_global_shader(root)
    shader_presets: list[tuple[str, Path]] = []
    if shader_state.shader_enable:
        if shader_state.global_preset_path.is_file():
            shader_presets.append(("Глобальный шейдер", shader_state.global_preset_path))
        else:
            findings.append(StatusFinding(
                "shader", "error", "Глобальный шейдер",
                "Пресет {preset_name} не найден",
                "Открыть вкладку «Шейдеры» и выбрать исправный пресет",
                details_args=(("preset_name", shader_state.global_preset_path.name),),
            ))
    for row in inspect_core_shaders(root):
        if row.preset_exists:
            shader_presets.append((f"Ядро {row.core_dir}", row.preset_path))
        elif row.shader_enable_override:
            findings.append(StatusFinding(
                "shader", "error", f"Ядро {row.core_dir}",
                "Пресет {preset_name} не найден",
                "Открыть вкладку «Шейдеры» и выбрать исправный пресет",
                details_args=(("preset_name", row.preset_path.name),),
            ))
    shader_keys = re.compile(
        r'^\s*(?:shader\d+|texture\d+)\s*=\s*(?:"([^"\r\n]+)"|\'([^\'\r\n]+)\'|([^\s#]+))'
        r'|^\s*#reference\s+(?:"([^"\r\n]+)"|\'([^\'\r\n]+)\'|([^\s#]+))',
        re.I,
    )
    uri_scheme_re = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+://")
    for label, preset in shader_presets:
        visited_presets: set[Path] = set()
        pending = [preset]
        while pending:
            current = pending.pop()
            current = current.resolve()
            if current in visited_presets:
                continue
            visited_presets.add(current)
            try:
                lines = current.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                match = shader_keys.match(line)
                if not match:
                    continue
                ref = next((g for g in match.groups() if g), "")
                if not ref or uri_scheme_re.match(ref):
                    continue
                if ref.startswith((":/", ":\\")):
                    target = root / Path(ref[2:].lstrip("/\\").replace("\\", "/"))
                else:
                    ref_path = Path(ref)
                    if ref_path.is_absolute():
                        target = ref_path
                    elif (re.match(r"^[A-Za-z]:[\\/]", ref) or ref.startswith("/")) and not ref_path.is_absolute():
                        continue
                    else:
                        target = current.parent / Path(ref.replace("\\", "/"))
                target = target.resolve()
                if not target.is_file():
                    findings.append(StatusFinding(
                        "shader", "error", label,
                        "{preset_name}: файл {ref} не найден",
                        "Открыть вкладку «Шейдеры» и выбрать исправный пресет",
                        details_args=(("preset_name", current.name), ("ref", ref)),
                    ))
                elif target.suffix.lower() in {".glslp", ".slangp", ".cgp"}:
                    pending.append(target)
    return findings
