"""``python -m pyrio.synthetic``: write synthetic HUD files from the command line.

Anything left out is drawn the way real games go. ``--suite`` writes one HUD per situation
the crash-resume path has to restore; ``--from-game`` writes the HUD at an event of a real
stat file. It won't replace a HUD already in the output folder unless given ``--force``.
The exit code is 0 when every HUD passed its checks, 1 when one failed, and 2 for bad
arguments or input; errors go to stderr.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import __version__
from .._codes import AtBatResult, Bases, Position, Side
from .._decode import read_game
from .._errors import RioError
from ._api import INNINGS_CHOICES, SyntheticHUD, synthetic_hud
from ._checks import CLIENT_VERSION, CPU_PLAYER
from ._from_game import hud_from_game

# One HUD per situation the crash-resume path has to restore.
SUITE: dict[str, dict[str, Any]] = {
    "01_first_pitch": {"is_first_pitch": True},
    "02_top_early_empty": {
        "inning": 2,
        "batting_side": Side.AWAY,
        "bases": Bases(0),
        "outs": 0,
        "balls": 0,
        "strikes": 0,
    },
    "03_bottom_mid_runner_first": {
        "inning": 4,
        "batting_side": Side.HOME,
        "bases": Bases.FIRST,
        "outs": 1,
    },
    "04_top_runners_corners": {
        "inning": 5,
        "batting_side": Side.AWAY,
        "bases": Bases.FIRST | Bases.THIRD,
        "outs": 1,
    },
    "05_bases_loaded_full_count": {
        "inning": 6,
        "batting_side": Side.HOME,
        "bases": Bases.FIRST | Bases.SECOND | Bases.THIRD,
        "outs": 2,
        "balls": 3,
        "strikes": 2,
    },
    "06_runner_third_two_outs": {
        "inning": 7,
        "batting_side": Side.AWAY,
        "bases": Bases.THIRD,
        "outs": 2,
    },
    "07_last_inning_top": {"inning": 9, "batting_side": Side.AWAY},
    "08_last_inning_bottom": {"inning": 9, "batting_side": Side.HOME},
    "09_extra_innings_top": {"inning": 11, "batting_side": Side.AWAY},
    "10_extra_innings_bottom": {"inning": 10, "batting_side": Side.HOME},
    "11_three_inning_game": {"innings_selected": 3, "inning": 3, "batting_side": Side.HOME},
    "12_star_skills_off": {"star_skills": False, "inning": 5},
    "13_superstars_on": {"superstars": True, "inning": 4},
    "14_mercy_off": {"mercy_rule": False, "inning": 6},
    "15_cpu_home": {"inning": 3, "home_player": CPU_PLAYER},
    "16_cpu_away": {"inning": 3, "away_player": CPU_PLAYER},
    "17_after_a_home_run": {"inning": 5, "is_play_over": True, "result": AtBatResult.HOME_RUN},
    "18_after_a_double_play": {
        "inning": 3,
        "is_play_over": True,
        "result": AtBatResult.DOUBLE_PLAY,
    },
    "19_ranked_no_duplicates": {"duplicates": False, "superstars": False, "inning": 5},
}


def parse_bases(text: str) -> Bases | dict[Bases, str]:
    """``1,3``, ``loaded``, ``none``, or who is on: ``1=Toad,3=Mario``."""
    text = text.strip()
    if text.lower() in ("", "none", "empty", "0"):
        return Bases(0)
    if text.lower() in ("loaded", "all"):
        return Bases.FIRST | Bases.SECOND | Bases.THIRD
    bases = (Bases.FIRST, Bases.SECOND, Bases.THIRD)
    named: dict[Bases, str] = {}
    mask = Bases(0)
    for part in text.split(","):
        base, _, who = part.strip().partition("=")
        if base not in ("1", "2", "3"):
            raise argparse.ArgumentTypeError("bases are 1-3: '1,3' or '1=Toad,3=Mario'")
        mask |= bases[int(base) - 1]
        if who:
            named[bases[int(base) - 1]] = who.strip()
    if named and len(named) != len(text.split(",")):
        raise argparse.ArgumentTypeError("name every runner, or none of them")
    return named or mask


def parse_pair(text: str) -> tuple[int, int]:
    """``3-1``: away, then home."""
    try:
        away, home = (int(x) for x in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected AWAY-HOME, e.g. 2-1, not {text!r}") from None
    return away, home


def parse_side(text: str) -> Side:
    """``top`` or ``bottom``."""
    lowered = text.lower()
    if lowered in ("top", "t", "away"):
        return Side.AWAY
    if lowered in ("bottom", "bot", "b", "home"):
        return Side.HOME
    raise argparse.ArgumentTypeError("half is top or bottom")


def parse_roster(text: str) -> list[str]:
    """Nine comma-separated names."""
    names = [c.strip() for c in text.split(",")]
    if len(names) != 9:
        raise argparse.ArgumentTypeError(f"a roster is 9 characters, not {len(names)}")
    return names


def parse_positions(text: str) -> dict[str, Position]:
    """``Mario=P,Luigi=C``."""
    out: dict[str, Position] = {}
    for part in text.split(","):
        who, _, position = part.partition("=")
        who = who.strip()
        try:
            at = Position(position.strip().upper())
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"positions look like Mario=P,Luigi=C, not {part!r}"
            ) from None
        if who in out:
            raise argparse.ArgumentTypeError(f"{who} is given two positions")
        if at in out.values():
            raise argparse.ArgumentTypeError(f"{at.label} is given twice")
        out[who] = at
    return out


def show(name: str, hud: SyntheticHUD, *, plays: bool) -> None:
    """Print a line for a HUD written, then its plays and failed checks."""
    status = "ok" if not hud.errors else "FAILED CHECKS"
    seed = "" if hud.seed is None else f"  (seed {hud.seed})"
    print(f"{name}  {status}  {hud}{seed}")
    for line in hud.plays if plays else ():
        print(f"    {line}")
    for e in hud.errors:
        print(f"    - {e}")


def parse_count(text: str) -> int:
    """A count of one or more."""
    try:
        count = int(text)
    except ValueError:
        count = 0
    if count < 1:
        raise argparse.ArgumentTypeError(f"--count is 1 or more, not {text!r}")
    return count


def build_parser() -> argparse.ArgumentParser:
    """The command line's arguments."""
    parser = argparse.ArgumentParser(
        prog="python -m pyrio.synthetic",
        description=f"Write Project Rio {CLIENT_VERSION} HUD files (hud.json + decoded.hud.json)",
    )
    parser.add_argument("--version", action="version", version=f"pyrio {__version__}")
    g = parser.add_argument_group("the moment (drawn the way real games go when left out)")
    g.add_argument("--inning", type=int, help="1-based; past innings-selected is extra innings")
    g.add_argument("--half", type=parse_side, help="top (away bats) or bottom (home bats)")
    g.add_argument("--outs", type=int, choices=[0, 1, 2])
    g.add_argument("--bases", type=parse_bases, help="'1,3', 'loaded', 'none' or '1=Toad,3=Mario'")
    g.add_argument("--balls", type=int, choices=[0, 1, 2, 3])
    g.add_argument("--strikes", type=int, choices=[0, 1, 2])
    g.add_argument("--score", type=parse_pair, help="exact score as AWAY-HOME, e.g. 2-2")
    g.add_argument("--lead", type=int, help="home minus away: 0 tied, -1 away by one")
    g.add_argument("--first-pitch", action="store_true", help="the game's very first pitch")
    g.add_argument(
        "--play-over", action="store_true", help="the file written after the play (Event Num …b)"
    )
    g.add_argument("--result", type=AtBatResult, help="how that play ended, e.g. HR, Single")

    t = parser.add_argument_group("teams")
    t.add_argument("--batter", help="who is at the plate")
    t.add_argument("--pitcher", help="who is on the mound")
    for side in ("away", "home"):
        t.add_argument(f"--{side}-roster", type=parse_roster, help="9 characters in batting order")
        t.add_argument(f"--{side}-captain")
        t.add_argument(f"--{side}-positions", type=parse_positions, help="e.g. Mario=P,Luigi=C")

    r = parser.add_argument_group("rules (the game mode's when left out)")
    r.add_argument("--tag-set-id", type=int, help="the lobby's game mode (TagSet id)")
    r.add_argument("--innings-selected", type=int, choices=INNINGS_CHOICES)
    r.add_argument("--duplicates", action=argparse.BooleanOptionalAction)
    r.add_argument("--superstars", action=argparse.BooleanOptionalAction)
    r.add_argument("--star-skills", action=argparse.BooleanOptionalAction)
    r.add_argument("--stars", type=parse_pair, help="star meters as AWAY-HOME, e.g. 3-0")
    r.add_argument("--star-chance", action=argparse.BooleanOptionalAction)
    r.add_argument("--no-mercy", action="store_true", help="turn the mercy rule off")
    r.add_argument("--stadium", help='e.g. "Mario Stadium"')

    p = parser.add_argument_group("players (the Rio usernames testing the resume)")
    p.add_argument("--away-player", help=f"away username, or {CPU_PLAYER} (default Player 1)")
    p.add_argument("--home-player", help=f"home username, or {CPU_PLAYER} (default Player 2)")
    p.add_argument("--away-port", type=int, help="0-3 for a player, 4-5 for a CPU (default 0 or 4)")
    p.add_argument("--home-port", type=int, help="0-3 for a player, 4-5 for a CPU (default 1 or 5)")

    f = parser.add_argument_group("from a real game")
    f.add_argument("--from-game", type=Path, metavar="STAT_FILE", help="a stat file")
    f.add_argument("--event", type=int, help="the event number to write the HUD at")

    o = parser.add_argument_group("output")
    o.add_argument(
        "--out-dir",
        type=Path,
        help="where hud.json + decoded.hud.json go; point it at the client's User/HudFiles "
        "to load it directly (default: synthetic-huds/<timestamp>)",
    )
    o.add_argument(
        "--count", type=parse_count, default=1, help="HUDs to write, each in its own folder"
    )
    o.add_argument("--suite", action="store_true", help=f"one HUD per situation ({len(SUITE)})")
    o.add_argument("--seed", type=int, help="random seed, for the same files again")
    o.add_argument("--plays", action="store_true", help="print the play-by-play up to the moment")
    o.add_argument("--force", action="store_true", help="replace HUDs already in the folder")
    return parser


