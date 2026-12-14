"""``hud_from_game``: the HUD a client wrote, or would have, at an event of a real game."""

from __future__ import annotations

import warnings
from typing import TYPE_CHECKING

from .._codes import (
    AtBatResult,
    DeadBallReason,
    FielderAction,
    ManualSelect,
    OutType,
    Position,
    Side,
    StealType,
    SwingType,
)
from .._errors import StatFileError
from ._api import NO_TAG_SET, SyntheticHUD, play_by_play
from ._box import box_score
from ._checks import CPU_PLAYER, check_all
from ._hud import HudRunner, Moment, Previous, assemble, render
from ._pitches import FirstFielder
from ._play import Lineup, Play, RunnerMove, runs_count
from ._tables import BASE_GAME, HOME, OUT, GameMode, tables

if TYPE_CHECKING:
    from .._game import Event, Game, Team

_ALL_POSITIONS = tuple(Position)


def hud_from_game(
    game: Game,
    event_number: int,
    *,
    is_play_over: bool = False,
    away_player: str | None = None,
    home_player: str | None = None,
    away_port: int | None = None,
    home_port: int | None = None,
    mercy_rule: bool = True,
) -> SyntheticHUD:
    """The HUD a 2.3.0 client writes at an event of a real game.

    ``event_number`` is the event's :attr:`~pyrio.Event.number`. By default the file
    is the one written before the pitch (``Event Num`` ending ``a``); with
    ``is_play_over``, the one written after it, which the client doesn't write after
    the play that ends the game. The result's ``seed`` is ``None``. The box score is
    counted from the game's events up to that point the way the client counts it. A
    stat file doesn't record every fielder's position on every pitch, so positions
    other than pitcher and catcher are where each character fielded most.
    ``away_player`` and ``home_player`` replace the game's Rio usernames, so the file
    loads on other accounts. A file from an old client can hold data no game could
    (two runners in one roster spot, say): the result's ``errors`` say so.

    Raises:
        ValueError: if the game has no event ``event_number``, or with ``is_play_over``
            it's the play that ended the game.
        StatFileError: if the stat file has a team no client could field, such as a
            captain who can't captain.
    """
    numbers = [e.number for e in game.events]
    if event_number not in numbers:
        raise ValueError(f"game {game.id:x} has no event {event_number}")
    index = numbers.index(event_number)
    result = game.result
    if is_play_over and index == len(numbers) - 1 and result.quit_by is None and not result.crashed:
        raise ValueError(
            f"event {event_number} is the play that ended game {game.id:x}: "
            "the client writes no file after it"
        )
    for team in (game.away, game.home):
        captain = team.captain.character
        if not captain.is_captain:
            raise StatFileError(
                f"the {team.side.value.lower()} captain is {captain.label}, "
                "who can't captain a team"
            )
    current = game.events[index]
    lineups = (
        _lineup(game.away, away_player, away_port, 0),
        _lineup(game.home, home_player, home_port, 1),
    )
    mode = BASE_GAME
    if game.tag_set_id is not None and game.tag_set_id != NO_TAG_SET:
        found = tables().modes.get(game.tag_set_id)
        if found is None:
            warnings.warn(
                f"game mode {game.tag_set_id} isn't one pyrio knows: using the base game's rules",
                stacklevel=2,
            )
        else:
            mode = found
    plays = [_play(e, lineups, mode) for e in game.events[: index + 1]]
    before = plays[:index]
    state = current.state
    batting = state.batting_side
    header = box_score(before, state.inning)
    box = box_score(plays if is_play_over else before, state.inning)
    fielding = batting.other
    pitcher = current.pitcher_spot.index
    for b in (header, box):
        b.spots(fielding)[pitcher].was_pitcher = True
    previous_event = current if is_play_over else (game.events[index - 1] if index else None)
    fielders = _fielders(current, lineups)
    at_lineups = tuple(
        Lineup(
            side=lu.side,
            roster=lu.roster,
            captain=lu.captain,
            positions=list(fielders[lu.side]),
            is_superstar=lu.is_superstar,
            player=lu.player,
            port=lu.port,
        )
        for lu in lineups
    )
    moment = Moment(
        game_id=game.id,
        tag_set_id=NO_TAG_SET if game.tag_set_id is None else game.tag_set_id,
        stadium=game.stadium,
        innings_selected=game.innings_selected,
        star_skills=_star_skills(game),
        mercy_rule=mercy_rule,
        event_number=event_number,
        play_over=is_play_over,
        lineups=(at_lineups[0], at_lineups[1]),
        inning=state.inning,
        side=batting,
        balls=state.balls,
        strikes=state.strikes,
        outs=state.outs,
        star_chance=state.is_star_chance,
        stars=(state.away_stars or 0, state.home_stars or 0),
        pitcher_stamina=state.pitcher_stamina,
        chemistry_links=state.chemistry_links_on_base,
        outs_during_play=(current.outs_during_play or 0) if is_play_over else 0,
        pitcher=pitcher,
        batter=current.batter_spot.index,
        cursors=_cursors(game.events[:index], current),
        header=header,
        box=box,
        runners=_runners(current, is_play_over),
        previous=_previous(previous_event, lineups) if previous_event else None,
    )
    hud = assemble(moment)
    encoded = render(hud, decoded=False)
    decoded = render(hud, decoded=True)
    _snap, errors = check_all(encoded, decoded)
    return SyntheticHUD(
        encoded=encoded,
        decoded=decoded,
        errors=tuple(errors),
        plays=tuple(play_by_play(before, (at_lineups[0], at_lineups[1]))),
        seed=None,
    )


