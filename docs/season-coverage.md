# Season coverage

Summary: which real seasons ship as profiles, whether the engine can run them,
how faithful they are, and the exact engine mechanics each one still needs.
The "mechanics needed" lists are the spec for the next engine packet.

Sources: `traitorsim-research/season-rules-2026-11/<season>.yaml` (claim by
claim) and, for UK S4, the broadcast check in
`evidence/traitorsim/uk-s04-finale/README.md`. Format and rules:
`docs/rulesets.md`. Tests: `tests/test_ruleset_seasons_p3a.py` (UK S4, UK
Celebrity S2) and `tests/test_ruleset_seasons_p3b.py` (IE S2, US New Blood).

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
| `ie_s2` | no | approximate | `recruitment.modes` contains `early_recruit_chooses_murder`, `banishment.tie_second=dagger_chest`, `finale.entry_count=3` |
| `us_s5_new_blood` | no | approximate | `prize.adjustments=[traitor_banish_bonus]`, `recruitment.modes` contains `accomplice_trial`, `banishment.role_reveal_stops_at=last_banishment_before_endgame`, `banishment.override=pardon`, `finale.entry_count=5` |

Even after the refusal reasons are fixed, none of these seasons will be
`faithful`: all have `unknown` and `inferred` parameters and omitted
mechanics. Fixing the refusals makes them runnable and `approximate`.

P3b added one vocabulary value, `recruitment.modes: early_recruit_chooses_murder`
(unsupported), for IE S2's night-one recruit. Everything else IE S2 and New
Blood need was already registered.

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

## ie_s2: The Traitors Ireland Series 2

Roster 23 with 3 starting Traitors (Carla, Fionula, Páraic); Edelle, Aoife and
Pauric were recruited. EUR, ceiling 50000 (Wikipedia; €45,850 won by two
Faithfuls). Every claim is Wikipedia (fan-wiki) or weaker. Fan-wiki is
accepted.

Why unrunnable, three core mechanics:

- Night-one recruit who picks the murder (`recruitment.modes` contains
  `early_recruit_chooses_murder`, fan-wiki): the Traitors recruited Edelle on
  night one, she did not meet them at the first conclave, and she alone chose
  the murder (Emma) from their shortlist. The murder still happened, so this
  is recruit plus murder, not recruit instead of murder. It produced one of
  the season's Traitors.
- Dagger second tie (`banishment.tie_second=dagger_chest`, fan-wiki): the IE
  format resolves a second tie with a dagger held by a random player outside
  the tie. In episode 12 it decided Carla's banishment, so it determined who
  reached the fire. The UK random draw would be a different rule.
- Fire entry at three (`finale.entry_count=3`, fan-wiki): the endgame was Anna,
  Diego and Pauric. The format says "typically three or four". The only
  admitted terminal pack is a four-player layout.

Fidelity gaps:

- unsupported by engine: `recruitment.modes`, `banishment.tie_second`,
  `finale.entry_count`.
- confidence unknown: `shield.failed_murder`, `seer.enabled` (no Seer on the
  format page), `recruitment.standard_refusal` (two-Traitor seduce decline not
  tested), `banishment.role_reveal_stops_at` and `finale.role_reveal` (Ireland
  pages do not say; UK S3+ silence not imported), `finale.dilemma`.
- confidence inferred: `prize.beneficiary` (no charity rule stated),
  `shield.duration`, `recruitment.trigger`,
  `early_traitor_depletion.all_traitors_gone`,
  `early_traitor_depletion.majority_autowin`, `finale.terminal_policy_pack`,
  `lifecycle.phase_graph_policy`.
- unsourced (engine default kept): `roster.traitor_count_disclosed`,
  `prize.minimum`, `prize.adjustments`, `shield.transferable`,
  `shield.max_holders`, `shield.special`, `dagger.enabled`,
  `recruitment.role_transition`, `recruitment.recruit_meets_traitors`,
  `murder.variants`, `murder.traitors_know_teammates`, `banishment.override`,
  `finale.entry_murder`, `finale.banish_vote`, `lifecycle.day_1_round_table`,
  `missions.role_conditioned_sabotage`, `twists.enabled`.
