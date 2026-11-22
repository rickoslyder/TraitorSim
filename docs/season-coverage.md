# Season coverage

Summary: which real seasons ship as profiles, whether the engine can run them,
how faithful they are, and the exact engine mechanics each one still needs.
The "mechanics needed" lists are the spec for the next engine packet.

Sources: `traitorsim-research/season-rules-2026-11/<season>.yaml` (claim by
claim) and, for UK S4, the broadcast check in
`evidence/traitorsim/uk-s04-finale/README.md`. Format and rules:
`docs/rulesets.md`. Tests: `tests/test_ruleset_seasons_p3a.py`.

How to read this:

- Runnable: `resolve_ruleset(id)` loads it. An unrunnable profile is
  well-formed and fully sourced, but uses registered `unsupported` values for
  a mechanic that is core to the season. It fails closed at every load entry
  point (`UnrunnableRulesetError`, before any provider starts) and appears in
  `list_rulesets()` with `status: unrunnable` and its `reasons`.
- Parameters the YAML does not cover keep the engine default and show as
  `unsourced` gaps. YAML `unknown` claims keep the engine default and show as
  `confidence unknown` gaps. No value is copied from another season.
- Mechanics that are real but not core are recorded in `omitted` (gap
  `season mechanic not modelled`); the profile does not execute them.
- Finale default for all four target seasons (UK S4 E12, broadcast-verified):
  unanimous End vote or two players left ends the game; any surviving Traitors
  take the pot and split it equally; all-Faithful split equally. No
  share/steal.

## Status

| Profile | Runnable | Fidelity | Refusal reasons (unsupported values) |
| --- | --- | --- | --- |
| `uk_s3` | yes | approximate | - |
| `uk_s4` | no | approximate | `murder.mode=shortlist`, `murder.pool=shortlist_only`, `twists.enabled=[secret_traitor]` |
| `uk_celebrity_s2` | no | approximate | `prize.beneficiary=charity`, `recruitment.modes` contains `duel`, `finale.entry_count=5` |
| `ie_s2` | not yet shipped (packet P3b) | - | - |
| `us_s5_new_blood` | not yet shipped (packet P3b) | - | - |

Even after the refusal reasons are fixed, neither season will be `faithful`:
both have `unknown` and `inferred` parameters and omitted mechanics. Fixing the
refusals makes them runnable and `approximate`.

## uk_s4: The Traitors UK Series 4

Roster 22 with 4 Traitors (Hugo, Rachel, Stephen, plus Fiona Hughes as Secret
Traitor). GBP, ceiling 120000 (fan-wiki; £95,750 won). Fan-wiki claims accepted.

Why unrunnable: the Secret Traitor is the season's defining twist. She is one
of the four starting Traitors, and while her power lasted every murder was a
three-name shortlist she wrote, from which the regular Traitors picked. Running
the season without it would be a different game, so the profile keeps
`murder.mode=shortlist`, `murder.pool=shortlist_only` and
`twists.enabled=[secret_traitor]` and is refused.

Broadcast-verified (official, BBC One S4E12 via iPlayer, with timestamps in
each claim note): fire entry at 4, vote-to-end, unanimous End, any Banish
Again continues, game ends at 2, no role reveal from the final Round Table
onward, Traitors take and split equally else Faithfuls split equally, no
dilemma, GBP, personal prize.

Fidelity gaps:

- unsupported by engine: `murder.mode`, `murder.pool`, `twists.enabled`.
- confidence unknown: `shield.failed_murder` (BBC page does not say),
  `seer.enabled` (Seer not in the series 4 twist list; S3 Seer not assumed),
  `recruitment.enabled` (YAML says only that the series table shows no
  recruit).
- confidence inferred: `shield.duration`,
  `early_traitor_depletion.all_traitors_gone`, `finale.terminal_policy_pack`
  (the S3 pack stands in for the S4 fire), `lifecycle.phase_graph_policy`.
- unsourced (engine default kept): `roster.traitor_count_disclosed`,
  `prize.minimum`, `prize.adjustments`, `shield.source`, `shield.transferable`,
  `shield.max_holders`, `shield.special`, `dagger.enabled`, the recruitment
  details, `murder.variants`, `murder.reveal_delay`,
  `murder.traitors_know_teammates`, `banishment.override`,
  `early_traitor_depletion.sole_traitor`, `finale.entry_murder`,
  `finale.banish_vote`, `lifecycle.day_1_round_table`, the two `missions`
  parameters.
- omitted (not modelled): Traitors' gift dagger (James Baker, episode 10),
  Traitor questioning in lieu of a murder, family-tree cage trial,
  Fyrish Monument blocked murder, secret relationships.

Mechanics needed to make it runnable:

1. Secret Traitor role (`twists.enabled: secret_traitor`): a fourth starting
   Traitor with a red cloak, who knows the regular Traitors while they do not
   know her and the audience view is blind. Her power ends when the regulars
   complete a secret mission, after which she joins the conclave.
