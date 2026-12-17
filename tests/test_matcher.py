"""Tests for GameMatcher using real AutoBleem.lpl patterns."""

from __future__ import annotations

from retroarch_companion.libretro_client import RepoIndex
from retroarch_companion.matcher import GameMatcher, clean_rom_name, normalize_base
from retroarch_companion.models import GameEntry
from retroarch_companion.playlist_parser import sanitize_thumbnail_name


def _make_ps1_index() -> RepoIndex:
    entries = [
        "007 Racing (USA)",
        "Ace Combat 3 - Electrosphere (USA)",
        "Alundra (USA)",
        "Alundra (Europe)",
        "Alundra 2 - A New Legend Begins (USA)",
        "Bio F.R.E.A.K.S. (USA)",
        "BrainDead 13 (USA)",
        "Chaos Break (Europe) (En,Fr,De,It)",
        "DoDonPachi (Japan)",
        "Doom (USA)",
        "Doom (Europe)",
        "Driver - You Are the Wheelman (USA)",
        "Final Doom (USA)",
        "Toshinden 4 (Europe)",
    ]
    return RepoIndex(
        repo_name="Sony_-_PlayStation",
        snaps=set(entries),
        titles=set(entries),
        boxarts=set(entries),
        all_names=sorted(entries),
    )


def _game(label: str, path: str) -> GameEntry:
    return GameEntry(
        label=label,
        path=path,
        sanitized_name=sanitize_thumbnail_name(label),
        playlist_name="AutoBleem",
    )


def test_clean_rom_name_and_normalize_base() -> None:
    assert clean_rom_name("Ace Combat 3 - Electrosphere [U] [SLUS-00972]") == "Ace Combat 3 - Electrosphere (USA)"
    assert clean_rom_name("Chaos Break (Europe) (En-Fr-De-It)") == "Chaos Break (Europe) (En,Fr,De,It)"
    assert normalize_base("Driver - You're the wheelman") == "driver you are the wheelman"
    assert normalize_base("Legend of Zelda, The (USA)") == "the legend of zelda"


def test_autobleem_real_patterns_match_correctly() -> None:
    matcher = GameMatcher(_make_ps1_index())

    cases = [
        (
            "007 - Racing",
            "/media/Games/007 Racing (USA)/007 Racing (USA).chd",
            "007 Racing (USA)",
        ),
        (
            "Alundra",
            "/media/Games/Alundra (USA) (Rev 1)/Alundra (USA) (Rev 1).chd",
            "Alundra (USA)",
        ),
        (
            "Alundra 2",
            "/media/Games/Alundra 2 - A New Legend Begins (USA)/Alundra 2 - A New Legend Begins (USA).chd",
            "Alundra 2 - A New Legend Begins (USA)",
        ),
        (
            "Battle Arena Toshinden 4",
            "/media/Games/Toshinden 4 (Europe)/Toshinden 4 (Europe).chd",
            "Toshinden 4 (Europe)",
        ),
        (
            "Bio F.R.E.A.K.S",
            "/media/Games/Bio F.R.E.A.K.S. (USA)/Bio F.R.E.A.K.S. (USA).chd",
            "Bio F.R.E.A.K.S. (USA)",
        ),
        (
            "Brain Dead 13",
            "/media/Games/BrainDead 13 (USA)/BrainDead 13 (USA) (Disc 1).chd",
            "BrainDead 13 (USA)",
        ),
        (
            "Chaos Break",
            "/media/Games/Chaos Break (Europe) (En-Fr-De-It)/Chaos Break (Europe) (En-Fr-De-It).chd",
            "Chaos Break (Europe) (En,Fr,De,It)",
        ),
        (
            "Driver - You're the wheelman",
            "/media/Games/Driver - You Are the Wheelman (USA) (Rev 1)/Driver - You Are the Wheelman (USA) (Rev 1).chd",
            "Driver - You Are the Wheelman (USA)",
        ),
        (
            "Ace Combat 3 - Electrosphere",
            "/media/Games/Ace Combat 3 - Electrosphere [U] [SLUS-00972]/Ace Combat 3 - Electrosphere [U] [SLUS-00972].pbp",
            "Ace Combat 3 - Electrosphere (USA)",
        ),
        (
            "Dodonpachi",
            "/media/Games/DoDonPachi (Japan) (Rev 1)/DoDonPachi (Japan) (Rev 1).chd",
            "DoDonPachi (Japan)",
        ),
        (
            "Doom",
            "/media/Games/Doom (USA) (Rev 1)/Doom (USA) (Rev 1).chd",
            "Doom (USA)",
        ),
    ]

    for label, rom_path, expected in cases:
        cands = matcher.match(_game(label, rom_path))
        assert cands, f"No match for {label}"
        assert cands[0].remote_name == expected, f"{label}: got {cands[0].remote_name}, expected {expected}"
        assert cands[0].score >= 0.85, f"{label}: score too low ({cands[0].score})"