def _lineup(team: Team, player: str | None, port: int | None, default_port: int) -> Lineup:
    roster = [spot.character for spot in team.roster]
    name = player if player is not None else team.player
    return Lineup(
        side=team.side,
        roster=roster,
        captain=team.captain.index,
        positions=list(_home_positions(team)),
        is_superstar=any(spot.is_superstar for spot in team.roster),
        player=name,
        port=port if port is not None else (4 if name == CPU_PLAYER else default_port),
    )


def _home_positions(team: Team) -> tuple[Position, ...]:
    """Where each spot fielded most, as one of each position."""
    counts: list[tuple[int, int, Position]] = []
    for spot in team.roster:
        per = spot.pitches_per_position or spot.batters_per_position or {}
        counts.extend((n, spot.index, p) for p, n in per.items())
    assigned: dict[int, Position] = {}
    for _n, slot, position in sorted(counts, key=lambda c: (-c[0], c[1], c[2].id)):
        if slot not in assigned and position not in assigned.values():
            assigned[slot] = position
    free = [p for p in _ALL_POSITIONS if p not in assigned.values()]
    for slot in range(9):
        if slot not in assigned:
            assigned[slot] = free.pop(0)
    return tuple(assigned[s] for s in range(9))


def _fielders(event: Event, lineups: tuple[Lineup, Lineup]) -> dict[Side, tuple[Position, ...]]:
    """Each side's positions at an event: the pitcher and catcher are the event's."""
    fielding = event.state.batting_side.other
    out: dict[Side, tuple[Position, ...]] = {}
    for lineup in lineups:
        positions = list(lineup.positions)
        if lineup.side is fielding:
            for spot, position in (
                (event.pitcher_spot.index, Position.PITCHER),
                (event.catcher_spot.index, Position.CATCHER),
            ):
                other = positions.index(position)
                positions[other], positions[spot] = positions[spot], positions[other]
        out[lineup.side] = tuple(positions)
    return out


def _play(event: Event, lineups: tuple[Lineup, Lineup], mode: GameMode) -> Play:
    state = event.state
    batting = state.batting_side
    fielders = _fielders(event, lineups)[batting.other]
    bases: list[int | None] = [None, None, None]
    moves: list[RunnerMove] = []
    stolen: list[int] = []
    for runner in event.runners:
        if 1 <= runner.initial_base <= 3:
            bases[runner.initial_base - 1] = runner.spot.index
        end = OUT if runner.result_base is None else runner.result_base
        if end != runner.initial_base:
            moves.append(
                RunnerMove(
                    runner.spot.index, runner.initial_base, end, runner.out_type, runner.steal
                )
            )
        if (
            event.result is AtBatResult.NONE
            and runner.steal is not StealType.NONE
            and runner.result_base is not None
            and runner.result_base > runner.initial_base
        ):
            stolen.append(runner.spot.index)
    putouts = tuple(
        (fielders.index(Position.CATCHER), Position.CATCHER)
        for m in moves
        if m.out_type is OutType.STRIKEOUT
    )
    pitch = event.pitch
    big_play = None
    fielding = event.fielding
    if fielding is not None and fielding.action not in (None, FielderAction.NONE):
        big_play = fielding.spot.index
    star_pitch = pitch is not None and pitch.is_star
    return Play(
        inning=state.inning,
        side=batting,
        batter=event.batter_spot.index,
        pitcher=event.pitcher_spot.index,
        fielders=fielders,
        outs=state.outs,
        bases=(bases[0], bases[1], bases[2]),
        result=event.result,
        outs_on_play=event.outs_during_play or 0,
        rbi=event.rbi,
        moves=tuple(moves),
        events=1,
        pitches=int(pitch is not None),
        starts_at_bat=state.balls == 0 and state.strikes == 0,
        star_pitches=int(star_pitch),
        star_hit=pitch is not None and pitch.swing is SwingType.STAR and event.result.is_hit,
        stolen=tuple(stolen),
        putouts=putouts,
        fielder=fielding.position if fielding else None,
        big_play=big_play,
        drains=_drains(event, mode),
    )


