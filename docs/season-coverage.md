# Season coverage

Summary: which real seasons ship as profiles, whether the engine can run them,
how faithful they are, and the exact engine mechanics each one still needs.
The "mechanics needed" lists are the spec for the next engine packet.

Sources: `traitorsim-research/season-rules-2026-11/<season>.yaml` (claim by
claim) and, for UK S4, the broadcast check in
`evidence/traitorsim/uk-s04-finale/README.md`. Format and rules:
`docs/rulesets.md`. Tests: `tests/test_ruleset_seasons_p3a.py` (UK S4, UK
Celebrity S2), `tests/test_ruleset_seasons_p3b.py` (IE S2, US New Blood),
`tests/test_finale_entry_and_charity_p4a.py` (P4a engine mechanics),
`tests/test_ie_s2_runnable_p4b.py` (P4b: IE S2 recruit and dagger tie, plus
a full scripted IE S2 game), `tests/test_uk_celebrity_s2_duel_p4c.py`
(P4c: the Celebrity duel, plus a full scripted UK Celebrity S2 game) and
`tests/test_uk_s4_secret_traitor_p4d.py` (P4d: the Secret Traitor and
shortlist murder, plus a full scripted UK S4 game) and
`tests/test_us_s5_bonus_and_reveal_stop_p4e.py` (P4e: New Blood's Traitor
banishment bonus and reveal cut-off, plus a full scripted game on a test-only
copy of the profile) and `tests/test_us_s5_accomplice_and_pardon_p4f.py`
(P4f: the Accomplice trial and the pardon, plus a full scripted
`us_s5_new_blood` game).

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
| `uk_s4` | yes | approximate | - |
| `uk_celebrity_s2` | yes | approximate | - |
| `ie_s2` | yes | approximate | - |
| `us_s5_new_blood` | yes | approximate | - |

P4a (engine) made `finale.entry_count` 3, 4 and 5 and `prize.beneficiary:
charity` executable, so those reasons are gone from `uk_celebrity_s2`,
`ie_s2` and `us_s5_new_blood`. P4b (engine) made
`recruitment.modes: early_recruit_chooses_murder` and
`banishment.tie_second: dagger_chest` executable, so `ie_s2` now runs. P4c
(engine) made `recruitment.modes: duel` executable, so `uk_celebrity_s2` now
runs. P4d (engine) made `twists.enabled: secret_traitor`, `murder.mode:
shortlist` and `murder.pool: shortlist_only` executable, so `uk_s4` now runs.
P4e (engine) made `prize.adjustments: traitor_banish_bonus` and
`banishment.role_reveal_stops_at: last_banishment_before_endgame`
executable. P4f (engine) made `recruitment.modes: accomplice_trial` and
`banishment.override: pardon` executable, so `us_s5_new_blood` now runs and
every shipped profile is runnable; a test pins every profile's (empty)
reasons. How it works: `docs/rulesets.md`, "US New Blood Accomplice trial and
pardon", "Finale entry and prize award", "US New Blood bonus and reveal
cut-off", "UK S4 Secret Traitor", "UK Celebrity S2 duel" and "Ireland S2
mechanics".

None of these seasons is `faithful`: every one has `unknown` and `inferred`
parameters and omitted mechanics. Fixing a profile's refusals makes it
runnable and `approximate`.

R3 (engine) makes `recruitment.trigger: director_triggered` recruit in real
runs: `uk_s4`, `uk_celebrity_s2`, `ie_s2` and `us_s5_new_blood` now get a
`standard` offer the night after a revealed Traitor banishment, or the
`sole_traitor_ultimatum` when one Traitor is left (both modes are listed in
all four), Traitor-nominated, capped at the initial Traitor count. The policy
is an `inferred` detail claim (`recruitment.trigger:director_policy`), so it
is one more `confidence inferred` gap in each profile. `uk_s3` is unchanged.
When the last Traitor goes before the fire, the game continues with no murder
(`early_traitor_depletion.all_traitors_gone: continue_without_murder`, the
existing rule). See `docs/rulesets.md`, "Director recruitment policy (R3)".

