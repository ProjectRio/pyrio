"""``python -m pyrio.synthetic``: write synthetic HUD files from the command line.

Anything left out is random. ``--suite`` writes one HUD per situation the crash-resume
path has to restore. The exit code is 0 when every HUD passed its checks, 1 when one
failed, and 2 for bad arguments.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .._errors import UnknownNameError
from ._generate import (
    CLIENT_VERSION,
    CPU_PLAYER,
    NO_TAG_SET,
    VALID_INNINGS_SELECTED,
    SimulationError,
    synthetic_hud,
)

# ---------------------------------------------------------------------------
# Test suite: one HUD per situation the crash-resume path has to restore
# ---------------------------------------------------------------------------
SUITE: dict[str, dict[str, Any]] = {
    "01_first_pitch": {"first_pitch": True},
    "02_top_early_empty": {
        "inning": 2,
        "half_inning": 0,
        "runners": frozenset(),
        "outs": 0,
        "balls": 0,
        "strikes": 0,
    },
    "03_bottom_mid_runner_first": {
        "inning": 4,
        "half_inning": 1,
        "runners": frozenset({1}),
        "outs": 1,
    },
    "04_top_runners_corners": {
        "inning": 5,
        "half_inning": 0,
        "runners": frozenset({1, 3}),
        "outs": 1,
    },
    "05_bases_loaded_full_count": {
        "inning": 6,
        "half_inning": 1,
        "runners": frozenset({1, 2, 3}),
        "outs": 2,
        "balls": 3,
        "strikes": 2,
    },
    "06_runner_third_two_outs": {
        "inning": 7,
        "half_inning": 0,
        "runners": frozenset({3}),
        "outs": 2,
    },
    "07_last_inning_top": {"inning": 9, "half_inning": 0},
    "08_last_inning_bottom": {"inning": 9, "half_inning": 1},
    "09_extra_innings_top": {"inning": 11, "half_inning": 0, "extra_innings": True},
    "10_extra_innings_bottom": {"inning": 10, "half_inning": 1, "extra_innings": True},
    "11_three_inning_game": {"innings_selected": 3, "inning": 3, "half_inning": 1},
    "12_star_skills_off": {"star_skills": 0, "inning": 5},
    "13_superstars_on": {"superstars": True, "inning": 4},
    "14_mercy_off": {"mercy": 0, "inning": 6},
    "15_cpu_home": {"inning": 3, "home_player": CPU_PLAYER},
    "16_cpu_away": {"inning": 3, "away_player": CPU_PLAYER},
}


def generate_suite(base: dict[str, Any], out_dir: Path, seed: int | None) -> int:
    """Write every SUITE scenario under out_dir. Returns how many failed a check."""
    failed = 0
    for i, (name, overrides) in enumerate(SUITE.items()):
        kwargs = {**base, **overrides}
        if overrides.get("home_player") == CPU_PLAYER:
            kwargs["away_player"] = base.get("away_player", "Player 1")
        if overrides.get("away_player") == CPU_PLAYER:
            kwargs["home_player"] = base.get("home_player", "Player 2")
        if seed is not None:
            kwargs["seed"] = seed + i
        generated = synthetic_hud(**kwargs)
        generated.write(out_dir / name)
        status = "ok" if not generated.errors else "FAILED CHECKS"
        print(f"{name:32} {status:13} {generated.describe()}")
        for e in generated.errors:
            print(f"    - {e}")
        failed += bool(generated.errors)
    return failed


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_runners(text: str) -> frozenset[int]:
    text = text.strip().lower()
    if text in ("", "none", "empty", "0"):
        return frozenset()
    if text in ("loaded", "all"):
        return frozenset({1, 2, 3})
    bases = frozenset(int(b) for b in text.replace(" ", "").split(","))
    if not bases <= {1, 2, 3}:
        raise argparse.ArgumentTypeError("runners are bases 1, 2 and 3, e.g. '1,3'")
    return bases


def parse_score(text: str) -> tuple[int, int]:
    """'3-1' -> (3, 1): away score, then home."""
    try:
        away, home = (int(x) for x in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"score must look like AWAY-HOME, e.g. 2-1, not {text!r}"
        ) from None
    if away < 0 or home < 0:
        raise argparse.ArgumentTypeError("scores can't be negative")
    return away, home


def parse_half(text: str) -> int:
    lowered = text.lower()
    if lowered in ("0", "top", "t"):
        return 0
    if lowered in ("1", "bottom", "bot", "b"):
        return 1
    raise argparse.ArgumentTypeError("half inning is top/0 or bottom/1")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Simulate Project Rio {CLIENT_VERSION} crash-resume HUD files "
        f"(hud.json + decoded.hud.json)"
    )

    g = parser.add_argument_group("game situation (random when left out)")
    g.add_argument("--innings-selected", type=int, choices=VALID_INNINGS_SELECTED, default=9)
    g.add_argument("--inning", type=int, help="current inning, 1-based")
    g.add_argument(
        "--half-inning", type=parse_half, help="top/0 (away bats) or bottom/1 (home bats)"
    )
    g.add_argument("--extra-innings", action="store_true", help="allow inning > innings selected")
    g.add_argument("--outs", type=int, choices=[0, 1, 2])
    g.add_argument("--runners", type=parse_runners, help="occupied bases: '1,3', 'loaded', 'none'")
    g.add_argument("--balls", type=int, choices=[0, 1, 2, 3])
    g.add_argument("--strikes", type=int, choices=[0, 1, 2])
    g.add_argument("--first-pitch", action="store_true", help="the game's very first pitch")
    g.add_argument("--score", type=parse_score, help="exact score as AWAY-HOME, e.g. '2-2'")
    g.add_argument(
        "--lead", type=int, help="home score minus away score, e.g. 0 for tied, -1 for away by 1"
    )

    t = parser.add_argument_group("teams")
    t.add_argument("--captain-away", help="away captain, e.g. Mario")
    t.add_argument("--captain-home", help="home captain")
    t.add_argument(
        "--roster-away", help="9 characters in batting order, comma-separated, captain first"
    )
    t.add_argument(
        "--roster-home", help="9 characters in batting order, comma-separated, captain first"
    )
    t.add_argument("--no-duplicates", action="store_true", help="no character family on both teams")

    r = parser.add_argument_group("rules")
    r.add_argument("--star-skills", type=int, choices=[0, 1], default=1)
    r.add_argument("--superstars", action="store_true", help="every character starred")
    r.add_argument("--mercy", type=int, choices=[0, 1], default=1)
    r.add_argument("--stadium", help='e.g. "Mario Stadium" (default: random)')
    r.add_argument(
        "--tag-set-id",
        type=int,
        default=NO_TAG_SET,
        help="the lobby game mode's TagSet id; -1 (default) for no game mode",
    )

    p = parser.add_argument_group("players (must match the Rio usernames testing the resume)")
    p.add_argument("--away-player", default="Player 1", help=f"away username, or {CPU_PLAYER}")
    p.add_argument("--home-player", default="Player 2", help=f"home username, or {CPU_PLAYER}")
    p.add_argument("--away-port", type=int, help="controller port (default 0, CPU 4)")
    p.add_argument("--home-port", type=int, help="controller port (default 1, CPU 4)")

    o = parser.add_argument_group("output")
    o.add_argument(
        "--out-dir",
        type=Path,
        help="directory for hud.json + decoded.hud.json; point it at the client's "
        "User/HudFiles to load it directly (default: output/<timestamp>)",
    )
    o.add_argument("--count", type=int, default=1, help="HUDs to generate (each in its own folder)")
    o.add_argument(
        "--suite",
        action="store_true",
        help=f"write one HUD per scenario in SUITE ({len(SUITE)} of them)",
    )
    o.add_argument("--seed", type=int, help="random seed, for reproducible files")

    args = parser.parse_args(argv)

    def roster(text: str | None) -> list[str] | None:
        if text is None:
            return None
        names = [c.strip() for c in text.split(",")]
        if len(names) != 9:
            parser.error(f"a roster needs 9 characters, got {len(names)}")
        return names

    base: dict[str, Any] = {
        "innings_selected": args.innings_selected,
        "captain_away": args.captain_away,
        "captain_home": args.captain_home,
        "roster_away": roster(args.roster_away),
        "roster_home": roster(args.roster_home),
        "no_duplicates": args.no_duplicates,
        "star_skills": args.star_skills,
        "superstars": args.superstars,
        "mercy": args.mercy,
        "stadium": args.stadium,
        "away_player": args.away_player,
        "home_player": args.home_player,
        "away_port": args.away_port,
        "home_port": args.home_port,
        "tag_set_id": args.tag_set_id,
    }
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_root = args.out_dir or Path("synthetic-huds") / stamp

    try:
        if args.suite:
            failed = generate_suite(base, out_root, args.seed)
            print(f"\nWrote {len(SUITE)} scenarios to {out_root}")
            return 1 if failed else 0

        failed = 0
        for i in range(args.count):
            generated = synthetic_hud(
                **base,
                inning=args.inning,
                half_inning=args.half_inning,
                extra_innings=args.extra_innings,
                outs=args.outs,
                runners=args.runners,
                balls=args.balls,
                strikes=args.strikes,
                first_pitch=args.first_pitch,
                score=args.score,
                lead=args.lead,
                seed=None if args.seed is None else args.seed + i,
            )
            out_dir = out_root if args.count == 1 else out_root / f"hud_{i:03d}"
            generated.write(out_dir)
            print(f"{out_dir}: {generated.describe()}")
            for e in generated.errors:
                print(f"  WARNING: {e}")
            failed += bool(generated.errors)
        return 1 if failed else 0
    except (ValueError, SimulationError, UnknownNameError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
