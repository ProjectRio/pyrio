"""Build the tables pyrio.synthetic plays its games from, out of real Rio games.

pyrio.synthetic plays a game plate appearance by plate appearance. What each
plate appearance does, how its runners move, who plays where, when a pitcher
is relieved and how many stars a side holds all come from the tables this
script writes to ``src/pyrio/synthetic/_data/tables.json.gz``, counted from a
local copy of Rio Web's database made by the rio-data skill
(``scripts/pull.py``). Only games from client 2.0.0 on whose event log covers
the whole game are counted.

Each plate appearance is split in two, and both halves are keyed by the
outs and occupied bases when it began (``"<outs><bases bitmask>"``):

- ``before``: how the runners moved before the final pitch (steals, caught
  stealing, pickoffs), as a whole; mostly nothing.
- ``final``: the result of the final pitch: the at-bat result, outs on the
  play, RBI, and where the batter and each runner ended up.

A runner move is ``[from, to, out type, steal]``: ``from`` 0 is the batter,
``to`` 4 is home, 255 is put out. The other tables are per character (batting
and pitching rate multipliers, fielding positions, how often each is picked)
or for the game as a whole (runs per half inning, relief, stars). Star pitches per
plate appearance and star hits, by result, count only games with stars in use.

Needs pandas and pyarrow, which aren't in pyrio's dev group (``pip install pandas
pyarrow`` into any environment). Usage:

    python tools/build_synthetic_tables.py [RIO_DATA_DIR]

Defaults to $RIO_DATA_DIR, else ~/rio_data. Rerun it after a fresh pull to
refresh the tables; the result is deterministic for a given copy.
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parents[1] / "src/pyrio/synthetic/_data/tables.json.gz"
MIN_VERSION = (2, 0, 0)
MIN_COUNT = 2  # drop transitions seen fewer times than this: mostly recording glitches
SHRINK_PA = 300  # pseudo plate appearances of league average added to each character's rates
OUT_BASE, HOME = 255, 4

# Batting categories the per-character multipliers are kept for, by AtBatResult id.
CATEGORIES = ("strikeout", "walk", "single", "double", "triple", "home_run", "out")
CATEGORY_OF = {1: 0, 2: 1, 3: 1, 7: 2, 8: 3, 9: 4, 10: 5}  # anything else is "out"
HOME_RUN_RESULT = 10
MODE_MIN_GAMES = 20  # how a mode's games were played is kept from this many on
# Rio Web tags (tag.id) that set a game mode's rules.
DUPLICATE_TAGS = frozenset({3, 66})  # Duplicate Characters (client code, gecko code)
SUPERSTARS_OFF = 10
STAR_SKILLS_OFF = 11
INNINGS_TAGS = {31: 5, 50: 7, 23: 9}  # Five Innings, Seven Innings, Default Nine Innings
UNLIMITED_EXTRAS_TAGS = frozenset({145, 306})  # Unlimited Extra Innings, Capped at 18
STAR_PITCH_NO_STAMINA = 139
TIRELESS = 61  # Pitcher never gets tired
HAZARDLESS = 12
BAN_TAGS = {195: 9}  # Bowser Is Banned: tag -> character id
PITCH_SAMPLES = 120  # real pitches kept per kind
PITCH_FIELDS = [
    "pitch_type",
    "charge_pitch_type",
    "star_pitch",
    "pitch_speed",
    "type_of_swing",
    "ball_position_strikezone",
    "in_strikezone",
    "bat_x_contact_pos",
    "bat_z_contact_pos",
]
CONTACT_FIELDS = [
    "type_of_contact",
    "charge_power_up",
    "charge_power_down",
    "input_direction",
    "input_direction_stick",
    "frame_of_swing_upon_contact",
    "ball_x_contact_pos",
    "ball_z_contact_pos",
    "rng1",
    "rng2",
    "rng3",
    "primary_result",
    "secondary_result",
]
FIELDING_FIELDS = ["position", "action", "jump", "bobble", "manual_select"]
STRIKEOUT_RESULT = 1
HIT_RESULTS = frozenset({7, 8, 9, HOME_RUN_RESULT})
STAR_SWING = 3  # type_of_swing
MAX_STAR_PITCHES = 3  # per plate appearance, as counted (more are counted as this many)
DEAD_BALLS = frozenset({STRIKEOUT_RESULT, 2, 3, HOME_RUN_RESULT})  # K, walk, HBP, home run


def load(data: Path, table: str, columns: list[str]) -> pd.DataFrame:
    return pd.read_parquet(data / f"{table}.parquet", columns=columns)


def version_ok(text: str) -> bool:
    try:
        parts = tuple(int(p) for p in str(text).split(".")[:3])
    except ValueError:
        return False
    return parts >= MIN_VERSION


def complete_games(data: Path) -> pd.Index:
    """Games whose event log opens at 0-0 in the top of the 1st and ends on the final score."""
    game = load(data, "game", ["game_id", "away_score", "home_score", "version"])
    game = game[game.version.map(version_ok)]
    event = load(
        data,
        "event",
        [
            "game_id",
            "event_num",
            "inning",
            "half_inning",
            "away_score",
            "home_score",
            "runner_on_0",
            "runner_on_1",
            "runner_on_2",
            "runner_on_3",
        ],
    ).sort_values(["game_id", "event_num"])
    event = event[event.game_id.isin(game.game_id)]
    runner = load(data, "runner", ["id", "result_base"])
    first = event.groupby("game_id").head(1).set_index("game_id")
    last = event.groupby("game_id").tail(1).set_index("game_id")
    scored = runner.loc[runner.result_base == HOME, "id"].to_numpy()
    cols = ["runner_on_0", "runner_on_1", "runner_on_2", "runner_on_3"]
    runs = last[cols].isin(scored).sum(axis=1)
    away = last.away_score + runs.where(last.half_inning == 0, 0)
    home = last.home_score + runs.where(last.half_inning == 1, 0)
    final = game.set_index("game_id").reindex(last.index)
    opens = (
        (first.inning == 1)
        & (first.half_inning == 0)
        & (first.away_score == 0)
        & (first.home_score == 0)
    )
    closes = (away == final.away_score) & (home == final.home_score)
    return pd.Index(last.index[opens & closes])


def main(argv: list[str]) -> int:
    data = Path(argv[1] if len(argv) > 1 else os.environ.get("RIO_DATA_DIR", "~/rio_data"))
    data = data.expanduser()
    games = complete_games(data)
    if limit := os.environ.get("SYNTHETIC_TABLES_LIMIT"):  # for a quick trial run
        games = games[: int(limit)]
    print(f"{len(games):,} complete games from {'.'.join(map(str, MIN_VERSION))} on")

    cgs = load(
        data,
        "character_game_summary",
        ["id", "game_id", "char_id", "team_id", "roster_loc", "captain", "superstar"],
    )
    cgs = cgs[cgs.game_id.isin(games)]
    char_of = dict(zip(cgs.id, cgs.char_id, strict=True))
    star_of = dict(zip(cgs.id, cgs.superstar.astype(int), strict=True))

    event = load(
        data,
        "event",
        [
            "game_id",
            "event_num",
            "pitcher_id",
            "batter_id",
            "runner_on_0",
            "runner_on_1",
            "runner_on_2",
            "runner_on_3",
            "pitch_summary_id",
            "inning",
            "half_inning",
            "away_stars",
            "home_stars",
            "star_chance",
            "outs",
            "balls",
            "strikes",
            "result_num_of_outs",
            "result_rbi",
            "result_of_ab",
        ],
    )
    event = event[event.game_id.isin(games)].sort_values(["game_id", "event_num"])
    runner = load(
        data,
        "runner",
        ["id", "runner_character_game_summary_id", "result_base", "out_type", "steal"],
    ).set_index("id")
    for k in range(4):
        joined = runner.reindex(event[f"runner_on_{k}"].to_numpy())
        event[f"r{k}"] = joined.runner_character_game_summary_id.to_numpy()
        event[f"to{k}"] = joined.result_base.to_numpy()
        event[f"ot{k}"] = joined.out_type.to_numpy()
        event[f"st{k}"] = joined.steal.to_numpy()

    pitch = load(data, "pitch_summary", ["id", "star_pitch", "type_of_swing"]).set_index("id")
    joined = pitch.reindex(event.pitch_summary_id.to_numpy())
    event["star_pitch"] = joined.star_pitch.fillna(0).astype(int).to_numpy()
    event["star_swing"] = (joined.type_of_swing == STAR_SWING).to_numpy()

    tables = Tables(char_of, star_of)
    for _, frame in event.groupby("game_id", sort=False):
        tables.add_game(frame)
    tables.add_positions(data, games)
    tables.add_pitches(data, event)
    tables.add_picks(cgs)
    tables.add_modes(data)
    tables.write(OUT, len(games))
    return 0


def _int(value: Any) -> int | None:
    return None if value is None or (isinstance(value, float) and np.isnan(value)) else int(value)


class Tables:
    def __init__(self, char_of: dict[int, int], star_of: dict[int, int]) -> None:
        self.char_of, self.star_of = char_of, star_of
        self.before: dict[int, Counter[tuple[Any, ...]]] = defaultdict(Counter)
        self.final: dict[int, Counter[tuple[Any, ...]]] = defaultdict(Counter)
        self.events: dict[int, Counter[int]] = defaultdict(Counter)
        self.counts: Counter[tuple[int, int]] = Counter()
        self.half_runs: Counter[int] = Counter()
        self.batting: dict[tuple[int, int], Counter[int]] = defaultdict(Counter)
        self.pitching: dict[tuple[int, int], Counter[int]] = defaultdict(Counter)
        self.relief_seen: Counter[int] = Counter()
        self.relief_made: Counter[int] = Counter()
        self.stars: Counter[tuple[int, int]] = Counter()
        self.star_chance: Counter[bool] = Counter()
        self.stars_on = False
        self.star_pitches: dict[int, Counter[int]] = defaultdict(Counter)
        self.star_hits: dict[int, Counter[bool]] = defaultdict(Counter)
        self.positions: dict[int, Counter[int]] = defaultdict(Counter)
        self.picks: Counter[int] = Counter()
        self.order: dict[int, Counter[int]] = defaultdict(Counter)
        self.captains: Counter[int] = Counter()
        self.superstar_teams: Counter[bool] = Counter()
        self.dropped = 0
        self.drop_why: Counter[tuple[int, str]] = Counter()
        self.pitches: dict[str, list[list[Any]]] = {}
        self.pitch_fields: list[str] = []
        self.modes: dict[str, dict[str, Any]] = {}

    # -- plate appearances ---------------------------------------------------
    def add_game(self, frame: pd.DataFrame) -> None:
        rows = frame.to_dict("records")
        stars_on = (frame.away_stars.max() or 0) > 0 or (frame.home_stars.max() or 0) > 0
        self.stars_on = bool(stars_on)
        runs_allowed: Counter[int] = Counter()
        last_pitcher: dict[int, int] = {}
        pa: list[dict[str, Any]] = []
        half_key = None
        half_runs = 0
        half_complete = False
        for i, row in enumerate(rows):
            key = (row["inning"], row["half_inning"])
            if key != half_key:
                if half_key is not None and half_complete:
                    self.half_runs[half_runs] += 1
                half_key, half_runs, half_complete = key, 0, False
            if row["pitch_summary_id"] is not None and not pd.isna(row["pitch_summary_id"]):
                self.counts[(int(row["balls"]), int(row["strikes"]))] += 1
            pa.append(cast("dict[str, Any]", row))
            nxt = rows[i + 1] if i + 1 < len(rows) else None
            ends = (
                row["result_of_ab"] != 0
                or nxt is None
                or nxt["batter_id"] != row["batter_id"]
                or (nxt["inning"], nxt["half_inning"]) != key
            )
            if not ends:
                continue
            first = pa[0]
            fielding = 1 - int(first["half_inning"])
            pitcher = int(first["pitcher_id"])
            old = last_pitcher.get(fielding)
            if old is not None:
                stamina = max(0, 10 - runs_allowed[old])
                self.relief_seen[stamina] += 1
                if old != pitcher:
                    self.relief_made[stamina] += 1
            last_pitcher[fielding] = pitcher
            if stars_on:
                batting_stars = first["away_stars"] if fielding == 1 else first["home_stars"]
                fielding_stars = first["home_stars"] if fielding == 1 else first["away_stars"]
                self.stars[(int(batting_stars), int(fielding_stars))] += 1
            self.star_chance[bool(first["star_chance"])] += 1
            runs, outs_after = self.add_pa(pa)
            runs_allowed[pitcher] += runs
            half_runs += runs
            if outs_after >= 3:
                half_complete = True
            pa = []
        if half_key is not None and half_complete:
            self.half_runs[half_runs] += 1

    def add_pa(self, pa: list[dict[str, Any]]) -> tuple[int, int]:
        """Record one plate appearance. Returns (runs, outs after)."""
        first, last = pa[0], pa[-1]
        start = state_key(first)
        # Where each runner on base at the start went before the final pitch.
        where = {int(first[f"r{b}"]): b for b in (1, 2, 3) if _int(first[f"r{b}"]) is not None}
        origin = dict(where)
        stole: Counter[int] = Counter()
        outs_before = 0
        runs = 0
        for row in pa[:-1] if last["result_of_ab"] != 0 else pa:
            for b in (1, 2, 3):
                cgs = _int(row[f"r{b}"])
                to = _int(row[f"to{b}"])
                if cgs is None or to is None or cgs not in where:
                    continue
                steal = _int(row[f"st{b}"]) or 0
                if to == OUT_BASE:
                    where[cgs] = OUT_BASE
                    outs_before += 1
                elif to == HOME:
                    where[cgs] = HOME
                    runs += 1
                elif 1 <= to <= 3:
                    if steal in (2, 3) and to > b:
                        stole[cgs] += 1
                    where[cgs] = to
        before = tuple(
            sorted((origin[cgs], to, stole[cgs]) for cgs, to in where.items() if origin[cgs] != to)
        )
        before_runs = runs
        outs = int(first["outs"]) + outs_before
        if outs >= 3:
            self.before[start][(min(outs_before, 3), before)] += 1
            return runs, 3
        if last["result_of_ab"] == 0:
            self.drop_why[(0, "unfinished")] += 1
            self.dropped += 1
            return runs, outs
        # The final pitch, from the state it was thrown in.
        self.before[start][(outs_before, before)] += 1
        result = int(last["result_of_ab"])
        outs_on_play = int(last["result_num_of_outs"] or 0)
        moves = []
        bases_after: list[int] = []
        on = [k for k in range(4) if _int(last[f"r{k}"]) is not None]
        for k in on:
            to = _int(last[f"to{k}"])
            if result in DEAD_BALLS:
                # The file leaves these at 0: the game moves everyone itself.
                if result == HOME_RUN_RESULT:
                    to = HOME
                elif result == STRIKEOUT_RESULT:
                    to = OUT_BASE if k == 0 else k
                else:
                    to = forced_base(k, on)
            if to is None:
                self.drop_why[(result, "no result base")] += 1
                self.dropped += 1
                return runs, outs
            moves.append((k, to, _int(last[f"ot{k}"]) or 0, _int(last[f"st{k}"]) or 0))
            if 1 <= to <= 3:
                bases_after.append(to)
        outs_after = int(last["outs"]) + outs_on_play
        if outs_after < 3:
            batter_gone = all(m[0] != 0 for m in moves)
            if (
                batter_gone
                or len(set(bases_after)) != len(bases_after)
                or any(m[1] == 0 for m in moves)
                or sum(m[1] == OUT_BASE for m in moves) != outs_on_play
            ):
                why = (
                    "batter gone"
                    if batter_gone
                    else "same base"
                    if len(set(bases_after)) != len(bases_after)
                    else "base 0"
                    if any(m[1] == 0 for m in moves)
                    else "outs"
                )
                self.drop_why[(result, why)] += 1
                self.dropped += 1
                return before_runs, outs
        runs += sum(m[1] == HOME for m in moves)
        rbi = int(last["result_rbi"] or 0)
        self.final[state_key(last)][(result, outs_on_play, rbi, tuple(moves))] += 1
        self.events[result][min(len(pa), 15)] += 1
        if self.stars_on:
            star_pitches = sum(int(row["star_pitch"]) for row in pa)
            self.star_pitches[result][min(star_pitches, MAX_STAR_PITCHES)] += 1
            if result in HIT_RESULTS:
                self.star_hits[result][bool(last["star_swing"])] += 1
        batter = int(last["batter_id"])
        pitcher = int(last["pitcher_id"])
        category = CATEGORY_OF.get(result, 6)
        if batter in self.char_of:
            self.batting[(self.char_of[batter], self.star_of[batter])][category] += 1
        if pitcher in self.char_of:
            self.pitching[(self.char_of[pitcher], self.star_of[pitcher])][category] += 1
        return runs, min(outs_after, 3)

    # -- characters ----------------------------------------------------------
    def add_positions(self, data: Path, games: pd.Index) -> None:
        cols = [f"pitches_at_{p}" for p in ("p", "c", "1b", "2b", "3b", "ss", "lf", "cf", "rf")]
        pos = load(data, "character_position_summary", ["id", "game_id", *cols])
        pos = pos[pos.game_id.isin(games)]
        cgs = load(data, "character_game_summary", ["character_position_summary_id", "char_id"])
        merged = pos.merge(cgs, left_on="id", right_on="character_position_summary_id")
        counts = merged[cols].to_numpy()
        has = counts.sum(axis=1) > 0
        primary = counts.argmax(axis=1)
        for char, position, ok in zip(merged.char_id, primary, has, strict=True):
            if ok:
                self.positions[int(char)][int(position)] += 1

    def add_pitches(self, data: Path, event: pd.DataFrame) -> None:
        """Real pitches and swings, by what they led to, to simulate again for another batter."""
        pitch = load(data, "pitch_summary", ["id", "contact_summary_id", *PITCH_FIELDS]).set_index(
            "id"
        )
        contact = load(data, "contact_summary", ["id", "fielding_summary_id", *CONTACT_FIELDS])
        contact = contact.set_index("id")
        fielding = load(data, "fielding_summary", ["id", *FIELDING_FIELDS]).set_index("id")
        rows = event[event.pitch_summary_id.notna()][["pitch_summary_id", "result_of_ab"]]
        p = pitch.reindex(rows.pitch_summary_id.to_numpy())
        c = contact.reindex(p.contact_summary_id.to_numpy())
        f = fielding.reindex(c.fielding_summary_id.to_numpy())
        frame = pd.concat(
            [
                p[PITCH_FIELDS].reset_index(drop=True),
                c[CONTACT_FIELDS].reset_index(drop=True),
                f[FIELDING_FIELDS].reset_index(drop=True),
            ],
            axis=1,
        )
        frame["result"] = rows.result_of_ab.to_numpy()
        frame = frame[(frame.type_of_swing != 3) & (frame.star_pitch == 0)]  # no star moves
        has_contact = frame.type_of_contact.notna()
        kinds = {
            "foul": (frame.result == 0) & has_contact & (frame.primary_result == 1),
            "ball": (frame.result == 0)
            & ~has_contact
            & (frame.type_of_swing == 0)
            & (frame.in_strikezone == 0),
            "strike": (frame.result == 0)
            & ~has_contact
            & ((frame.type_of_swing != 0) | (frame.in_strikezone == 1)),
        }
        for result in sorted(frame.result.unique()):
            if result != 0:
                kinds[str(int(result))] = frame.result == result
        fields = [*PITCH_FIELDS, *CONTACT_FIELDS, *FIELDING_FIELDS]
        for kind, mask in kinds.items():
            sample = frame[mask]
            sample = sample.sample(min(len(sample), PITCH_SAMPLES), random_state=0)
            self.pitches[kind] = [
                [
                    None if pd.isna(v) else (round(float(v), 6) if isinstance(v, float) else int(v))
                    for v in row
                ]
                for row in sample[fields].itertuples(index=False)
            ]
        self.pitch_fields = fields

    def add_modes(self, data: Path) -> None:
        """Each game mode (a Rio Web tag set): its tags' rules, and how its games went."""
        tag_set = load(data, "tag_set", ["id", "name", "type"])
        links = load(data, "tag_set_tag", ["tag_id", "tagset_id"])
        game = load(data, "game", ["game_id", "stadium_id", "innings_selected"])
        history = load(data, "game_history", ["game_id", "tag_set_id"]).dropna()
        cgs = load(data, "character_game_summary", ["game_id", "team_id", "superstar"])
        star_teams = cgs.groupby(["game_id", "team_id"]).superstar.all().groupby("game_id").sum()
        played = history.merge(game, on="game_id")
        played["superstar_teams"] = played.game_id.map(star_teams).fillna(0)
        for row in tag_set.itertuples(index=False):
            tags = set(links.tag_id[links.tagset_id == row.id].astype(int))
            games = played[played.tag_set_id == row.id]
            mode: dict[str, Any] = {
                "name": row.name,
                "type": row.type,
                "games": len(games),
                "duplicates": bool(tags & DUPLICATE_TAGS),
                "superstars": False if SUPERSTARS_OFF in tags else None,
                "star_skills": STAR_SKILLS_OFF not in tags,
                "innings": next((n for t, n in INNINGS_TAGS.items() if t in tags), None),
                "unlimited_extra_innings": bool(tags & UNLIMITED_EXTRAS_TAGS),
                "star_pitch_stamina": STAR_PITCH_NO_STAMINA not in tags,
                "tireless_pitchers": TIRELESS in tags,
                "hazards": HAZARDLESS not in tags,
                "banned": sorted(c for t, c in BAN_TAGS.items() if t in tags),
            }
            if len(games) >= MODE_MIN_GAMES:
                mode["superstar_teams"] = round(
                    float(games.superstar_teams.sum()) / (2 * len(games)), 4
                )
                mode["stadiums"] = [int((games.stadium_id == s).sum()) for s in range(7)]
                mode["innings_selected"] = {
                    str(k): int(v)
                    for k, v in games.innings_selected.astype(int).value_counts().items()
                }
            self.modes[str(int(cast("int", row.id)))] = mode

    def add_picks(self, cgs: pd.DataFrame) -> None:
        self.picks.update(int(c) for c in cgs.char_id)
        for char, slot in zip(cgs.char_id, cgs.roster_loc, strict=True):
            self.order[int(char)][int(slot)] += 1
        self.captains.update(int(c) for c in cgs.char_id[cgs.captain.astype(bool)])
        teams = cgs.groupby(["game_id", "team_id"]).superstar.agg(["sum", "count"])
        for total, count in zip(teams["sum"], teams["count"], strict=True):
            self.superstar_teams[bool(total == count)] += 1
        mixed = (teams["sum"] > 0) & (teams["sum"] < teams["count"])
        print(f"teams with some but not all superstars: {int(mixed.sum())}")

    # -- output --------------------------------------------------------------
    def multipliers(self, table: dict[tuple[int, int], Counter[int]]) -> dict[str, list[float]]:
        league: Counter[int] = Counter()
        for counter in table.values():
            league.update(counter)
        total = sum(league.values())
        rate = [league[c] / total for c in range(len(CATEGORIES))]
        out: dict[str, list[float]] = {}
        for (char, star), counter in sorted(table.items()):
            n = sum(counter.values())
            out[f"{char},{star}"] = [
                round(((counter[c] + SHRINK_PA * rate[c]) / (n + SHRINK_PA)) / rate[c], 4)
                for c in range(len(CATEGORIES))
            ]
        return out

    def write(self, path: Path, games: int) -> None:
        def transitions(table: dict[int, Counter[tuple[Any, ...]]]) -> dict[str, list[Any]]:
            return {
                str(state): [
                    [n, *map(list_of, key)]
                    for key, n in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))
                    if n >= MIN_COUNT
                ]
                for state, counter in sorted(table.items())
            }

        relief = [
            round(self.relief_made[s] / self.relief_seen[s], 5) if self.relief_seen[s] else 0.0
            for s in range(11)
        ]
        tables = {
            "source": {
                "games": games,
                "min_version": ".".join(map(str, MIN_VERSION)),
                "plate_appearances": sum(sum(c.values()) for c in self.final.values()),
                "dropped": self.dropped,
            },
            "categories": list(CATEGORIES),
            "before": transitions(self.before),
            "final": transitions(self.final),
            "events_per_pa": {
                str(r): [c[k] for k in range(16)] for r, c in sorted(self.events.items())
            },
            "counts": [[b, s, n] for (b, s), n in sorted(self.counts.items())],
            "half_runs": [self.half_runs[r] for r in range(max(self.half_runs) + 1)],
            "batting": self.multipliers(self.batting),
            "pitching": self.multipliers(self.pitching),
            "relief": relief,
            "positions": {
                str(c): [cnt[p] for p in range(9)] for c, cnt in sorted(self.positions.items())
            },
            "picks": {str(c): [self.picks[c], self.captains[c]] for c in sorted(self.picks)},
            "order": {str(c): [cnt[k] for k in range(9)] for c, cnt in sorted(self.order.items())},
            "superstar_teams": round(
                self.superstar_teams[True] / sum(self.superstar_teams.values()), 4
            ),
            "stars": [[b, f, n] for (b, f), n in sorted(self.stars.items())],
            "star_chance": round(self.star_chance[True] / sum(self.star_chance.values()), 5),
            "star_pitches": {
                str(r): [c[k] for k in range(MAX_STAR_PITCHES + 1)]
                for r, c in sorted(self.star_pitches.items())
            },
            "star_hits": {str(r): [c[False], c[True]] for r, c in sorted(self.star_hits.items())},
            "pitch_fields": self.pitch_fields,
            "pitches": self.pitches,
            "modes": self.modes,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = (json.dumps(tables, separators=(",", ":"), sort_keys=True) + "\n").encode()
        path.write_bytes(gzip.compress(raw, mtime=0))
        dropped = sorted(self.drop_why.items(), key=lambda kv: -kv[1])[:15]
        print(f"plate appearances dropped as inconsistent, by (result, why): {dropped}")
        print(f"wrote {path} ({path.stat().st_size / 1024:.0f} KiB); {tables['source']}")


def state_key(row: dict[str, Any]) -> int:
    bases = sum(1 << (b - 1) for b in (1, 2, 3) if _int(row[f"r{b}"]) is not None)
    return int(row["outs"]) * 8 + bases


def forced_base(base: int, on: list[int]) -> int:
    """Where a walk puts whoever is on ``base`` (0 is the batter): forced runners move up one."""
    return base + 1 if all(b in on for b in range(base)) else base


def list_of(value: Any) -> Any:
    if isinstance(value, tuple):
        return [list_of(v) for v in value]
    return value


if __name__ == "__main__":
    sys.exit(main(sys.argv))