## Director boundaries in real runs (D1)

Before D1 only two director boundaries ran in a real
`python -m traitorsim --ruleset X` game: the R3 recruitment policy and the
Secret Traitor draw. Every other `schedule_*`/`grant_*` call had zero
non-test callers. D1 adds a bounded host-only default policy for each one a
profile enables (how: `docs/rulesets.md`, "Director boundary policies
(D1)"). Explicit calls still win; each policy has its own `GameConfig`
switch; decisions go to the host-only `data/sessions/<id>/host_audit.json`.

Cell = enabled by profile? / fires in a real run after D1 (before D1) /
policy source for timing (holder or target rule). `-` = the profile does not
enable it. Sources: sourced = a season YAML or press recap names when;
inferred = engine choice, recorded as an `inferred` detail claim.

| Boundary | uk_s3 | uk_s4 | uk_celebrity_s2 | ie_s2 | us_s5_new_blood |
| --- | --- | --- | --- | --- | --- |
| Seer mission `schedule_seer_directive` | yes / yes (no) / inferred: first mission with <= 5 alive, stands in for the episode-11 mission (holder: top mission score, sourced) | - | - | - | - |
| Secret Traitor naming `designate_secret_traitor` | - | yes / yes, recorded draw (yes) / inferred draw | - | - | - |
| Secret Traitor power end `schedule_secret_traitor_power_end` | - | yes / yes (no) / sourced: day 4 (Fiona became a normal Traitor in episode 4) | - | - | - |
| Standard offer (`schedule_recruitment_directive`, `standard`) | yes / no, by design (no) / - (v1 contract forbids automatic offers; S3 had none) | yes / yes (yes, R3) / inferred (R3) | yes / yes (yes, R3) / inferred (R3) | yes / yes (yes, R3) / inferred (R3) | yes / yes (yes, R3) / inferred (R3) |
| Sole-Traitor ultimatum | yes / yes (no) / sourced: when one Traitor remains, except the finale (Traitor nominates) | yes / yes (yes, R3) / inferred (R3) | yes / yes (yes, R3) / inferred (R3) | yes / yes (yes, R3) / inferred (R3) | yes / yes (yes, R3) / inferred (R3) |
| Night-one early recruit | - | - | - | yes / yes (no) / sourced: night one (target: Traitor nominations, inferred) | - |
| Night-one duel | - | - | yes / yes (no) / sourced: opening night (pleaders: Traitor nominations, inferred) | - | - |
| Accomplice trial | - | - | - | - | yes / yes (no) / sourced: night 3, episode 3 (Accomplices: original Traitors' nominations, inferred) |
| Pardon `grant_pardon` | - | - | - | - | yes / yes (no) / sourced: day 8, episode 8 (holder: top mission score, sourced) |
| Traitor banishment bonus | - | - | - | - | yes / yes (yes, automatic) / sourced (not a director call) |
| Reveal cut-off | yes / yes (yes, automatic) / sourced | yes / yes (yes) / broadcast | yes / yes (yes) / sourced | yes / yes (yes) / sourced | yes / yes (yes) / sourced |

Not wired, on purpose: uk_s3's general seduction after a Traitor
banishment (the frozen v1 contract says `automatic_after_traitor_banishment:
false`; S3's two recruits were both ultimatums). Each D1 policy fires
exactly once in a full scripted engine game per profile in
`tests/test_director_boundary_policies_d1.py`; the tests do not spawn real
LLM players (AGENTS.md forbids running `python -m traitorsim` directly here).

The uk_s3 day-14 crash (`data/games/game_20261127_094632.log`) had the same
root cause: uk_s3 enters the fire only through the Seer sequence, and with
no Seer directive the ordinary Round Tables banished the house from 22 to
one player. The lone speaker had nobody to accuse, so
`_fallback_public_statement` called `min()` on an empty list. Fixed three
ways: the Seer policy above, fire entry by roster once the Seer can no
longer open it, and a fallback that skips the statement instead of raising.

P3b added one vocabulary value, `recruitment.modes: early_recruit_chooses_murder`,
for IE S2's night-one recruit (supported since P4b). Everything else IE S2
and New Blood need was already registered.

## uk_s4: The Traitors UK Series 4

Roster 22 with 4 Traitors (Hugo, Rachel, Stephen, plus Fiona Hughes as Secret
Traitor). GBP, ceiling 120000 (fan-wiki; £95,750 won). Fan-wiki claims accepted.

Runnable since P4d, and still `approximate`. Its core mechanic now runs
(how: `docs/rulesets.md`, "UK S4 Secret Traitor"):

- Secret Traitor (`twists.enabled=[secret_traitor]`, fan-wiki): one of the
  four starting Traitors (director-named, else a recorded draw). While her
  power lasts she knows the regular Traitors; they, the Faithfuls and the
  public and audience views do not know her (`concealed_traitor_ids` in the
  knowledge snapshot; the audience sees no living Faithful's role meanwhile,
  so she cannot be singled out; the GM opening counts her with the
  Faithfuls). Her power ends at a director-scheduled day standing in for the
  regulars' secret mission (or at GAME_END at the latest), then she joins
  the conclave and appears in Traitor and audience views.
- Shortlist murder (`murder.mode=shortlist`, `murder.pool=shortlist_only`,
  fan-wiki): a per-phase mode. While she is active she writes three names
  (legal living Faithfuls only) and the regular Traitors murder one of them;
  afterwards murder reverts to conclave. Recorded in
  `murder_decision_history` with `mode`.
- A full scripted 22-player game (shortlist nights 1-3, power ends night 4,
  fire entered at four, no role reveal from the final Round Table onward)
  runs in `tests/test_uk_s4_secret_traitor_p4d.py`.

Engine change shared with other roster-entry profiles: with
`banishment.role_reveal_stops_at=final_round_table_and_fire`, the Round
Table banishment that brings the roster to `finale.entry_count` no longer
reveals the role (UK S4 E12, 00:41:37). This also applies to `ie_s2` and
`uk_celebrity_s2`, which declare the same value; `uk_s3` is unchanged.

Broadcast-verified (official, BBC One S4E12 via iPlayer, with timestamps in
each claim note): fire entry at 4, vote-to-end, unanimous End, any Banish
Again continues, game ends at 2, no role reveal from the final Round Table
onward, Traitors take and split equally else Faithfuls split equally, no
dilemma, GBP, personal prize.

Fidelity gaps:

- inferred details of the P4d mechanics. The YAML is silent on each, so each
  is a `twists.enabled:*` or `murder.mode:*` detail claim with confidence
  `inferred`, listed as its own gap:
  - `secret_traitor_selection`: the director names her before night one;
    otherwise a recorded SHA-256 draw among the living starting Traitors.
  - `secret_traitor_power_end`: the secret mission is not modelled; a
    director-scheduled day stands in for it. The power also ends if she or
    every regular Traitor is gone. Unscheduled, it lasts the whole game.
  - `secret_traitor_knowledge`: she is hidden from regular Traitors,
    Faithfuls, public and audience views and the GM opening while active;
    afterwards she shows in Traitor and audience views. No public reveal.
  - `shortlist_size`: three distinct living Faithfuls (fewer if fewer
    remain), never a Traitor (YAML lists this as unknown).
  - `shortlist_invalid_fallback`: a missing or illegal nomination falls back
    to highest social influence, then player ID.
  - `shortlist_pick`: the regulars see only the shortlist IDs and pick by
    the conclave rule; she does not vote on the pick.
  - `shortlist_shield`: a Shield on the pick blocks the murder with no
    substitute.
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

Done in P4d: the Secret Traitor and shortlist murder.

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
7. Sources for the unknown and unsourced parameters above, and a modelled
   secret mission that ends the Secret Traitor's power.

## uk_celebrity_s2: The Celebrity Traitors UK Series 2

Roster 21 with 2 starting Traitors (Maya Jama, Richard E. Grant); three more
were recruited. GBP, ceiling 100000 for charity (BBC Media Centre, official;
£83,000 won). Fan-wiki claims accepted.

Runnable since P4c, and still `approximate`. Its core mechanic now runs
(how: `docs/rulesets.md`, "UK Celebrity S2 duel"):

- Night-one recruitment duel (`recruitment.modes` contains `duel`, fan-wiki):
  the two Traitors pick two Faithfuls to plead, recruit one (James Acaster)
  and murder the other (Amol). Recruit plus murder of the rejected pleader in
  one night; no other murder that night. Only the chosen pleader gets the
  offer, and the pleaders and the choice never reach Faithful or public
  views. A full scripted 21-player game (duel on night one, fire at five,
  charity prize) runs in `tests/test_uk_celebrity_s2_duel_p4c.py`.

Executable since P4a: the charity prize (`prize.beneficiary=charity`,
official; the result records the beneficiary as charity and the GM never
calls it personal winnings) and fire entry at five (`finale.entry_count=5`,
fan-wiki).

Fidelity gaps:

- inferred details of the P4c duel. The YAML is silent on each, so each is a
  `recruitment.modes:*` detail claim with confidence `inferred`, listed as
  its own gap (the duel itself is a fan-wiki `recruitment.modes:duel` claim):
  - `duel_pleader_selection`: the director names both pleaders in the
    night-one duel directive; they must be two distinct living Faithfuls.
  - `duel_choice`: each living Traitor proposes which pleader is murdered;
    most proposals wins, a tie or no valid proposal falls back to highest
    social influence, then player ID. Pleas are not modelled.
  - `duel_decline`: a decline leaves the chosen pleader Faithful and the
    reject is still murdered. (James accepted.) A missing answer counts as
    accept.
  - `duel_shield`: a Shield on the reject blocks that murder, with no
    substitute victim (`shield.failed_murder` is itself unknown here).
- confidence unknown: `recruitment.modes` (the sole-Traitor ultimatum it
  also lists is not documented), `shield.failed_murder`, `seer.enabled`,
  `recruitment.standard_refusal` (no refusal happened),
  `early_traitor_depletion.sole_traitor` (no ultimatum documented),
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

Done in P4a: charity beneficiary and five-player fire entry. Done in P4c:
the night-one recruitment duel.

Mechanics needed to make it faithful (after runnable):

2. Traitors' gift dagger with a player-narrowed eligible list
   (`dagger.source=traitors_gift`, `visibility=traitors_chose_holder`).
3. Shield variants: `shield.source=traitors_gift` with teammate extension,
   trustworthy-nominee assigns shields, `shield.special=sacrifice_banks_money`.
4. Murder skins: `murder.mode=plain_sight` (perfume yawn), `face_to_face`
   (crypt with one lockable crypt), `murder.variants=death_parade`
   (imprisoned players cannot defend themselves at the round table).
5. Sources for the unknown parameters, especially finale role reveal and the
   second-tie draw method.

## ie_s2: The Traitors Ireland Series 2

Roster 23 with 3 starting Traitors (Carla, Fionula, Páraic); Edelle, Aoife and
Pauric were recruited. EUR, ceiling 50000 (Wikipedia; €45,850 won by two
Faithfuls). Every claim is Wikipedia (fan-wiki) or weaker. Fan-wiki is
accepted.

Runnable since P4b, and still `approximate`. Its two core mechanics now run
(how: `docs/rulesets.md`, "Ireland S2 mechanics"):

- Night-one recruit who picks the murder (`recruitment.modes` contains
  `early_recruit_chooses_murder`, fan-wiki): the Traitors recruited Edelle on
  night one, she did not meet them at the first conclave, and she alone chose
  the murder (Emma) from their shortlist. The murder still happened, so this
  is recruit plus murder, not recruit instead of murder. The engine keeps the
  recruit out of the night-one conclave: she sees only the shortlist IDs,
  not who proposed them or why.
- Dagger second tie (`banishment.tie_second=dagger_chest`, fan-wiki): the IE
  format resolves a second tie with a dagger held by a random player outside
  the tie. In episode 12 it decided Carla's banishment, so it determined who
  reached the fire.

Executable since P4a: fire entry at three (`finale.entry_count=3`, fan-wiki;
the endgame was Anna, Diego and Pauric). A full scripted 23-player game
(recruit on night one, a dagger tie at the last Round Table, fire at three)
runs in `tests/test_ie_s2_runnable_p4b.py`.

Fidelity gaps:

- inferred details of the two P4b mechanics. The YAML is silent on each, so
  each is a `recruitment.modes:*` or `banishment.tie_second:*` detail claim
  with confidence `inferred`, and each is listed as its own gap:
  - `early_recruit_shortlist_size`: one distinct nomination per living
    original Traitor (three in S2, matching Denis, Emma and Kayleigh).
  - `early_recruit_decline`: if the target declines, they stay Faithful and
    the originals murder by ordinary conclave. (Edelle accepted.)
  - `early_recruit_invalid_choice_fallback`: a missing or off-list nomination
    or recruit choice falls back to highest social influence, then player ID.
  - `dagger_holder_pool`: the living players outside the original tied set.
  - `dagger_holder_draw`: a recorded SHA-256 draw stands in for the chest
    draw.
  - `dagger_decision`: the holder casts one public ballot, restricted to the
    players still tied after the runoff, and that player is banished. (In S2,
    Diego's dagger vote counted twice and banished Carla.) Fire ties keep the
    pack's runoff-then-draw.
  - `dagger_no_holder_fallback`: if every living player is in the original
    tie nobody can hold the dagger; the recorded draw among the still-tied
    players decides.
  `recruitment.modes:early_recruit_unmet_first_night` (fan-wiki, counts as
  sourced): while she picks the night-one murder the recruit's role view
  lists no teammates; she meets them once it resolves.
- confidence unknown: `shield.failed_murder`, `seer.enabled` (no Seer on the
  format page), `recruitment.standard_refusal` (two-Traitor seduce decline not
  tested), `banishment.role_reveal_stops_at` and `finale.role_reveal` (Ireland
  pages do not say; UK S3+ silence not imported), `finale.dilemma`.
- confidence inferred: `prize.beneficiary` (no charity rule stated),
  `shield.duration`, `recruitment.trigger`,
  `recruitment.recruit_meets_traitors` (`immediately` for the later ultimatum
  recruits; the night-one separation is the detail above; `after_first_night`
  is not executed), `early_traitor_depletion.all_traitors_gone`,
  `early_traitor_depletion.majority_autowin`, `finale.terminal_policy_pack`,
  `lifecycle.phase_graph_policy`.
- unsourced (engine default kept): `roster.traitor_count_disclosed`,
  `prize.minimum`, `prize.adjustments`, `shield.transferable`,
  `shield.max_holders`, `shield.special`, `dagger.enabled`,
  `recruitment.role_transition`, `murder.variants`,
  `murder.traitors_know_teammates`, `banishment.override`,
  `finale.entry_murder`, `finale.banish_vote`, `lifecycle.day_1_round_table`,
  `missions.role_conditioned_sabotage`, `twists.enabled`.
- omitted (not modelled): Traitors' gift dagger (Anna, episodes 9-10), €200
  shield purchase from the pot (episode 7), death row of six with an
  Irish-language quiz save, delayed-curse plain-sight murder (Janet), well
  mission blocks the murder (episode 11), secret married couple.

Not modelled and not a gap: Anna's €2,000 side prize (YAML: inclusion in the
pot unknown) and Gráinne's withdrawal.

Done in P4a: three-player fire entry. Done in P4b: night-one recruit plus
murder, and the dagger second tie.

Mechanics needed to make it faithful (after runnable):

3. Traitors' gift dagger: `dagger.enabled=true`, `source=traitors_gift`,
   `window=next_banishment`, `vote_multiplier=2`, replacing that night's
   murder.
4. `prize.adjustments: shield_purchase` (€200 from the pot buys a shield).
5. Murder skins: `murder.variants=death_row` (six on the row, a mission saves
   a pair, only the row can be murdered next), `murder.mode=plain_sight` with
   `murder.reveal_delay=end_of_mission` (delayed curse), and
   `murder.variants=blocked_by_mission`.
6. Sources for the unknowns, above all whether fire banishments reveal roles,
   and an IE terminal pack that replaces the borrowed `uk_s3_vote_or_end`.

## us_s5_new_blood: The Traitors: New Blood

The NBC civilian cycle that ended on 19 November 2026. Wikipedia's US overview
calls it season 5; Fandom calls it New Blood Season 1. It is not the unaired
Peacock celebrity cycle. Roster 22 with 2 starting Traitors (Joe, Tomica);
Katie joined via the Accomplice trial and Shane by ultimatum. USD, ceiling
250000 (Wikipedia; $246,300 won by Shane as the sole Traitor). Every claim is
Wikipedia (fan-wiki) or weaker. Fan-wiki is accepted.

Runnable since P4f, and still `approximate` (how: `docs/rulesets.md`, "US
New Blood Accomplice trial and pardon"):

- Accomplice trial (`recruitment.modes` contains `accomplice_trial`,
  fan-wiki): two contestants are Accomplices; the original Traitors cloak one
  (Katie) and murder the other (Xavier) that night. It produced the Traitor
  who later recruited the winner.
- Pardon (`banishment.override=pardon`, fan-wiki): a mission winner (Shane)
  may undo one banishment. He pardoned Victor, who then reached the fire.

Executable since P4a: fire entry at five (`finale.entry_count=5`; the endgame
opened with Shane, Abbey, Wyatt, Victor and Katie).

Executable since P4e (how: `docs/rulesets.md`, "US New Blood bonus and reveal
cut-off"):

- Traitor banishment bonus (`prize.adjustments=[traitor_banish_bonus]`,
  `prize.traitor_banish_bonus=15000`, fan-wiki): each Traitor banished at a
  revealed Round Table before the finale adds $15,000 (Tomica, Joe). Fire
  banishments never add it (Katie). Recorded in
  `GameState.prize_adjustment_history` and a `PRIZE_ADJUSTMENT` event.
- Reveal cut-off (`banishment.role_reveal_stops_at=last_banishment_before_endgame`,
  fan-wiki): the Round Table banishment that brings the roster to five is
  silent, as are all fire banishments. It shares the stop point with UK S4's
  `final_round_table_and_fire`.

Fidelity gaps:

- unsupported by engine: none.
- inferred details of the P4f mechanics (each a detail claim with confidence
  `inferred`, listed as its own gap):
  - `recruitment.modes:accomplice_trial_candidates`: the director schedules
    the trial on any night with two distinct living Faithfuls; the tests are
    not modelled.
  - `recruitment.modes:accomplice_trial_choice`: each living original Traitor
    (every living Traitor if no original is alive) proposes which Accomplice
    dies; most proposals, then social influence, then player ID.
  - `recruitment.modes:accomplice_trial_decline`: missing answer accepts; a
    decline stays Faithful; the other is murdered either way; one murder.
  - `recruitment.modes:accomplice_trial_shield`: a Shield on the reject blocks
    the murder with no substitute.
  - `banishment.override:pardon_holder`: the director grants the pardon to one
    living player for one day (the mission is not modelled).
  - `banishment.override:pardon_uses`: one per game, only at that day's
    ordinary Round Table; never at the fire; unused, it expires.
  - `banishment.override:pardon_timing`: asked after the vote and tie-break,
    before the player leaves or any reveal; pardoned means no banishment that
    day (no revote), no reveal, no Traitor bonus.
  - `banishment.override:pardon_fallback`: a missing or malformed answer lets
    the banishment stand.
  - `banishment.override:pardon_role_hidden`: the pardoned player's role never
    reaches player or public views.
  `recruitment.modes:accomplice_trial` is a fan-wiki detail claim and counts
  as sourced.
- inferred details of the P4e mechanics. The YAML is silent on each, so each
  is a detail claim with confidence `inferred`, listed as its own gap:
  - `prize.adjustments:bonus_on_silent_banishment`: a Traitor banished at the
    unrevealed last pre-endgame banishment adds nothing, because a moving pot
    would reveal the role.
  - `prize.adjustments:bonus_pot_ceiling`: a bonus never lifts the pot above
    `prize.ceiling` ($250,000); it is capped there (applied amount recorded),
    and a pot already above the cap is never reduced.
  - `prize.adjustments:bonus_recruited_traitor`: the bonus follows the role at
    banishment, so a recruited Traitor counts like an original.
  - `banishment.role_reveal_stops_at:stop_point`: the last banishment before
    the endgame is the Round Table banishment that brings the living roster
    to `finale.entry_count`. If a night murder reaches the count instead, the
    previous banishment was already revealed and no Round Table is silenced.
  `prize.adjustments:bonus_timing` (pre-finale only) is a fan-wiki detail
  claim and counts as sourced.
- confidence unknown: `dagger.enabled` (US S4 dagger not imported),
  `seer.enabled` (US S3 Seer not assumed), `recruitment.standard_refusal`,
  `banishment.tie_second` (no second-tie rule stated; engine default kept, not
  a sourced random draw), `finale.dilemma`, `recruitment.modes` (the
  parameter claim is `unknown` because the standard seduce is not documented
  as used; the accomplice trial itself is a fan-wiki detail).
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

Done in P4a: five-player fire entry. Done in P4e: the Traitor banishment
bonus (1) and the reveal cut-off (4). Done in P4f: the Accomplice trial (2)
and the pardon (3), modelled as `banishment.override` only
(`twists.enabled: pardon` stays unexecutable vocabulary).

Mechanics needed to make it faithful (after runnable):

5. Murder skins: `murder.variants=poisoned_apple` with
   `murder.reveal_delay=end_of_wake`, `poisoned_chalice` with a trade window
   and a Traitor-drinks-cancels rule, and `death_parade` as a murder shortlist
   (not the UK Celebrity S2 imprisonment).
6. A fire tie rule: a tied End/Banish vote at the fire leads to a revote, not
   a random draw.
7. A US terminal pack that replaces the borrowed `uk_s3_vote_or_end`, and
   sources for the unknown second-tie rule.

## Mechanics needed across all four seasons

The next engine packet can group the runnable blockers by mechanic. Done in
P4a: non-four fire entry (3, 5) and the charity beneficiary. Done in P4b:
night-one recruit picks the murder and the dagger second tie (`ie_s2`). Done
in P4c: the recruitment duel (`uk_celebrity_s2`). Done in P4d: the Secret
Traitor plus shortlist murder (`uk_s4`). Done in P4e: the Traitor
banishment bonus and the last-pre-endgame reveal cut-off (`us_s5_new_blood`).
Done in P4f: the Accomplice trial (built on the P4c duel's pair path) and the
pardon (`us_s5_new_blood`).

No shipped season is blocked any more. The remaining work is fidelity (the
omitted mechanics and `unknown` claims listed per season above).