# Arguments that pick the moment, which a real game or --suite decides itself.
_MOMENT = ("inning", "half", "outs", "bases", "balls", "strikes", "score", "lead", "result")
# Arguments that shape a simulated game, which a real game already has.
_SIMULATED = (
    "first_pitch",
    "batter",
    "pitcher",
    "away_roster",
    "home_roster",
    "away_captain",
    "home_captain",
    "away_positions",
    "home_positions",
    "tag_set_id",
    "innings_selected",
    "duplicates",
    "superstars",
    "star_skills",
    "stars",
    "star_chance",
    "stadium",
    "suite",
    "seed",
)


def _given(args: argparse.Namespace, names: tuple[str, ...]) -> list[str]:
    return [
        "--" + name.replace("_", "-")
        for name in names
        if getattr(args, name) is not None and getattr(args, name) is not False
    ]


def _check_free(directory: Path, *, force: bool) -> None:
    if not force and (directory / "hud.json").exists():
        raise FileExistsError(f"{directory / 'hud.json'} exists: pass --force to replace it")


def main(argv: list[str] | None = None) -> int:
    """Run the command line; returns the exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    event: int | None = args.event
    if args.from_game is not None:
        if event is None:
            parser.error("--from-game needs --event")
        clash = _given(args, (*_MOMENT, *_SIMULATED)) + (["--count"] if args.count != 1 else [])
        if clash:
            parser.error(f"--from-game takes the game's own moment and teams, not {clash[0]}")
    elif event is not None:
        parser.error("--event needs --from-game")
    if args.suite:
        clash = _given(args, ("first_pitch", "play_over", *_MOMENT))
        clash += ["--count"] if args.count != 1 else []
        if clash:
            parser.error(f"--suite picks its own moments, so it can't take {clash[0]}")
    out_root: Path = args.out_dir or Path("synthetic-huds") / datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )
    players: dict[str, Any] = {
        "away_player": args.away_player,
        "home_player": args.home_player,
        "away_port": args.away_port,
        "home_port": args.home_port,
    }
    try:
        if args.from_game is not None and event is not None:
            hud = hud_from_game(
                read_game(args.from_game),
                event,
                is_play_over=args.play_over,
                mercy_rule=not args.no_mercy,
                **players,
            )
            _check_free(out_root, force=args.force)
            hud.write(out_root)
            show(str(out_root), hud, plays=args.plays)
            return 1 if hud.errors else 0

        stars = args.stars or (None, None)
        base: dict[str, Any] = {
            "tag_set_id": args.tag_set_id,
            "innings_selected": args.innings_selected,
            "batter": args.batter,
            "pitcher": args.pitcher,
            "away_roster": args.away_roster,
            "home_roster": args.home_roster,
            "away_captain": args.away_captain,
            "home_captain": args.home_captain,
            "away_positions": args.away_positions,
            "home_positions": args.home_positions,
            "duplicates": args.duplicates,
            "superstars": args.superstars,
            "star_skills": args.star_skills,
            "away_stars": stars[0],
            "home_stars": stars[1],
            "is_star_chance": args.star_chance,
            "mercy_rule": not args.no_mercy,
            "stadium": args.stadium,
            **players,
        }
        failed = 0
        if args.suite:
            for name in SUITE:
                _check_free(out_root / name, force=args.force)
            for i, (name, overrides) in enumerate(SUITE.items()):
                seed = None if args.seed is None else args.seed + i
                kwargs: dict[str, Any] = {**base, **overrides, "seed": seed}
                hud = synthetic_hud(**kwargs)
                hud.write(out_root / name)
                show(name, hud, plays=args.plays)
                failed += bool(hud.errors)
            print(f"\nWrote {len(SUITE)} situations to {out_root}")
            return 1 if failed else 0
        score = args.score or (None, None)
        moment: dict[str, Any] = {
            "inning": args.inning,
            "batting_side": args.half,
            "outs": args.outs,
            "bases": args.bases,
            "balls": args.balls,
            "strikes": args.strikes,
            "away_score": score[0],
            "home_score": score[1],
            "lead": args.lead,
            "is_first_pitch": args.first_pitch,
            "is_play_over": args.play_over,
            "result": args.result,
        }
        if args.count == 1:
            dirs = [out_root]
        else:
            dirs = [out_root / f"hud_{i:03d}" for i in range(args.count)]
        for out_dir in dirs:
            _check_free(out_dir, force=args.force)
        for i, out_dir in enumerate(dirs):
            seed = None if args.seed is None else args.seed + i
            hud = synthetic_hud(**base, **moment, seed=seed)
            hud.write(out_dir)
            show(str(out_dir), hud, plays=args.plays)
            failed += bool(hud.errors)
        return 1 if failed else 0
    except (ValueError, RioError, OSError) as err:
        print(f"python -m pyrio.synthetic: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
