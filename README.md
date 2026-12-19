# pyrio

```
pip install projectrio
```

The distribution is **`projectrio`**; the import is `pyrio`. (`pip install pyrio`
installs an unrelated library.)

pyrio is Python for [Project Rio](https://www.projectrio.online/), the online layer
over Mario Superstar Baseball. It reads the stat files Rio writes after every game
into typed objects, wraps the Rio web API, and carries the game's own data and math:
characters and their attributes, stadium geometry, the hit simulation, ratings and
derived stats.

`import pyrio` needs nothing outside the standard library. Each heavier job is an
optional extra:

| Extra | Adds | For |
|---|---|---|
| `projectrio[web]` | httpx | `pyrio.web`, the API client |
| `projectrio[pandas]` | pandas | `pyrio.pandas.frame()` |
| `projectrio[plot]` | matplotlib | `pyrio.plot` |
| `projectrio[all]` | all three | |

Python 3.11 or later.

## Stat files

```python
import pyrio

game = pyrio.read_game("20260618T191655_SpiceOrange-Vs-MattGree_3896251267.json")
game.stadium                # <Stadium.BOWSER_CASTLE: 4>
game.result.winner          # <Side.HOME: 'Home'>
game.home.captain.character # <Character.MARIO: 0>
game.home.batting.ops       # 1.138...

for event in game.events:
    if event.is_hit and event.contact:
        print(event.batter.label, event.result.label, event.contact.power)
```

Events group into at-bats and half innings, and searching them is a comprehension
over the enums and a few predicates:

```python
from pyrio import AtBatResult, Bases

star_chances = [ab for ab in game.at_bats if ab.is_star_chance]
long_at_bats = [ab for ab in game.at_bats if ab.pitches >= 6]
two_out_rbi = [e for e in game.events if e.state.outs == 2 and e.rbi]
sac_flies = [e for e in game.events if e.result is AtBatResult.SACRIFICE_FLY]
wall_jumps = [e for e in game.events if e.has_wall_jump]
runner_on_third = [e for e in game.events if Bases.THIRD in e.state.bases]
```

`read_game` takes a path, an open file or an already-parsed dict, and reads any
client from 0.1.7 on, encoded or decoded. Every per-version difference (the 1.9.2
home/away flip, hex and decimal game ids, the pre-2.3.0 result labels, renamed keys)
is handled once, in the decoder, so the objects you get are the same whatever wrote
the file. `read_hud` reads a live HUD file the same way. A HUD from a 2.3.0 client
records which client wrote it; for an older one, pass `version=` (the stat files the same
client writes say).

From the command line:

```
pyrio decode GAME.json            # box score
pyrio decode GAME.json --events   # and every event
pyrio decode GAME.json --json     # the whole model as JSON
```

## Characters and the game's vocabulary

Every coded value in the game is an enum: `Character`, `Stadium`, `PitchType`,
`AtBatResult`, `Position` and about twenty more, each with the game's own id and label.

```python
from pyrio import Character, CharacterFamily

Character.parse("dry bones gray")       # <Character.DRY_BONES_GY: 48>
Character.parse("koopa r").family        # <CharacterFamily.KOOPA: ...>
bowser = Character.BOWSER.attributes
bowser.slap_hit_power                    # 60
bowser.with_superstar().slap_hit_power   # 100
bowser.captain_star                      # <CaptainStar.KILLER_BALL: ...>
```

`parse` accepts labels, nicknames, spacing and case variations, and suggests the
nearest names when nothing matches.

## Stat lines

`BattingLine` and `PitchingLine` hold the counts, add together with `+` or `sum()`,
and give the derived stats as properties (unrounded; `nan` where the denominator is
zero):

```python
from pyrio import BattingLine, format_batting_line

season = sum((spot.batting for spot in game.home.roster), BattingLine())
season.avg, season.obp, season.slg, season.ops
format_batting_line(game.home.roster[3].batting)   # '3-for-5, HR, 2B, RBI'
```

## Run values

Run expectancy (RE24), linear weights, and wOBA, wRAA and wRC, measured from the
events of any set of games:

```python
from pathlib import Path

import pyrio
from pyrio import AtBatResult, Bases, Character

games = [pyrio.read_game(p) for p in Path("StatFiles").glob("*.json")]

expectancy = pyrio.run_expectancy(games)      # average runs to the end of the half
expectancy[Bases.FIRST, 1]                    # from a runner on first, one out
print(expectancy)                             # the 8-by-3 grid

weights = pyrio.linear_weights(games)         # each result's average run value
weights[AtBatResult.DOUBLE] - weights.out_value

at_bats = [ab for game in games for ab in game.at_bats if ab.batter is Character.BOWSER]
weights.woba(at_bats), weights.wrc(at_bats)   # or pass a BattingLine
```

Only half innings that ran to three outs are measured, and bottom halves where a
walk-off was possible are left out, so truncated innings don't bias the table. wOBA is
unscaled: each walk, hit by pitch or hit is worth its run value above an out, per plate
appearance as Rio's box score counts them (errors count, bunts don't). Filter the
at-bats you pass to split by anything: star swings, a player, walks left out.