- omitted (not modelled): Traitors' gift dagger (Anna, episodes 9-10), €200
  shield purchase from the pot (episode 7), death row of six with an
  Irish-language quiz save, delayed-curse plain-sight murder (Janet), well
  mission blocks the murder (episode 11), secret married couple.

Not modelled and not a gap: Anna's €2,000 side prize (YAML: inclusion in the
pot unknown) and Gráinne's withdrawal.

Mechanics needed to make it runnable:

1. Night-one recruit plus murder (`recruitment.modes:
   early_recruit_chooses_murder`): on night one the Traitors recruit a Faithful
   and give them a shortlist. The recruit alone picks that night's murder and
   joins the conclave only from the next night. Needs recruitment that does not
   replace the murder, plus `recruit_meets_traitors: after_first_night`.
2. Dagger second tie (`banishment.tie_second: dagger_chest`): after a tied
   run-off, a random player outside the tie (the S2 skin: non-tied players draw
   chests, one has the dagger) casts a double vote that decides. The terminal
   pack tie policy must agree with it, including at the last round table
   before the fire.
3. Three-player fire (`finale.entry_count: 3`): a terminal policy pack and
   fire layout for three finalists, with the vote-or-end loop down to two.

Mechanics needed to make it faithful (after runnable):

4. Traitors' gift dagger: `dagger.enabled=true`, `source=traitors_gift`,
   `window=next_banishment`, `vote_multiplier=2`, replacing that night's
   murder.
5. `prize.adjustments: shield_purchase` (€200 from the pot buys a shield).
6. Murder skins: `murder.variants=death_row` (six on the row, a mission saves
   a pair, only the row can be murdered next), `murder.mode=plain_sight` with
   `murder.reveal_delay=end_of_mission` (delayed curse), and
   `murder.variants=blocked_by_mission`.
7. Sources for the unknowns, above all whether fire banishments reveal roles,
   and an IE terminal pack that replaces the borrowed `uk_s3_vote_or_end`.

## us_s5_new_blood: The Traitors: New Blood

The NBC civilian cycle that ended on 19 November 2026. Wikipedia's US overview
calls it season 5; Fandom calls it New Blood Season 1. It is not the unaired
Peacock celebrity cycle. Roster 22 with 2 starting Traitors (Joe, Tomica);
Katie joined via the Accomplice trial and Shane by ultimatum. USD, ceiling
250000 (Wikipedia; $246,300 won by Shane as the sole Traitor). Every claim is
Wikipedia (fan-wiki) or weaker. Fan-wiki is accepted.

Why unrunnable, five core mechanics:

- Traitor banishment bonus (`prize.adjustments=[traitor_banish_bonus]`):
  +$15,000 per Traitor banished before the finale (Tomica, Joe). It is part of
  how the $246,300 pot was built.
- Accomplice trial (`recruitment.modes` contains `accomplice_trial`): two
  contestants do tests, the Traitors cloak one (Katie) and murder the other
  (Xavier). It produced the Traitor who later recruited the winner.
- Pardon (`banishment.override=pardon`): a mission winner (Shane) may undo one
  banishment. He pardoned Victor, who then reached the fire.
- Reveal cut-off (`banishment.role_reveal_stops_at=last_banishment_before_endgame`):
  the New Blood page states its own cut-off. The engine only runs the UK
  "final round table and fire" stop.
- Fire entry at five (`finale.entry_count=5`): the endgame opened with Shane,
  Abbey, Wyatt, Victor and Katie, against a US design of four.

Fidelity gaps:

- unsupported by engine: `prize.adjustments`, `recruitment.modes`,
  `banishment.role_reveal_stops_at`, `banishment.override`,
  `finale.entry_count`.