def _play_runs(event: Event) -> int:
    moves = [
        RunnerMove(r.spot.index, r.initial_base, HOME, r.out_type, r.steal)
        if r.result_base == HOME
        else RunnerMove(r.spot.index, r.initial_base, OUT, r.out_type, r.steal)
        for r in event.runners
        if r.result_base in (HOME, None)
    ]
    if not runs_count(event.state.outs, event.result, moves):
        return 0
    return sum(1 for m in moves if m.end == HOME)


def _drains(event: Event, mode: GameMode) -> int:
    """Stamina a pitch takes (``stat_tracking.c``): a point for every run scored on it,
    and one for a star pitch unless the game mode spares it."""
    pitch = event.pitch
    if pitch is None or mode.tireless_pitchers:
        return 0
    return _play_runs(event) + int(pitch.is_star and mode.star_pitch_stamina)


def _cursors(before: tuple[Event, ...], current: Event) -> tuple[int, int]:
    """Who is up next for each side: the batter now, and the other side's next batter."""
    nxt = {Side.AWAY: 0, Side.HOME: 0}
    for e in before:
        side = e.state.batting_side
        nxt[side] = (
            (e.batter_spot.index + 1) % 9
            if e.result is not AtBatResult.NONE
            else e.batter_spot.index
        )
    nxt[current.state.batting_side] = current.batter_spot.index
    return nxt[Side.AWAY], nxt[Side.HOME]


def _runners(event: Event, is_play_over: bool) -> tuple[HudRunner, ...]:
    out: list[HudRunner] = []
    for runner in sorted(event.runners, key=lambda r: r.initial_base):
        label = "Batter" if runner.initial_base == 0 else f"{runner.initial_base}B"
        if not is_play_over:
            out.append(
                HudRunner(
                    label=label,
                    slot=runner.spot.index,
                    character=runner.spot.character,
                    initial_base=runner.initial_base,
                    result_base=runner.initial_base,
                )
            )
            continue
        out.append(
            HudRunner(
                label=label,
                slot=runner.spot.index,
                character=runner.spot.character,
                initial_base=runner.initial_base,
                result_base=OUT if runner.result_base is None else runner.result_base,
                out_type=runner.out_type,
                out_location=runner.out_base or 0,
                steal=runner.steal,
            )
        )
    return tuple(out)


def _previous(event: Event, lineups: tuple[Lineup, Lineup]) -> Previous:
    fielding = event.state.batting_side.other
    fld = lineups[0] if fielding is Side.AWAY else lineups[1]
    fielder = None
    f = event.fielding
    if f is not None and f.position is not None:
        fielder = (
            f.spot.index,
            f.spot.character,
            FirstFielder(
                position=f.position,
                action=f.action or FielderAction.NONE,
                jumped=bool(f.jumped),
                manual_select=f.manual_select or ManualSelect.NONE,
                location=f.location,
                bobble=f.bobble,
            ),
        )
    return Previous(
        rbi=event.rbi,
        dead_ball=event.dead_ball_reason or DeadBallReason.NONE,
        result=event.result,
        pitcher_side=fielding,
        pitcher=fld.roster[event.pitcher_spot.index],
        pitch=event.pitch,
        contact=event.contact,
        fielder=fielder,
    )


def _star_skills(game: Game) -> bool:
    return any(
        (e.state.away_stars or 0) or (e.state.home_stars or 0) or (e.pitch and e.pitch.is_star)
        for e in game.events
    )