## The web API

```python
from pyrio.web import RioClient

with RioClient.from_env() as rio:          # reads PYRIO_API_KEY if set
    games = rio.games(tags=["S13 Superstars Off"], limit_games=50)
    rows = rio.stats(users=["MattGree"], by_character=True)
```

Responses are frozen models that reuse the core enums and stat lines. Errors are
`pyrio.web.APIError` subclasses, which are `pyrio.RioError`s. `AsyncRioClient` has the
same methods for asyncio, and `DiskCache` keeps Rio web's reference data (tags,
communities, users) on disk between runs.

## Simulation and geometry

```python
from pyrio.sim import HitInputs, simulate_contacts, simulate_hit, find_highlights
from pyrio.geometry import wall_at, boundary

contacts = simulate_contacts(game)     # every contact, re-simulated from its RNG
find_highlights(contacts, stadium=game.stadium).deepest_robbery

play = contacts[0].play_out()          # bounces, walls and hazards, to how the play ended
play.outcome, play.trajectory[-1]

wall_at(game.stadium, 0.0).height      # the centre-field wall
```

`pyrio.sim` reproduces the game's contact stage exactly from the three RNG values a
stat file records, flies the ball, and (`play_out`) plays it on against each stadium's
collision mesh and hazards. `pyrio.geometry` holds the stadiums: walls, boundary,
collision triangles, hazards, fielder starting spots and lockouts.

## Synthetic HUD files

```python
from pyrio import Bases, Side, read_game
from pyrio.synthetic import hud_from_game, synthetic_hud

hud = synthetic_hud(innings_selected=3, inning=3, batting_side=Side.AWAY, outs=2,
                    bases={Bases.FIRST: "Toad(R)", Bases.THIRD: "Mario"},
                    lead=0, tag_set_id=74, seed=1)   # tied, corners, 2 out, a ranked mode
hud.errors                     # () when every check passed
hud.plays                      # the game so far, a line per play
print(hud)                     # Top 3 | Player 1 2 - 2 Player 2 | 2 out, ...
hud.write("User/HudFiles")     # hud.json and decoded.hud.json, ready to resume from

game = read_game("stat_file.json")
hud_from_game(game, 20, is_play_over=True)   # the file this game wrote after event 20
```

`pyrio.synthetic` fakes the HUD a Rio 2.3.0 client writes mid-game, for testing the
crash-resume path and tools that read HUDs. It plays a game up to the requested moment,
each plate appearance drawn from what real ones did in the same base-out state, and counts
the box score and stamina the way the game does, so every stat in the file agrees and the
game looks like a real one. The game mode (`tag_set_id`) sets the rules, such as whether a
character may be on the field twice. Each file is checked against the 2.3.0 loader's rules
and `read_hud`. A seed makes the same file again within one pyrio version.
`python -m pyrio.synthetic --help` lists the options.

## Drawing and DataFrames

```python
import pyrio.svg, pyrio.plot, pyrio.pandas

svg = pyrio.svg.spray_chart(game.events, stadium=game.stadium)   # str, no dependencies
ax = pyrio.plot.spray_chart(game.events, stadium=game.stadium)   # matplotlib Axes
events = pyrio.pandas.frame(game.events)   # one row per event, enums as categoricals
```

`frame()` takes any one model type: events, roster spots, games, web responses or
simulated contacts.

## Ratings

```python
from pyrio.ratings import Rating, update, win_probability

after = update(Rating(), [(Rating(1600), 1.0)])   # beat a 1600 player
win_probability(after, Rating(1500))
```

Glicko-2 with Rio web's parameters (tau 0.5, starting RD 300), following Glickman's
paper.

## Examples

[`examples/`](examples) has four runnable scripts: a box score, an SVG spray chart, a
pandas table of batting by character, and a broadcast-style game summary graphic. The
test suite runs each of them.

## Development

```
pip install -e . --group dev
ruff check . && ruff format --check . && pyright && lint-imports && pytest
```

[`CLAUDE.md`](CLAUDE.md) has the layout and conventions, and
[`CHANGELOG.md`](CHANGELOG.md) what changed.
