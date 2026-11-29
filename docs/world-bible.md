# World Bible: layers, composition and the player brief

Summary: the World Bible is composed per game from three layers for the
selected ruleset. The Game Master gets the full host view. Player agents get a
role-safe brief: public rules, the world and the season presentation, plus their
own persona. Mechanics prose is generated from the active ruleset profile and is
never hand-maintained.

Code: `src/traitorsim/world/` (`bible.py`, `mechanics_prose.py`, `lore/`,
`overlays/`). Tests: `tests/test_world_bible_layers_p2a.py`.

## Layer map

| Layer | Source | Content | GM | Players |
|-------|--------|---------|----|---------|
| (a) universal world | `lore/universal.md` | the game world, room functions (Round Table, Turret, breakfast, grounds, quarters, mission zones) | yes | yes |
| (a) universal production | `lore/production.md` | casting archetypes, persona/backstory guidance, Director rules, production tendencies | yes | no |
| (b) season overlay | `overlays/<ruleset_id>.json` | show title, territory, broadcaster, host and host style, location, cast edition, cultural tone, persona origin, GM brand examples, sources | yes | yes |
| (b) setting lore | `lore/settings/<setting_lore>.md` (`ardross`, `slane`) | castle, atmosphere, history, in-universe brands, simulated-season lore | yes | yes |
| (c) mechanics, public | `mechanics_prose.py` from `ActiveRuleset.mechanics` | rules a contestant is told | yes | yes |
| (c) mechanics, host | same | hidden twists and details: Traitor count, Secret Traitor, shortlist, night-one recruit, duel, Accomplice trial, pardon, Seer, reveal stop point, tie draw, finale entry count, engine ids, the raw parameter list | yes, marked "(host only)" | no |

Overlays ship for every runnable profile: `uk_s3`, `uk_s4`, `uk_celebrity_s2`,
`ie_s2`, `us_s5_new_blood`. A profile with no overlay (for example a test fixture)
gets a neutral overlay built from its identity. Overlay facts (host, location,
broadcaster) come from the season YAMLs in
`traitorsim-research/season-rules-2026-11/` and the July 2026 production
evidence pack.

## Generated mechanics

`generate_mechanics_facts(mechanics)` walks `executed_parameters` in registry
order. Each `primitive.param` value maps to one template sentence, or to none
when there is nothing worth saying (for example `shield.special: none`), and
each template is tagged `public` or `host`. A value with no template still
renders, as a host-only `path: value` line, and is reported in `untemplated`.
A test requires `untemplated == []` for every shipped runnable profile, so a new
primitive value has to come with a template. The GM bible also ends its
mechanics section with the full `Executable parameters` list, and a test checks
each executed parameter's value against the profile.

The hand-written "Game Mechanics and Rulebook" prose (format invariants, the
`uk_s3` annex, regional deltas) has been removed. The ruleset profile and its
provenance are now the only mechanics source. The one non-mechanical part of
the old section, the unverified production tendencies, moved to
`lore/production.md` as Director guidance.

## Composition and hand-off

- GM: `GameEngineAsync` and `GameEngineContainerized` pass
  `gm_world_kwargs(config, ruleset)` to `GameMasterInteractions`. When
  `GameConfig.world_bible_path` is `None` (the new default),
  `compose_gm_bible(active).text` is written to a temp file and uploaded through
  the existing bounded-retry upload path. Setting a path still uploads that
  static file. In both cases the season overlay feeds the system instruction
  (location, brand examples).
- Claude SDK players: `PlayerAgentSDK._get_system_prompt` names the season's
  show and location and embeds `player_world_brief_for_config(config)` as
  "Season Briefing".
- Concordia players: `ConcordiaPlayerBackend.__init__` sends one
  `player_brief_for(config, player)` observation (the brief plus the player's
  own persona).