def test_unrelated_game_does_not_false_match_above_threshold() -> None:
    matcher = GameMatcher(_make_ps1_index())
    cands = matcher.match(
        _game("Totally Unknown Homebrew RPG", "/media/Games/Homebrew/Homebrew.chd")
    )
    assert not cands or cands[0].score < 0.85


def test_region_tie_breaking_prefers_rom_region() -> None:
    matcher = GameMatcher(_make_ps1_index())
    cands = matcher.match(_game("Doom", "/media/Games/Doom (Europe)/Doom (Europe).chd"))
    assert cands[0].remote_name == "Doom (Europe)"


def test_fast_path_partial_types_and_cache_isolation() -> None:
    idx = RepoIndex(
        repo_name="Sony_-_PlayStation",
        snaps={"Doom (USA)", "Alundra (USA)"},
        titles={"Doom (USA)", "Alundra (USA)"},
        boxarts={"Alundra (USA)"},  # Doom (USA) intentionally lacks Named_Boxarts
        all_names=["Alundra (USA)", "Doom (USA)"],
    )
    matcher = GameMatcher(idx)
    doom = _game("Doom", "/media/Games/Doom (USA)/Doom (USA).chd")

    # Fast path (allow_fuzzy=False) still resolves strong >= 0.92 hit for top_n=1 even when Boxarts is missing
    cands = matcher.match(
        doom,
        required_types=("Named_Snaps", "Named_Titles", "Named_Boxarts"),
        top_n=1,
        allow_fuzzy=False,
    )
    assert len(cands) == 1
    assert cands[0].remote_name == "Doom (USA)"
    assert matcher.has_cached_full_match(
        doom, ("Named_Snaps", "Named_Titles", "Named_Boxarts"), top_n=1
    )

    # Mutating returned list must not corrupt the internal cache
    cands.clear()
    cands_again = matcher.match(
        doom,
        required_types=("Named_Snaps", "Named_Titles", "Named_Boxarts"),
        top_n=1,
    )
    assert len(cands_again) == 1
    assert cands_again[0].remote_name == "Doom (USA)"


def test_allow_fuzzy_false_skips_slow_stage_until_enabled() -> None:
    idx = RepoIndex(
        repo_name="Sony_-_PlayStation",
        snaps={"Einhaender (USA)"},
        titles={"Einhaender (USA)"},
        boxarts={"Einhaender (USA)"},
        all_names=["Einhaender (USA)"],
    )
    matcher = GameMatcher(idx)
    game = _game("Einhander", "/media/Games/Einhander/Einhander.chd")

    fast = matcher.match(game, required_types=("Named_Snaps",), top_n=1, allow_fuzzy=False)
    assert fast == []
    assert not matcher.has_cached_full_match(game, ("Named_Snaps",), top_n=1)

    full = matcher.match(game, required_types=("Named_Snaps",), top_n=1, allow_fuzzy=True)
    assert len(full) == 1
    assert full[0].remote_name == "Einhaender (USA)"
    assert matcher.has_cached_full_match(game, ("Named_Snaps",), top_n=1)