2. Shortlist murder (`murder.mode: shortlist`, `murder.pool: shortlist_only`):
   while the Secret Traitor is active she writes three names and the regular
   Traitors murder one of them. Afterwards murder reverts to `conclave`. This
   needs a per-phase murder mode, not one fixed season value.

Mechanics needed to make it faithful (after runnable):

3. Traitors' gift dagger: `dagger.enabled=true`, `source=traitors_gift`,
   `window=next_banishment`, `vote_multiplier=2`.
4. Traitor questioning (`twists.enabled: questioning`): three players each ask
   two written questions, Traitors may lie, replaces that night's murder.
5. `murder.variants: family_tree_cage` (nine marked, mission saves five, the
   rest caged, caged Traitors miss the conclave, face-to-face murder) and
   `blocked_by_mission`.
6. A UK S4 terminal policy pack (or a shared UK pack) so the finale no longer
   borrows `uk_s3_vote_or_end`.
7. Sources for the unknown and unsourced parameters above.

## uk_celebrity_s2: The Celebrity Traitors UK Series 2

Roster 21 with 2 starting Traitors (Maya Jama, Richard E. Grant); three more
were recruited. GBP, ceiling 100000 for charity (BBC Media Centre, official;
£83,000 won). Fan-wiki claims accepted.

Why unrunnable, three core mechanics:

- Charity prize (`prize.beneficiary=charity`, official): this is what makes
  it the Celebrity edition. Paying out a personal prize would misstate the
  season.
- Night-one recruitment duel (`recruitment.modes` contains `duel`, fan-wiki):
  two Faithfuls plead, one is recruited (James Acaster), the other is
  murdered (Amol). It produced one of the season's Traitors.
- Fire entry at five (`finale.entry_count=5`, fan-wiki): the endgame started
  with five, against a format design of four. The only admitted terminal pack
  is a four-player layout.

Fidelity gaps:

- unsupported by engine: `prize.beneficiary`, `recruitment.modes`,
  `finale.entry_count`.
- confidence unknown: `shield.failed_murder`, `seer.enabled`,
  `recruitment.standard_refusal` (no refusal happened),
  `early_traitor_depletion.sole_traitor` (no ultimatum documented; the
  `recruitment.modes` claim is `unknown` for the same reason),
  `early_traitor_depletion.all_traitors_gone`,
  `banishment.role_reveal_stops_at` and `finale.role_reveal` (finale reveal
  policy not verified; series 1 not copied), `finale.dilemma`.
- confidence inferred: `shield.duration`, `recruitment.trigger`,
  `finale.terminal_policy_pack`, `lifecycle.phase_graph_policy`.
- unsourced (engine default kept): `roster.traitor_count_disclosed`,
  `prize.minimum`, `prize.adjustments`, `shield.transferable`,
  `shield.max_holders`, `shield.special`, `dagger.enabled`, the remaining
  recruitment details, `murder.variants`, `murder.traitors_know_teammates`,
  `banishment.override`, `finale.entry_murder`, `finale.banish_vote`,
  `lifecycle.day_1_round_table`, `missions.role_conditioned_sabotage`,
  `twists.enabled`.
- omitted (not modelled): Traitors' gift dagger (Kenny, episode 8), Traitors'
  gift shield extending to a teammate, most-trustworthy player assigns two
  shields, shield sacrifice banks money, perfume-yawn plain-sight murder,
  crypt face-to-face murder, Death Parade imprisonment.

Mechanics needed to make it runnable:

1. Charity beneficiary (`prize.beneficiary: charity`): the pot goes to the
   winners' chosen charities. Same split rules; projection and narration must
   say "for charity", and no personal payout is recorded.
2. Recruitment duel (`recruitment.modes: duel`): on night one the Traitors
   pick two Faithfuls to plead, recruit one, and murder the other. This is
   recruit plus murder in one night, so it also needs per-mode murder
   replacement (the current engine assumes recruitment replaces the murder).
3. Five-player fire (`finale.entry_count: 5`): a terminal policy pack and fire
   layout for five finalists that keeps the vote-or-end loop down to two.

Mechanics needed to make it faithful (after runnable):

4. Traitors' gift dagger with a player-narrowed eligible list
   (`dagger.source=traitors_gift`, `visibility=traitors_chose_holder`).
5. Shield variants: `shield.source=traitors_gift` with teammate extension,
   trustworthy-nominee assigns shields, `shield.special=sacrifice_banks_money`.
6. Murder skins: `murder.mode=plain_sight` (perfume yawn), `face_to_face`
   (crypt with one lockable crypt), `murder.variants=death_parade`
   (imprisoned players cannot defend themselves at the round table).
7. Sources for the unknown parameters, especially finale role reveal and the
   second-tie draw method.