- confidence unknown: `dagger.enabled` (US S4 dagger not imported),
  `seer.enabled` (US S3 Seer not assumed), `recruitment.standard_refusal`,
  `banishment.tie_second` (no second-tie rule stated; engine default kept, not
  a sourced random draw), `finale.dilemma`. `recruitment.modes` is also
  `unknown`-sourced (standard seduce not documented as used), but it is listed
  under unsupported.
- confidence inferred: `shield.duration`, `recruitment.trigger`,
  `early_traitor_depletion.all_traitors_gone`,
  `early_traitor_depletion.majority_autowin`, `finale.terminal_policy_pack`,
  `lifecycle.phase_graph_policy`.
- unsourced (engine default kept): `roster.traitor_count_disclosed`,
  `prize.minimum`, `prize.beneficiary`, `shield.transferable`,
  `shield.max_holders`, `shield.special`,
  `recruitment.standard_replaces_murder`, `recruitment.ultimatum_accept_night`,
  `recruitment.role_transition`, `recruitment.recruit_meets_traitors`,
  `murder.variants`, `murder.traitors_know_teammates`, `banishment.vote`,
  `finale.entry_murder`, `finale.banish_vote`, `lifecycle.day_1_round_table`,
  `missions.role_conditioned_sabotage`, `twists.enabled`.
- omitted (not modelled): poisoned apple (catch it; reveal at the end of the
  Wake), poisoned chalice with a one-minute trade (a Traitor drinking it
  cancels the murder), Death Parade murder shortlist, fire tie resolved by
  revote (2-2 then 3-1, no plea described).

Mechanics needed to make it runnable:

1. `prize.adjustments: traitor_banish_bonus`: add a fixed amount ($15,000) to
   the pot for each Traitor banished at a round table before the finale; the
   fire banishments do not count. Needs a per-profile amount and cut-off.
2. Accomplice trial (`recruitment.modes: accomplice_trial`): the Traitors
   name two candidates, both do tests, the Traitors cloak one and murder the
   other that night. Recruit plus murder, like the IE and Celebrity modes.
3. Pardon (`banishment.override: pardon`, and the matching
   `twists.enabled: pardon` if it is modelled as a twist): a mission winner
   may cancel one banishment, after the vote and before the player leaves.
   The cancelled player stays in the game and the round table ends with no
   banishment.
4. Reveal cut-off `last_banishment_before_endgame`: the last round-table
   banishment before the fire and all fire banishments do not reveal roles.
   The terminal pack role-reveal policy must agree.
5. Five-player fire (`finale.entry_count: 5`): the same pack and layout work
   as UK Celebrity S2. A shared five-player vote-or-end pack would unblock
   both.

Mechanics needed to make it faithful (after runnable):

6. Murder skins: `murder.variants=poisoned_apple` with
   `murder.reveal_delay=end_of_wake`, `poisoned_chalice` with a trade window
   and a Traitor-drinks-cancels rule, and `death_parade` as a murder shortlist
   (not the UK Celebrity S2 imprisonment).
7. A fire tie rule: a tied End/Banish vote at the fire leads to a revote, not
   a random draw.
8. A US terminal pack that replaces the borrowed `uk_s3_vote_or_end`, and
   sources for the unknown second-tie rule.

## Mechanics needed across all four seasons

The next engine packet can group the runnable blockers by mechanic:

| Mechanic | Seasons blocked |
| --- | --- |
| Non-four fire entry (`finale.entry_count` 3 or 5) and terminal packs for them | `ie_s2` (3), `uk_celebrity_s2` (5), `us_s5_new_blood` (5) |
| Recruitment that also murders (duel, accomplice trial, night-one recruit picks the murder) | `uk_celebrity_s2`, `us_s5_new_blood`, `ie_s2` |
| Secret Traitor plus shortlist murder | `uk_s4` |
| Charity beneficiary | `uk_celebrity_s2` |
| Dagger second tie | `ie_s2` |
| Traitor banishment bonus | `us_s5_new_blood` |
| Pardon | `us_s5_new_blood` |
| Reveal cut-off at the last pre-endgame banishment | `us_s5_new_blood` |
