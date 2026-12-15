# Changelog

All notable changes to pyrio are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and pyrio uses
[semantic versioning](https://semver.org/) from 1.0.0 on.

## [1.2.0] - Unreleased

### Added

- `pyrio.geometry.mesh(stadium)` and `park_sheet(stadium)`: a stadium's collision mesh and
  park sheet as the JSON data pyrio's geometry is built from, for tools that draw or export
  stadiums themselves (RioVisualizer kept its own copies of both). Each call returns a new
  copy, so the caller may change it; a damaged bundled mesh still raises `RuntimeError`.
- `AtBatResult.is_caught`: the batter was out on a caught ball. True for `CAUGHT`,
  `CAUGHT_LINE_DRIVE`, `SACRIFICE_FLY` and `FOUL_CATCH`: the game's `setAtBatResult` gives all
  four only from a caught ball, choosing by where it was caught and whether a runner scored
  after it. `CAUGHT` and `CAUGHT_LINE_DRIVE` also cover an infield fly, on which the batter is
  out even if the ball drops.
- The fielder hitbox on `CharacterAttributes`, from the game's `FielderHitboxConsts` scaled by
  the character's size and raised to the game's minimums, as `setFielderValues` does:
  `catch_radius`, `pickup_radius`, `centred_catch_radius`, `catch_height` and
  `line_drive_catch_height`, beside the existing `dive_range`. `line_drive_catch_height` is how
  high a fast, low ball can be dived for: 2.5 for every character but DK, whose size takes him
  to 2.775. `tools/extract_character_tables.py` writes the new columns.
- Catching, from the game's fielding code (mssb-dtk `fielder.c`), in `pyrio.geometry`:
  - `catches_at(trajectory, frame, character, position)`: every way a human-controlled
    fielder could catch the ball at one frame of its flight (`STANDARD`, `DIVE`, `JUMP`), each
    a `Catch` with the point, the distance from the fielder's starting spot, how far they could
    reach and the `FielderReach`. The fielder is frozen for the position's lockout, then moves
    as `fielder_reach` has them. A standing catch needs the ball below `catch_height` and within
    `running + catch_radius`. A fly ball (apex 5 or higher) is dived for on its last frame in the
    air, a lower one while it's below `line_drive_catch_height`. A jump starts after the
    lockout and reaches its top (2.1, or 3.8 with Super Jump) as the game's jump does.
  - `find_catch(trajectory, character, position)`: the first standing catch, else the first
    dive, else the first jump, or `None`. Every caught ball in the fixture stat files that pyrio
    can simulate is in reach of the fielder who caught it.
  - `bobble_chance(character, kind, ...)`: the game's chance of a bobble (`calculateBobble`),
    by character class and catch kind, higher for a hard hit, doubled for the pitcher on a hard
    hit, and none with Super Catch. `CatchKind` names the kinds of catch.
- Throws: `CharacterAttributes.throw_speed`, a normal throw's speed per frame from
  `throwing_power` (the game's `throwSpeedArray`), and `pyrio.geometry.throw_flight(thrower,
  receiver, start, target)`, a port of the game's throw setup (`initializeThrowAngle_Speed_Length`):
  the speed, with a flicked throw, a chemistry throw and Laser Beam each faster, and the angle
  search for the receiver's glove, with air resistance and gravity, giving a `ThrowFlight` with
  the frames the throw takes. `speed_type` picks the game's softer throws (eased, lobbed,
  tossed) too. Every throw in a sweep of plays traced in the game with Bullpen matched in speed,
  angle and frames; `tests/fixtures/bullpen_throws.json` keeps a sample of them as a test.

### Fixed

- `fielder_reach` gave the fielder one frame too few of running: the game holds a fielder while
  `framesSinceHit < lockoutDuration`, so they take their first step on the lockout frame itself.
  Measured in the game with Bullpen, every fielder's first step came on that frame.
- `FIELDER_LOCKOUT_FRAMES`' note on the computer's fielders: they use the game's second lockout
  row plus 10 to 30 frames by the computer's difficulty, not a random delay.

## [1.1.0] - 2026-12-13

### Added

- **Synthetic HUDs.** `pyrio.synthetic.synthetic_hud()` makes the HUD a Rio 2.3.0
  client writes mid-game, for any moment: inning and batting side, outs, `bases` (which
  bases are occupied, or who is on them), count, the exact score (`away_score` and
  `home_score`) or the home side's lead (`lead`), and with `is_play_over` the file written
  after a play, whose `result` it can choose. It also takes the batter, pitcher, rosters,
  captains, fielding positions, star meters (`away_stars`, `home_stars`), stadium, players
  and ports. Characters and the stadium can be given as enum members or as names their
  `parse()` reads. The game mode (`tag_set_id`) sets the rules: ranked modes put no
  character on the field twice, and modes can ban characters or turn off superstars, star
  skills or star-pitch stamina. `duplicates`, `superstars` and `star_skills` override
  them. Every parameter is keyword-only.

  It plays a game plate appearance by plate appearance up to the moment. Each plate
  appearance is drawn from what real ones did in the same base-out state (33,251 Rio Web
  games from 2.0.0 on), weighted by how the batter and pitcher hit and pitch, with star
  pitches and star hits as often as in real games. The tables also give each team's
  picks, batting order and positions, and how often pitchers are relieved. Games end
  where real ones do, the mercy rule included. The box score follows the game's own
  counting (`stat_tracking.c` in the decomp): sacrifice flies and bunts aren't at-bats;
  a run or a star pitch drains the stamina of the pitcher who threw the pitch, but a run
  is charged to the pitcher who let that runner on; and runs on a caught or forced third
  out don't count. The previous event's contact is a real swing played again with
  `pyrio.sim` for this batter at this stadium, so a home run clears the wall.

  Every file is checked for consistency, against the 2.3.0 loader's rules, and by reading
  it back with `read_hud`. A request the game can't reach raises `ValueError` before
  anything is simulated (a play that would end the game, since the client writes no file
  after it; a lead the mercy rule would have ended; a result the count, outs or bases
  rule out); one real games almost never reach raises `SimulationError`, a `RioError`.
  `SyntheticHUD` is a frozen record holding both files read-only, the errors, the
  play-by-play and the seed, which makes the same HUD again with the same arguments
  within one pyrio version. `str(hud)` is a one-line summary, `snapshot` the file as
  `read_hud` reads it, and `write()` writes `hud.json` and `decoded.hud.json` the way a
  client's `User/HudFiles` holds them. `hud_from_game(game, event_number)` writes the HUD
  at an event of a real game, before or after the play; its `seed` is `None`, and a stat
  file whose teams no client could field raises `StatFileError`.
  `python -m pyrio.synthetic` does all of this from the command line (`--suite` writes
  one HUD per situation the crash-resume path has to restore); it won't replace a HUD
  without `--force`. The simulation draws from its own seeded generator, never the
  global one. Moved from the standalone MSB-simulator (`hud_randomizer.py`), which it
  replaces. `tools/build_synthetic_tables.py` rebuilds the tables from a local copy of
  Rio Web's database.

### Changed

- `read_game` and `read_hud` given a mapping take tuples as well as lists for JSON
  arrays, so they read a `SyntheticHUD`'s files directly.

### Fixed

- `HUDSnapshot.is_game_over` is true when the home side goes ten runs ahead under the
  mercy rule partway through its half inning. The game ends the game there and then
  (`endOfGameCheck` in the decomp's `match_flow.c`); it had waited for the half to end.

## [1.0.1] - 2026-12-06

No code changes.

### Changed

- The repository moved to [ProjectRio/pyrio](https://github.com/ProjectRio/pyrio). The
  package's Repository and Issues links point there, and Issues are open for bug
  reports. The old `matt-gree/pyrio` URLs redirect.
- The package metadata links to this changelog.

### Fixed

- The README's run-values example defines `games` before using it.

## [1.0.0] - 2026-11-26

A rebuild, planned in [`docs/v1.0.0-audit.md`](docs/v1.0.0-audit.md). Nothing from
0.1.0 is kept for compatibility: every module was rewritten or deleted. The table at
the end maps the old names to the new.

### Added

- **Typed game model.** `pyrio.read_game()` reads any stat file from Rio 0.1.7 on,
  encoded or decoded, into frozen dataclasses: `Game`, `Team`, `RosterSpot`, `Event`,
  `GameState`, `Pitch`, `Contact`, `Fielding`, `Runner`, `GameResult`. `read_hud()` reads
  live HUD files into a `HUDSnapshot`. Every per-version rule lives in the decoder: the
  1.9.2 home/away flip (as `Side`, never a team number), the 1.9.2–1.9.4 crossed
  captain flags, hex and decimal game ids, the pre-2.3.0 swapped result labels and
  contact results, bunts logged with no swing before 2.3.0 (read as `SwingType.BUNT`
  when the ball was hit, except from 1.9.2 to 1.9.4, which logged many swings that
  way, so a contact's missing swing stays `SwingType.NONE`), renamed keys and
  comma-grouped numbers. Pre-0.1.9 files read
  too: a bobbling fielder's uninitialised position is `None`, a pitch with no
  recorded swing is `SwingType.NONE`, 0.1.7's raw star-pitch byte is read as a
  flag, and the trailing commas in 0.1.7–0.1.8 crash files are repaired.
- **Enums for every coded value** (`Character`, `Stadium`, `PitchType`, `AtBatResult`,
  `Position` and about twenty more), each with the game's id and label, checked
  against ProjectRio's own tables by a parity test. `Character.parse()`,
  `CharacterFamily.parse()` and `Stadium.parse()` accept what people type and suggest
  near misses. `CharacterFamily` groups colour variants.
- **`BattingLine` and `PitchingLine`**: counts that add with `+` and `sum()`, derived
  stats as properties (`avg`, `obp`, `slg`, `ops`, `era`, `whip`, ...), and
  `format_batting_line` / `format_pitching_line`. On both lines `BB` counts hit by
  pitches too, since in MSSB they're as deliberate as walks.
- **Live HUD files read as the game sees them.** On the file Rio writes when a play
  ends, `HUDSnapshot.play` is that play as a full `Event` (pitch, contact, fielding,
  runners with where they ended, result, RBI and runs), the same `Event` the stat file
  records for it. `Team.score`, the stat lines and the inning runs count that play;
  `state` stays the situation before it. `HUDSnapshot.is_game_over` says when the play
  ended the game (walk-off, a decided last half, the mercy rule), which nothing else
  can, since Rio writes no file after the last play. Also `is_play_over`, the players'
  controller ports (`away_port`, `home_port`, `port(side)`) and `fielder(position)`.
- **`AtBat.star_chance_winner`**: the side that won a star chance, by the game's own rule
  (a strikeout or a ball in play that made an out goes to the fielders), and
  **`RosterSpot.star_swing_cost`** (2 stars for a character who could captain but isn't).
- **Fuller live games.** `LiveGame` adds the runners' roster spots, the batter's hand, the
  batter's and pitcher's lines so far, chemistry links and `batter` / `pitcher`;
  `LiveTeam` adds the captain, superstars, fielding positions (`fielder(position)`) and
  the team logo.
- **`HitOverrides.from_contact(contact)`** pins a recorded contact's angles and power,
  to fly exactly the recorded hit.
- **`Event.scorers`**: who scored on a play, as many runners as the score counted (Rio's
  end bases alone are wrong on a third-out catch). On a walk or hit by pitch the
  decoder moves the batter and the forced runners up a base, which Rio never logs.
- **`Event.is_fielders_choice`**: the batter safe on a play that put another runner out,
  which Rio called an `OUT` before 2.3.0.
- **`Game.inning_runs(side)`**: a line score, `None` for a half never batted.
- **`Team.name`**: the team name the game gives the roster and captain, and on a HUD
  file `logo(side)` and `inning_runs(side)` beside `team(side)` and `port(side)`.
- **The situation after a play**: `Event.outs_after` and `Event.score_after(side)`, and
  `Event.has_sliding_catch` beside `has_wall_jump`.
- **`Contact.horizontal_angle_deg`, `vertical_angle_deg`, `exit_speed` and `distance`**,
  and the simulation's `HitResult` names its flight as `Contact` does (`max_height`,
  `hang_frames`, raw `vertical_angle` with `vertical_angle_deg`).
- **The bases and fielder reach** in `pyrio.geometry`: `BASE_LOCATIONS` (home, first,
  second, third) and `MOUND_LOCATION` from the game's `base_MoundCoordinates`, and
  `fielder_reach(character, position, frames)`, how far a fielder can run and dive
  that many frames after contact, by the game's rules: the lockout, acceleration to
  jogging speed over 15 frames, the sprint (up to 1.4 times jogging speed) and the
  diving catch's window and Sliding Catch bonus. 99.4% of 15,700 recorded fly-ball
  catches fall inside it.
- **Running the bases**: `pyrio.sim.simulate_run(character, initial_base=, result_base=)`
  runs a batter or runner frame by frame from contact, with the batter's delay, a
  runner's lead, acceleration, mashing, stamina, rounding (or stopping on first and
  sliding into the rest) and the overrun past a base, giving the frame they reach each
  base and their path; `batter_location()` places the batter from their box. A port of
  the frontend's running model (Nicholas Lannutti's, from the decomp), matching it
  exactly on 1,056 runs; `tools/check_running_parity.py` re-checks it.
- **`LandingRow.hit_inputs(stadium=...)`** rebuilds a Rio web batted ball for
  `simulate_hit`, and `LandingRow` uses the model's names and shapes (`rng`,
  `velocity`, `location`, `landing_location`, `input_direction`, `hang_frames`).
- **`AtBat`, `Game.at_bats` and `HalfInning.at_bats`**: events grouped by plate
  appearance, every event in exactly one. An at-bat ends on a result, or with none when
  the next event has a new batter or half inning (a third out made on the bases), so
  unfinished at-bats are kept with `is_complete` False. `AtBat` gives the `final`
  event, `result`, `state` at the start, `pitches`, `runs`, `rbi` and
  `is_star_chance` (the game sets it as the at-bat begins and holds it to the end).
- **Event predicates** for searches: `Event.is_star_pitch`, `is_star_swing`,
  `is_moonshot`, `has_bobble` and `has_wall_jump`, each `False` where the event has no
  pitch, contact or fielder.
- **Run values**: `pyrio.run_expectancy(games)` builds the RE24 table
  (`RunExpectancy`), and `pyrio.linear_weights(games)` gives each `AtBatResult`'s
  average run value (`LinearWeights`). `LinearWeights.woba()`, `wraa()` and `wrc()`
  score at-bats or a `BattingLine`. Only half innings that ran to three outs count, and
  bottom halves where a walk-off was possible are left out. wOBA is unscaled, over Rio's
  box-score plate appearances. This replaces the two versions in MSB League Tools, which
  differed from each other and from this. The comparison is in the commit message.
- `GameState.away_stars` / `home_stars` are `None` where a client wrote 255 for the
  whole game (seen 2.0.1–2.1.1, games with no tag set): the count wasn't recorded.
- **`pyrio.team_name(roster, captain)`** and the `CAPTAIN_TEAMS` table.
- **`pyrio decode FILE`** (also `python -m pyrio`), printing a box score, the events
  (`--events`) or the whole model as JSON (`--json`); `pyrio.to_jsonable()` underneath.
- **`pyrio.web`**: `RioClient` and `AsyncRioClient` on httpx, with retries, an opt-in
  `DiskCache`, frozen response models that reuse the core enums and stat lines, and
  `APIError` subclasses (`AuthenticationError`, `NotFoundError`, `APIResponseError`,
  `APIConnectionError`, `APITimeoutError`). Marked provisional until Rio web 2.0's API
  settles.
- **`pyrio.sim`**: `simulate_hit`, `simulate_trajectory` and `simulate_all_zones`,
  typed with the enums; a `HitResult` keeps the `inputs` that made it. `play_out(hit)`
  carries a hit on against its stadium's collision mesh and hazards until the play
  settles (`play_out_flight` for any other flight), ending at a fielder (`stop_at`) or
  in a glove (`caught_at`). `HitInputs.from_event()` rebuilds a recorded contact;
  `simulate_contacts(game)` does a whole game, as `ContactRecord`s holding the event
  and the hit, and `ContactRecord.play_out()` replays one to how the stat file says it
  ended, picking hazard dice that agree with the record. Gecko codes a game was played
  with are `Mod`s, built from its Rio web tags with `TAG_TO_MOD` and passed as
  `simulate_contacts(game, mods=...)`: `REMOVE_SLICE` and `FIX_NON_RED_TOAD_REACH`
  change the hit, and `HAZARDS_OFF` plays the bare park (a stat file can't say a game
  had no hazards; `play_out(hazards=...)` still decides outright). Star swings resolve from
  `stars` and `is_captain`, as in the game. Bunts are simulated too, with the game's bunt
  contact size (a superstar's isn't capped at 100) and its own angle and power tables,
  and reproduce 749 of 752 recorded bunts exactly. `find_highlights` for game
  summaries.
- **Per-character batting-box and fielding data** on `CharacterAttributes`, read from
  the game through the decomp by `tools/extract_character_tables.py`: the box ranges,
  bat offset and move speed, the hit-by-pitch box, dive range, `bat_reach` and
  `jogging_speed`.
- **`pyrio.geometry`**: walls, the field boundary, collision triangles, hazards and
  physics per stadium, fielder starting spots and lockout frames.
- **`pyrio.ratings`**: Glicko-2 as a frozen `Rating`, a pure `update()` and
  `win_probability()`, with Rio web's parameters (tau 0.5, starting RD 300).
- **`pyrio.svg`**: stadium drawings and spray charts as SVG strings, with no
  dependencies.
- **`pyrio.plot`**: the same drawings on matplotlib axes (`plot` extra).
- **`pyrio.pandas.frame()`**: a DataFrame from any one model type (`pandas` extra).
- `examples/`: a box score, an SVG spray chart, batting by character with pandas, and a
  game summary graphic, all run by the tests.
- `py.typed`, and type hints on the whole public API.

### Changed

- **The package is `projectrio` on PyPI and `pyrio` on import**, built with hatchling
  from a `src/` layout. Python 3.11 or later.
- **`import pyrio` needs only the standard library.** pandas, numpy, scipy, matplotlib
  and requests were all required; now httpx, pandas and matplotlib are the `web`,
  `pandas` and `plot` extras, and numpy and scipy aren't used.
- **Ratings match the official ladder.** pyrio's Glicko-2 used tau 1.2 and RD 350;
  it now uses Rio web's tau 0.5 and RD 300. pyrio follows Glickman's paper where Rio
  web's volatility step has a slip (`mu**2` for `phi**2`), and keeps a bisection step
  that always converges.
- **Derived stats are unrounded floats, `nan` for a zero denominator.** Rounding is for
  the formatters. `batting_avg(hit=3, at_bats=10)` used to return 0.0 by swallowing the
  misspelt keyword.
- **Errors**: bad data raises a `pyrio.RioError` subclass (`UnknownCodeError`,
  `UnknownNameError`, `StatFileError`, the web `APIError`s); a bad argument raises a
  plain `ValueError` or `TypeError`.

### Fixed

- Event numbers wrap past 255 in every client version (Rio writes a byte), so long
  games repeated them; `Event.number` is now unwrapped and unique within a game.
- Game ids from Rio 0.1.9 to 2.2.0 were parsed as hex, so every one was wrong.
- Files from before 1.9.2 reported the wrong team for 0.1.7 and 0.1.7.a, which fell
  through both hard-coded version lists.
- `wasQuit()` was true for every game.
- `pitchesPerPosition()` raised on every file since 1.9.2.
- 1.9.2–1.9.4 files gave each team the other team's captain, and so the wrong team
  name.
- `examples/game_summary.py` silently skipped the stadium outline.
- Building an `EventSearch` from an encoded file raised `KeyError: 2`.
- The hit simulation gave a superstar batter superstar power but not superstar contact
  size (a bug carried over from RioVisualizer's calculator), so it missed the contact
  quality, power and launch of nearly every superstar contact in Superstars-On games.
- The hit simulation always used the pitcher's own cursed ball. As in the game, a tired
  pitcher (stamina below 4) has none unless they threw a non-captain star pitch, and a
  captain star pitch is fully cursed. `HitInputs` gains `pitcher_stamina` and
  `is_star_pitch`, which `HitInputs.from_event` fills from the stat file.
- `HitInputs.from_event` passed on the full charge a stat file records for a pop fly or
  grounder star swing, which the game sets itself, so with five stars it replayed the
  swing as a moonshot attempt. A star swing that isn't a moonshot now held no charge.
- Bowser Castle's Thwomps (carried over from RioVisualizer's physics) slammed on any
  ball that came near and only once a play. As in the game, a Thwomp is now disarmed
  for the play the first frame the ball heads back toward home or aims more than 25
  units wide of it, slams again once back on its perch, and holds still a frame at the
  top of its rise.

### Removed

Everything from 0.1.0. Where it went:

| 0.1.0 | 1.0.0 |
|---|---|
| `StatObj`, `EventObj`, `HudObj`, `RunnerObj`, `load_stat_file`, `iter_stat_files` | `pyrio.read_game`, `pyrio.read_hud`, and the model's fields |
| `EventSearch` | a comprehension over `game.events` |
| `rio_value` (`Tables`, `RioValue`, `lookup`, `create_translated_columns`), `CharNames.csv` | the enums, `Character.parse`, `pyrio.pandas.frame` |
| `constants.character_data` (`AttributeSpec`, `character_attributes`) | `Character.attributes`, `CharacterAttributes` |
| `RioWeb`, `api` (`ParameterList`s, `Endpoint`), `web_caching` | `pyrio.web.RioClient`, `DiskCache` |
| `RioAPIError`, `RioAuthError`, `RioNotFoundError`, `UnknownRioValueError` | `pyrio.web.APIError` and subclasses, `pyrio.UnknownCodeError` |
| `stat_formatters` (`batting_avg`, `era`, `derive_batting`, ...) | `BattingLine` / `PitchingLine` properties, `format_*` |
| `glicko2.Player`, `glicko2_win_probability` | `pyrio.ratings` |
| `team_name_algo` | `pyrio.team_name` |
| `hit_simulation`, `hit_analysis` | `pyrio.sim` |
| `live_ball`, `stadiums`, `helpers` | `pyrio.sim.play_out`, `pyrio.geometry` |
| `draw.draw_stadium` | `pyrio.svg`, `pyrio.plot` |

## [0.1.0]

The first packaged release: stat-file parsing, the web client and the domain helpers
in a flat layout.

[1.2.0]: https://github.com/ProjectRio/pyrio/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/ProjectRio/pyrio/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/ProjectRio/pyrio/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/ProjectRio/pyrio/releases/tag/v1.0.0
