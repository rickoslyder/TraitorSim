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

## Not in this packet (P2b)

These are left for P2b: season-appropriate casting, `world_flavor` brand-leak
validation in the narrative and persona pipeline, and moving spatial canon
into the overlays and the world projection.
