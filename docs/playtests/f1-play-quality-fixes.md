# Play-quality fixes from the seven-game review (F1)

Source: [2026-11-haiku55-review.md](2026-11-haiku55-review.md). Tests:
`tests/test_f1_play_quality.py`.

The goal is a fair contest. Nothing here sets an acceptance rate, a vote or a
winner. The changes alter what players are told and how the engine structures
play.

## Recruitment and pardon framing

- `world/decision_briefs.py` builds plain-language briefs from the ruleset's
  mechanics prose (`world/mechanics_prose.param_texts`,
  `recruitment_mode_text`). It adds only engine resolution facts the profile
  has no sentence for, such as "nobody is murdered tonight" on a standard
  night.
- System prompt (`PlayerAgentSDK._get_system_prompt`): every role plays to win
  the prize money, using the profile's `finale.prize_split` and
  `prize.beneficiary` sentences. Faithful currently win by banishing every
  Traitor. Where recruitment is enabled, the prompt says roles can change and
  that a recruit plays for the Traitor win. Secrecy rule: never state or hint
  at your role in public.
- `decide_recruitment_async` explains the mode (standard, ultimatum, early
  recruit, duel, accomplice trial), what accepting and refusing each do, and
  that a recruit plays for the Traitor win and the fund. Both answers are
  presented as legitimate. The brief goes only to the offer target and names
  no other player's role. The engine fallback paths are unchanged.
- `decide_pardon_async` explains what using the pardon does and what not
  using it costs. The holder's reasoning is stored in
  `pardon_record.holder_reasoning` (host-only). The brief never says whether
  this banishment would reveal a role, because a reveal stop can be host-only.

## Deliberation structure

`core/deliberation.py` holds the engine-owned, role-free helpers.

- Speaking order: `speaking_order(ids, seed, day)` is a seeded shuffle per day.
  The seed is `GameConfig.game_seed`. If that is unset, one is drawn at
  `_initialize_players` from `SystemRandom`, so the global RNG stream is
  untouched. The seed is kept on `GameState.game_seed` and exported. Engines
  built without `_initialize_players` derive a seed from the roster. Defences
  follow the same order.
- Public record: `GameState.public_day_record` holds one entry per breakfast
  murder reveal, "no murder" morning, Round Table banishment and pardon.
  `revealed_role` is set only when the engine publicly revealed the role.
  `public_record_summary` renders that record plus earlier days' published
  ordinary and runoff ballots (who voted for whom; the last four days of
  votes). Every speaker and voter gets it, and it is cleared with the other
  Round Table context. It never reads roles, murder decisions, recruitment,
  Seer or pardon reasoning.
- Tool internals: statement and vote prompts forbid suspicion scores and
  statement IDs. `make_public_roundtable_statement` and `cast_vote` reject the
  first submission that quotes them (`find_tool_internals`) and say why, so
  the model gets one retry. A second submission is accepted, and the engine
  strips what remains (`sanitise_public_text`) before it is published. The
  validator flags only tool internals. What a player says about their own
  motives is play and is left alone.

## Traitor guidance and variety

- `TRAITOR_PRIVATE_GUIDANCE` (Traitor system prompt only) warns against:
  - identical bloc votes with teammates every day;
  - going down defending a doomed teammate;
  - opening accusations on pure vibes;
  - explaining a vote as avoiding suspicion.
- Casting: no repeated first names or surname parts in one game (see
  docs/world-bible.md, "Staging, casting and brand-leak validation").
- Anti-repetition: each speaker gets `phrases_to_avoid`. This is the day's
  repeated openers and 4-grams (`overused_phrases`) plus the three house tics
  found in every reviewed game ("Fair challenge", "I'll own it", "and you
  still haven't").

## Not changed

- The Concordia backend does not consume the new prompt context. It submits
  fixed reasoning strings and has no public statement path.
- The containerized engine is disabled legacy code and was not touched.