- `WORLD_BIBLE.md` at the repo root is the generated `uk_s3` bible, kept for
  people to read and for deployments that pin `world_bible_path`. Regenerate it
  with `python scripts/generate_world_bible.py`; `--check` reports whether it
  is stale. A test fails if the file and the composer disagree.

## Concealment

The player brief is a pure function of the ruleset, the shipped lore and
optionally `persona_of(player)`. `persona_of` covers name, archetype,
demographics, backstory and strategic profile, and never role, alive state,
powers or team. The brief never reads `GameState`. As a result, it cannot carry:

- the active Secret Traitor (`uk_s4`) or the shortlist mechanics;
- an unmet night-one recruit or her shortlist (`ie_s2`);
- Accomplice candidates, the cloaked recruit, or a pardon grant or offer
  (`us_s5_new_blood`);
- the role of a silenced banishment, or the reveal stop point that makes it
  silent;
- the number of Traitors.

Role and teammate knowledge still reach players only through the existing
`GameState.private_knowledge_for`, which is unchanged. A test exists for each
item above, plus one checking that a player's brief stays the same when their
role changes.

## Staging, casting and brand-leak validation (P2b)

Code: `world/staging.py`, `world/casting.py`, `world/brand_leaks.py`. Tests:
`tests/test_world_staging_casting_p2b.py`.

| Layer | Source | Content | GM | Players | Projection |
|-------|--------|---------|----|---------|------------|
| (b) staging | `overlays/<id>.json` `staging` | rooms (`location_id`, label, layout, note) for breakfast, grounds, social rooms, Round Table, Turret and fire site; fire layout, participant mode, site, host position; sources | "Season Staging (spatial canon)" section | no | `world` block |
| (b) casting | `overlays/<id>.json` `casting` | cast edition (must equal the ruleset identity's), origin terms, public-figure occupations for celebrity editions | no | no | no |

Staging comes from show-canon-v2 (`traitors-show-spatial-canon-v2.md`,
`visual-evidence-findings-v2.md`) and the July 2026 production evidence pack:
radial Round Table with a protected host axis and exit, compact Turret cluster
with no empty Faithful chairs, multi-cluster social rooms, and per-territory
fire layouts (`seated_fire_circle` UK, observed UK S2E12;
`standing_platform_arc` US, observed US S2E11; `manor_brazier_arc` Ireland,
observed Ireland S1E12). Each is marked as assumed for the modelled series.

Fire stations: `fire_stations(layout, n)` generates exactly `n` stations (unit
circle, fire at the origin, host toward (0, -1)), so 3-finalist (`ie_s2`) and
5-finalist (`uk_celebrity_s2`, `us_s5_new_blood`) fires get their own layouts.
The finale entry count is host-only, so the projection publishes
`world.fire.stations` and each player's `fire_station_index` only after the
finale has started, sized from the public `finale.initial_roster_ids`. Before
that both are null. The `world` block reads only the overlay and that public
roster; it never reads roles, teams or twist state. Both engines pass the
overlay into the v1 snapshot; sources without it keep `world: null`.

Casting: `cast_for_game` (used by `GameEngineAsync` and
`GameEngineContainerized`) ranks the persona library by edition fit, then
origin fit, keeps the two-per-archetype cap, never casts two contestants who
share a first name or any surname part (titles and quoted nicknames ignored;
"Ashworth-Clarke" clashes with "Ashworth"), and returns exactly the roster
size. Unique names outrank the archetype cap; both relax only when the library
cannot otherwise fill the roster, with a logged warning. The shipped library is UK civilian-heavy, so Irish, American and
celebrity casts are filled from the wider library with a logged shortfall.
That is a content gap, not a failure.

Brand leaks: `brand_leaks.check_text` / `check_personas` wrap
`utils.world_flavor.detect_forbidden_brands`. They log a warning on
`traitorsim.world.brand_leaks` and never raise or alter text. They run on every
cast persona at engine start and on every GM narration response. The shipped
library currently has 7 personas with findings (for example WhatsApp and Costa).
