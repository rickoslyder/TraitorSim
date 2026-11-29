# Rulesets: season profiles, primitives and fidelity

Summary: each season is a versioned data profile composed of registered mechanic
primitives. Loading fails closed on any value the engine cannot execute. Every
profile carries per-claim provenance and gets a computed `fidelity` label.

Code:

- `src/traitorsim/core/ruleset_primitives.py`: the primitive registry (`PRIMITIVES`).
- `src/traitorsim/core/ruleset_profiles.py`: schema-v2 validation, fidelity,
  per-profile assertions, and the uk_s3 v1-to-v2 adapter.
- `src/traitorsim/core/rulesets.py`: `load_ruleset`, `load_profile`,
  `to_profile`, `ruleset_fidelity`, `validate_ruleset`, `resolve_ruleset`
  (returns the frozen `ActiveRuleset`), `list_rulesets`.
- `src/traitorsim/rulesets/*.json`: shipped profiles. `uk_s3`, `ie_s2`,
  `uk_celebrity_s2`, `uk_s4` and `us_s5_new_blood` are all runnable (see
  `docs/season-coverage.md`).
- `tests/fixtures/rulesets/minimal_alt.json`: test-only profile, not shipped.

Status: the loader, registry, fidelity, config selection and engine
selection are in place (packets P1a + P1b). P3a ships the first real season
profiles, `uk_s4` and `uk_celebrity_s2`; P3b adds `ie_s2` and
`us_s5_new_blood`. All four are refused at load because they need mechanics
the engine does not execute yet; `docs/season-coverage.md` lists the gaps and
the engine work needed. P4a makes `finale.entry_count` 3, 4 and 5 and
`prize.beneficiary: charity` executable (see "Finale entry and prize award"
below). P4b makes `recruitment.modes: early_recruit_chooses_murder` and
`banishment.tie_second: dagger_chest` executable, so `ie_s2` now runs (see
"Ireland S2 mechanics" below). P4c makes `recruitment.modes: duel`
executable, so `uk_celebrity_s2` now runs (see "UK Celebrity S2 duel"
below). P4d makes `twists.enabled: secret_traitor`, `murder.mode: shortlist`
and `murder.pool: shortlist_only` executable, so `uk_s4` now runs (see "UK S4
Secret Traitor" below). P4e makes `prize.adjustments: traitor_banish_bonus`
and `banishment.role_reveal_stops_at: last_banishment_before_endgame`
executable (see "US New Blood bonus and reveal cut-off" below). P4f makes
`recruitment.modes: accomplice_trial` and `banishment.override: pardon`
executable, so `us_s5_new_blood` now runs and no shipped profile is refused
(see "US New Blood Accomplice trial and pardon" below).

## US New Blood Accomplice trial and pardon (P4f)

Source: `us-s05-new-blood.yaml` (`recruitment.accomplice_trial`,
`special_powers.other: accomplice_trial, pardon`,
`banishment.pardon_override`). Silent details are `inferred` detail claims in
the profile.

- Accomplice trial: `recruitment.modes` contains `accomplice_trial`. The
  director schedules it with `schedule_recruitment_directive(night=n,
  mode="accomplice_trial", target_player_id=a, second_target_player_id=b)`
  on any night (Katie and Xavier were episode 3). Scheduling and night
  execution both require the ruleset mode and two distinct living Faithful
  candidates (at least one living Traitor); the pair is stored sorted and
  bound into the directive ID (`recruitment-night-00n-accomplice_trial-a-b`).
  It shares the duel's pair path: each living original (never recruited)
  Traitor proposes which candidate is murdered (every living Traitor if no
  original is alive); most proposals wins, a tie or no valid proposal falls
  back to social influence then player ID. Only the other candidate gets the
  private offer; a missing answer accepts. The reject is murdered whether the
  offer is accepted or declined, and no other murder happens that night; a
  Shield blocks it with no substitute. Record: `murder_decision_history`
  (`mode: accomplice_trial`, `candidate_ids`, `recruit_target_id`,
  `selected_target_id`) and `recruitment_history`
  (`accomplice_candidate_ids`, `night_path`). Breakfast publishes only the
  victim; the candidates, the cloaked recruit and the choice stay out of
  Faithful and public views. The tests themselves are not modelled.
- Pardon: `banishment.override: pardon`. The director calls
  `engine.grant_pardon(holder_id=..., day=n)` for the player who won the
  pardon mission (the mission is not modelled). One pardon per game. At day
  `n`'s ordinary Round Table, after the vote and any tie-break and before the
  player leaves or any role is revealed, the holder's agent is asked
  `decide_pardon_async(day=, banished_player_id=)` (offer in
  `tool_context["active_pardon_offer"]`, erased afterwards). `PlayerAgentSDK`
  answers through the single-use private MCP tool `decide_pardon(day,
  banished_player_id, decision, reasoning)`, checked against the offer and
  `pardon_record` (granted, today, this holder, this candidate, Round Table
  phase); any invalid or repeated call poisons the answer. The Concordia
  backend picks `pardon`/`let_stand` and passes through the same tool. `True` undoes the
  banishment: the player stays alive, nobody is banished that day (no
  revote), no role is revealed, no Traitor bonus applies, and only
  `vote_completed` is published (no `player_banished`). A `BANISHMENT_PARDONED`
  game event names the player without a role. `False`, a missing or a
  malformed answer lets the banishment stand. The pardon is spent at its
  Round Table, expires if that day passes or the holder is gone, and never
  applies at the fire. Record: `GameState.pardon_record` (`holder_id`, `day`,
  `status`, `banished_candidate_id`, `decision_status`, `holder_reasoning`
  (the holder's private tool reasoning, host-only; `None` on a technical
  fallback), `pardoned_player_id`; also in the export and `host_audit.json`).
  The holder's prompt explains what using it does and that an unused pardon
  is lost (`world/decision_briefs.pardon_brief`). Profiles with
  `banishment.override: none` never offer it. `twists.enabled: pardon` stays
  unexecutable vocabulary.

## Director recruitment policy (R3)

Why: `recruitment.trigger: director_triggered` meant "the director schedules
offers", but no real run had a director, so `uk_s4`, `uk_celebrity_s2`,
`ie_s2` and `us_s5_new_blood` never recruited outside tests (two live ie_s2
games, 2026-11-26: all Traitors banished by day 6 with no offer; one Traitor
alone from day 5 to 11 with no ultimatum). No source says on which nights the
director offers, so the policy is `inferred` (provenance detail claim
`recruitment.trigger:director_policy` in each of the four profiles, a
`confidence inferred` fidelity gap). It follows what the sources do say:
offers came after Traitor banishments (Celebrity S2, IE S2) and the
sole-Traitor ultimatum follows the second-to-last Traitor's exit (New Blood).

- Applies when the profile has `recruitment.enabled: true` and
  `recruitment.trigger: director_triggered`, `GameConfig.enable_recruitment`
  is on, and `GameConfig.director_recruitment_policy` is on (default `True`).
  `uk_s3` is excluded: its v1 contract says
  `automatic_after_traitor_banishment: false`
  (`ActiveRuleset.director_recruitment_policy_applies`). Setting
  `director_recruitment_policy=False` restores explicit-scheduling-only.
- Trigger: an ordinary Round Table banishes a true Traitor and the role is
  revealed (`GameState.last_traitor_banishment_day`, host-only). A silent
  banishment (reveal stop) never triggers: an offer that night would reveal
  the role. A pardoned banishment is not a banishment.
- At the start of that night's Turret (`_apply_director_recruitment_policy_async`,
  before the murder/recruitment switch), with exactly one living Traitor it
  schedules `sole_traitor_ultimatum`, otherwise `standard`, only if the mode
  is in `recruitment.modes`. A mode not listed means no offer and the ordinary
  murder runs. `early_recruit_chooses_murder`, `duel` and `accomplice_trial`
  are never policy-scheduled; they stay explicit director calls.
- Target: the Traitors choose. Each living Traitor nominates through the
  existing conclave tool (`choose_murder_victim_async`, allowed set = living
  Faithfuls, `tool_context["conclave_purpose"] = "recruitment"` so the prompt
  asks for a recruit; erased afterwards). Most nominations wins; a tie or no
  valid nomination falls back to social influence, then player ID (the same
  rule as the murder conclave). UK S4: while the Secret Traitor is concealed
  she alone nominates, since an all-Faithful allowed set would expose her to
  the regulars by subtraction. The directive then goes through
  `schedule_recruitment_directive` and resolves on the existing path
  (accept/decline, ultimatum murder, Shields).
- Guards: no living Traitor means no offer (the engine follows
  `early_traitor_depletion.all_traitors_gone: continue_without_murder`: days
  continue with no murder until the fire; no new win rule). Never during the
  final transition or finale. At most one evaluation per night. Never on a
  night that already has a directive: explicit scheduling wins and is not
  doubled. Total cap: at most `roster.initial_traitors` policy offers per
  game, and none once `recruited_players` reaches that count.
- Record: one host-only entry per evaluation in
  `GameState.director_recruitment_policy_history` (night, mode, status
  `scheduled`/`skipped`, reason, nominations, target, directive ID; also in
  the export). Nothing new is published: the only public trace is the
  existing role-free `RECRUITMENT` event (`visibility: public_safe`) when the
  night resolves.
- Tests: `tests/test_director_recruitment_policy_r3.py` (per profile, both
  modes, unlisted modes, cap, finale, silent reveal, switch, leak check, full
  scripted ie_s2 game).

## Director boundary policies (D1)

Why: every director boundary (`grant_pardon`, `schedule_seer_directive`,
`schedule_secret_traitor_power_end`, the night-one duel / early recruit and
the Accomplice trial via `schedule_recruitment_directive`) had zero non-test
callers, so a real `python -m traitorsim --ruleset X` game never ran them
(live New Blood game: no pardon; live uk_s3 game: no Seer, so the fire never
opened and the house was banished to one player, crashing on day 14). D1
follows R3: each boundary a profile enables gets a deterministic host-only
default policy.

Common rules (`GameEngineAsync._apply_director_*`):

- Applies only when the active profile enables the mechanic. One
  `GameConfig` switch per policy (default `True`; `False` restores
  explicit-call-only): `director_seer_policy`, `director_pardon_policy`,
  `director_secret_traitor_power_end_policy`, `director_early_recruit_policy`,
  `director_duel_policy`, `director_accomplice_trial_policy`,
  `director_sole_traitor_ultimatum_policy`.
- At most once per game. Explicit calls always win: an existing directive,
  pardon or power-end day makes the policy record a skip (`already_scheduled`,
  `already_granted`, `night_already_scheduled`, `mode_already_scheduled`) and
  never schedule a second one. Recruitment policies run before R3 in the
  Turret, so R3 sees their directive and does not double the night.
- Never during the final transition or the fire.
- Winners and targets come from existing mechanics: the mission's
  individual performance scores (highest, then player ID), or the Traitors'
  conclave tool (`choose_murder_victim_async` with `conclave_purpose =
  recruitment`; most nominations, then social influence, then player ID).
- Every evaluation is one host-only record in
  `GameState.director_policy_history` (`policy`, `day`, `source`
  `sourced`/`inferred` for the timing, `provenance` text, `selection_source`,
  `selection_rule`, `status`, `reason`, and the policy's targets). Nothing new
  is published; the only public traces are the existing events
  (`RECRUITMENT` public-safe, `BANISHMENT_PARDONED` with no role,
  `SEER_PRIVATE_INTERACTION_COMPLETE`, breakfast victims).
- Each profile carries an `inferred` detail claim for its policy, so each is
  a fidelity gap: `seer.source:director_policy` (uk_s3),
  `twists.enabled:secret_traitor_power_end_policy` (uk_s4),
  `recruitment.modes:duel_policy` (uk_celebrity_s2),
  `recruitment.modes:early_recruit_policy` (ie_s2),
  `recruitment.modes:accomplice_trial_policy` and
  `banishment.override:pardon_policy` (us_s5_new_blood). The uk_s3 ultimatum
  claim `early_traitor_depletion.sole_traitor:director_policy` is fan-wiki.

Policies (engine day = episode; "one episode per day" is itself inferred):

- Seer (uk_s3, `seer.enabled`). Before the first mission at which the living
  roster is at most `finale.entry_count + 1` (five), unless
  `--seer-mission-day` already scheduled one, the policy schedules the Seer
  directive for that day's mission. Source: uk-s03.yaml, biggest personal
  bank at the episode-11 mission, meeting after that banishment, before the
  final Round Table; the roster trigger is `inferred`. The candidate is the
  existing rule (highest individual score, then player ID) and vests if they
  survive the banishment; the Seer sequence then opens the fire.
- Fire by roster after the Seer policy (uk_s3, crash root cause). Once the
  Seer policy has evaluated and no Seer directive is still pending for today
  or later (no vest, Seer banished, no banishment that day), the fire opens
  when the roster reaches `finale.entry_count`, as in the other profiles.
  With `director_seer_policy=False` the frozen Seer-only entry is unchanged.
- Sole-Traitor ultimatum (uk_s3). The R3 path, ultimatum only: after a
  revealed Traitor banishment that leaves exactly one Traitor, the Traitor
  nominates and the ultimatum runs that night. Source: uk-s03.yaml "ultimatum
  when one Traitor remains, except the last episode" (fan-wiki; S3 had two).
  The general after-banishment seduction stays explicit-only, as the v1
  contract's `automatic_after_traitor_banishment: false` requires.
- Secret Traitor power end (uk_s4). At bootstrap, unless scheduled, her
  power ends on day 4. Source: Wikipedia UK series 4, "hidden ... until
  episode 4, when she became a normal Traitor". Naming her already had a
  recorded-draw default (`_ensure_secret_traitor`).
- Night-one recruit (ie_s2) and duel (uk_celebrity_s2). At the night-one
  Turret, unless a night-one directive exists, the Traitors nominate the
  target (two rounds for the duel's two pleaders) and the directive goes
  through `schedule_recruitment_directive`. Sources: ie-s02.yaml (Edelle,
  night one), uk-celebrity-s02.yaml (opening night duel).
- Accomplice trial (us_s5_new_blood). Night 3 (episode 3, Katie and
  Xavier), retried the next night if night 3 already holds a directive. The
  living original Traitors pick both Accomplices by two nomination rounds.
- Pardon (us_s5_new_blood). Day 8, after the mission: the highest individual
  mission score (then player ID) gets `grant_pardon(day=8)`, usable at that
  day's Round Table only. Source: Gold Derby / NBC Insider episode-8 recaps,
  "as the claimant of the most gold in the day's mission, Shane is awarded
  the Power of the Pardon".

Late-game crash fix: `_fallback_public_statement` returns `None` (statement
skipped, logged) instead of calling `min()` on an empty list when the speaker
has nobody to accuse, and `_enter_finale_at_entry_count` never opens a fire
below `finale.terminal_at`. A run whose house is banished below the minimum
ends `UNRESOLVED` at `max_days` rather than raising.

Host-only audit export: `data/sessions/<id>/host_audit.json` (mode 0600,
atomic, refreshed with every event like `host_world_snapshot.v2.json`;
`src/traitorsim/events/host_audit.py`). It holds the true-role roster,
`director_policy_history`, `director_recruitment_policy_history`, recruitment
directives/history/recruits, `pardon_record`, Seer directives/history/private
knowledge, the Secret Traitor record and power-end day, murder decisions,
prize adjustments, the final transition and the award. No public artifact
(`events.jsonl`, `world_snapshot.json`, canonical public payloads,
projections) reads it, and no API route serves it.

Tests: `tests/test_director_boundary_policies_d1.py` (one full scripted
engine game per profile in which each policy fires exactly once, explicit
calls win, every switch, crash regression with 1-3 living players for every
profile, the live uk_s3 crash scenario, audit file presence/mode and
no-leak checks on every public artifact).

## Engine selection (one frozen ruleset per game)

- `GameConfig.ruleset_id` selects the profile. `None` (legacy direct
  constructors) means the default `uk_s3`. `GameConfig.from_ruleset(id)` sets
  the id and derives the roster. `ruleset_search_paths` adds non-bundled
  directories (tests only); bundled ids always win.
- `GameEngineAsync.__init__` calls `resolve_ruleset(config.ruleset_id)` once,
  before the Game Master, voice emitter or any agent backend is created, and
  stores the result as `engine.ruleset` (an immutable `ActiveRuleset`). Unknown
  ids, unsupported values, or a config roster that contradicts the selected
  profile fail closed with `RulesetError` there.
- Every mechanic the engine used to read from `load_ruleset("uk_s3")` now comes
  from `engine.ruleset`: the lifecycle cursor identity, Shield grants
  (`shield.enabled`, and `config.enable_shields`), the Shield holder cap
  (`shield.max_holders`), director recruitment modes (scheduling and night
  execution refuse a mode not in `recruitment.modes`; `standard` maps to
  `standard_offer`), Seer availability (`seer.enabled`), the tie-draw
  evidence identity, and the finale roster bounds and terminal pack
  (`finale.entry_count`, `finale.terminal_at`, `finale.terminal_policy_pack`).
  For `uk_s3` these are the same values as the v1 contract. A test asserts
  they are equal.
- The lifecycle cursor is bound to the selected ruleset id and version.
  Restoring a cursor bound to a different ruleset is rejected (`ruleset
  mismatch`). The phase-graph policy stays pinned to `uk_s3_lifecycle`, the
  only graph the engine executes.

## Finale entry and prize award (P4a)

- Entry: with the Seer enabled (`uk_s3`), the post-banishment Seer sequence
  stays the only way into the fire, exactly as before. With the Seer disabled,
  the engine enters the fire as soon as the living roster reaches
  `finale.entry_count` (3, 4 or 5): after the Round Table banishment that
  reaches it, or, if a night murder reaches it, in place of the next Round
  Table. It never enters above the entry count. Entry is recorded in
  `no_murder_final_transition` (`target_roster` is the profile's entry count)
  and a `FINALE_ENTRY_ROSTER_REACHED` event. Missions and days are not
  scheduled around a fixed four.
- Fire: the same vote-or-end loop for any entry count. A unanimous End ends
  the game; any Banish Again forces a banishment; at two players the game ends
  automatically; fire banishments never reveal roles
  (`finale.role_reveal: false`).
- The `uk_s3_vote_or_end` pack's seated fire circle reflows its seats, so the
  profile check accepts any entry count for it. A fixed-station layout
  (`settle_reflow_allowed: false`) must still match the entry count exactly.
- Award: at GAME_END the engine records `GameState.prize_award` (also in the
  export): `{beneficiary, currency, pot, recipient_ids, recipient_role,
  share_per_recipient}`. Any surviving Traitors split the pot equally,
  otherwise the surviving Faithfuls do. `beneficiary: charity` does not change
  the accounting. It labels the award as going to the winners' chosen
  charities. The GM finale call then gets `beneficiary="charity"`, and both
  the prompt and the offline fallback say the pot is for charity and never
  describe it as personal winnings. `personal` games make the same GM call
  as before.

## US New Blood bonus and reveal cut-off (P4e)

Source: `us-s05-new-blood.yaml` (`prize.traitor_banish_bonus`,
`banishment.role_revealed_at_banishment`). Silent details are `inferred`
detail claims in the profile.

- Bonus: `prize.adjustments` lists `traitor_banish_bonus` exactly when
  `prize.traitor_banish_bonus` (a positive amount, optional parameter)
  is declared (cross-field check). After a revealed ordinary Round Table
  banishment of a Traitor (original or recruited), before the fire, the
  engine adds the amount to `prize_pot`. It never applies during the fire,
  and never at a silent stop-point banishment (a moving pot would reveal the
  role). The pot never rises above `prize.ceiling`: a bonus that would pass
  it is capped, and the applied amount is recorded. Each application goes
  into `GameState.prize_adjustment_history` (`day`, `adjustment`,
  `player_id`, `bonus`, `applied`, `pot_before`, `pot_after`; also in the
  export) and a `PRIZE_ADJUSTMENT` game event. The Traitor's role is already
  public at that point.
- Reveal cut-off: `last_banishment_before_endgame` and
  `final_round_table_and_fire` form `ROSTER_ENTRY_REVEAL_STOPS`. Both stop at
  the Round Table banishment that brings the living roster to
  `finale.entry_count`; that one and every fire banishment are silent
  (`ActiveRuleset.round_table_reveals_role`). The New Blood value requires a
  disabled Seer (roster-driven entry) and, like the UK value,
  `finale.role_reveal: false`. Silent banishments keep the existing policy:
  the role is stripped from the public payload and left out of
  `publicly_revealed_role_ids`, and only the audience overlay shows it.

## UK S4 Secret Traitor (P4d)

Source: `uk-s04.yaml` (`special_powers.secret_traitor`, `murder.default`).
Silent details are `inferred` detail claims in the profile.

- `twists.enabled: secret_traitor`, `murder.mode: shortlist` and
  `murder.pool: shortlist_only` execute only together (cross-field check),
  with at least two starting Traitors. `murder.mode` is a per-phase mode:
  `engine.current_murder_mode()` is `shortlist` while the Secret Traitor's
  power is active and `conclave` afterwards.
- Selection: the director calls `engine.designate_secret_traitor(id)` before
  night one (a living starting Traitor). Otherwise the engine records a
  SHA-256 draw among the starting Traitors at bootstrap or the first night.
- Power end: `engine.schedule_secret_traitor_power_end(day=n)` stands in for
  the regulars' secret mission; from night `n` she joins the conclave. The
  power also ends if she or every regular Traitor is gone. The record is
  `GameState.secret_traitor_record` (host-only; also in the export).
- Knowledge separation while active: `private_knowledge_for` lists her
  teammates to her but leaves her out of every regular Traitor's teammates.
  The knowledge snapshot carries `concealed_traitor_ids` (only while active),
  and `project_knowledge` hides her role and team membership from regular
  Traitors, Faithfuls, public and audience views. While she is concealed the
  audience view also hides every living Faithful's role (dead players and
  the known Traitors stay labelled), so she is not the only unlabelled
  player. The GM opening never names her as a Traitor: she is counted with
  the Faithfuls, so the two lists still cover the roster. The murder tool
  checks the active allowed set first and its errors echo only that set,
  never the alive-Faithful list; a regular Traitor with no allowed set is
  refused with the same text for every ID. Once the power ends (at the
  scheduled night; when she or every regular is gone, checked at each night
  and right after every Round Table or fire banishment; or when the finale
  ends, with `end_reason: game_ended`) the field disappears and she shows in
  the Traitor team and audience views like any Traitor, including on the
  `finale_ended` and `game_ended` records. The same unconstrained-murder
  refusal and empty teammate list apply to an IE recruit while she is in
  `unmet_recruit_ids`.
- `twists.enabled: secret_traitor` cannot be combined with the `duel`,
  `accomplice_trial` or `early_recruit_chooses_murder` recruitment modes
  (cross-field check): their proposer conclaves would show her proposals to
  the regulars.
- Shortlist night: she nominates three distinct living Faithfuls in turn
  (fewer if fewer remain); a missing or illegal nomination falls back to
  highest social influence, then player ID. Each regular Traitor then
  proposes from the shortlist IDs only (no author, no reasoning); most
  proposals wins, then social influence, then player ID. A Shield on the pick
  blocks the murder with no substitute. The record goes into
  `murder_decision_history` (`mode: shortlist`, `shortlist_author_id`,
  `shortlist_ids`); breakfast publishes only the victim.
- Final Round Table reveal: for roster-entry seasons whose
  `banishment.role_reveal_stops_at` is `final_round_table_and_fire`
  (UK S4, IE S2, UK Celebrity S2) or, since P4e,
  `last_banishment_before_endgame` (New Blood), the Round Table banishment that brings the
  living roster to `finale.entry_count` no longer reveals the role
  (`role_revealed: false`, not added to `publicly_revealed_role_ids`). uk_s3
  (Seer-gated entry) is unchanged.

## UK Celebrity S2 duel (P4c)

Source: `uk-celebrity-s02.yaml` (recruitment duel; the rejected pleader is
murdered). Silent details are `inferred` detail claims in the profile.

- `recruitment.modes` contains `duel`. The director schedules it with
  `schedule_recruitment_directive(night=1, mode="duel", target_player_id=a,
  second_target_player_id=b)`. Scheduling and night execution both require
  the ruleset mode, night one, and two distinct living Faithful pleaders (at
  least one living Traitor). Pleaders are stored sorted; the directive ID is
  `recruitment-night-001-duel-<a>-<b>`. No other mode takes a second target.
- Each living Traitor proposes which pleader is murdered (the murder tool,
  limited to the two pleader IDs). Most proposals wins; a tie or no valid
  proposal falls back to highest social influence, then player ID. Pleas are
  not modelled.
- Only the other pleader gets the private offer. Recruit plus murder: the
  rejected pleader is murdered whether the offer is accepted or declined, and
  no other murder happens that night. A missing answer falls back to accept
  (the pleader asked to be recruited). A Shield on the reject blocks the
  murder with no substitute victim.
- The record goes into `murder_decision_history` (`mode: duel`,
  `pleader_ids`, `recruit_target_id`, `selected_target_id`,
  `resolution_status`). Breakfast publishes only the victim; the pleaders,
  the recruit and the choice stay out of contestant and public views.

## Ireland S2 mechanics (P4b)

Source: `ie-s02.yaml`. Where it says nothing about a detail the engine needs,
the engine does the simplest thing, and the profile records that choice as an
`inferred` detail claim (see "Fidelity").

- Night-one recruit picks the murder (`recruitment.modes` contains
  `early_recruit_chooses_murder`). The director schedules it with
  `schedule_recruitment_directive(night=1, mode="early_recruit_chooses_murder",
  target_player_id=...)`. Scheduling and night execution both reject it on
  any other night, or when the active ruleset does not list the mode. This is
  recruit plus murder: the night still has exactly one murder. If the target
  accepts, they become a Traitor. Each living original Traitor then nominates
  one distinct living Faithful, which builds the shortlist (three names with
  three originals). The recruit gets only the shortlist IDs, with no
  proposers or reasoning, and picks the victim. A nomination or choice off
  the legal set falls back to highest social influence, then player ID.
  Shields resolve as for an ordinary murder. The record goes into
  `murder_decision_history` (`shortlist_ids`, `chooser_id`,
  `chooser_choice`). Breakfast publishes only the victim. If the target
  declines, they stay Faithful and the originals murder by ordinary conclave.
  She does not meet the others that night (sourced): while she picks,
  `GameState.unmet_recruit_ids` holds her ID, so `private_knowledge_for`
  lists no teammates and her contestant/traitor-team projection shows only
  herself (`unmet_recruit_ids` in the knowledge snapshot). It is cleared once
  the murder resolves; the originals know her throughout. The profile keeps
  `recruitment.recruit_meets_traitors: immediately` (inferred, for the later
  ultimatum recruits); `after_first_night` stays unexecuted vocabulary.
- Dagger second tie (`banishment.tie_second: dagger_chest`). The first step
  is unchanged: a runoff among the tied players, voted on by everyone else.
  If the runoff is still tied, a recorded SHA-256 draw picks one dagger
  holder from the living players outside the original tie. The holder casts
  one public ballot of type `dagger`, restricted to the still-tied players,
  and that player is banished. An invalid dagger ballot gets the standard
  eligible fallback. The draw goes into `resolution.draw`, `resolution_type`
  is `dagger_chest_holder_decides`, and `random_resolution` stays false
  (nobody is banished by chance). If every living player is in the original
  tie there is no holder: the recorded draw among the still-tied players
  decides (`resolution_type: deterministic_recorded_random_draw`,
  `random_resolution: true`, `dagger_holder_pool: []`), as under
  `random_among_tied`. Fire ties keep the terminal pack's runoff-then-draw. The cross-field check accepts `random_among_tied` or
  `dagger_chest` with the `uk_s3_vote_or_end` pack.

## Discovery and projection

`list_rulesets(search_paths=())` returns every well-formed profile, sorted by
id: `[{id, title, territory, series, edition, fidelity, status, reasons}]`.
`fidelity` is the computed label. `status` is `runnable` (it loads; `reasons`
is empty) or `unrunnable`: the profile is otherwise valid but uses registered
`unsupported` values, and `reasons` lists every `unsupported value ...`
message. Unrunnable profiles still fail closed at every load entry point; they
are listed so they are never silently dropped. Malformed files (unknown
values, bad structure, bad provenance) are left out.

The public world projection (`/api/sessions/{id}/projection/world`) carries
additive fields from `ActiveRuleset.world_projection_fields()`: `ruleset_id`,
`ruleset_title`, `ruleset_currency`, `ruleset_fidelity` (the label only; the
gap list is not exposed) and `ruleset_prize_beneficiary` (`personal` or
`charity`). See `API-CONTRACT.md` and
`traitorsim-ui/frontend/src/types/projection.ts`.

## Formats

`schema_version: 1` is the frozen legacy `uk_s3` contract. It is still
validated by its own v1 checks, then adapted to a v2 profile
(`adapt_uk_s3_v1`) and validated again by the generic registry and the
`uk_s3` profile assertions. `load_ruleset("uk_s3")` keeps returning the v1
shape, so existing callers are unchanged. `to_profile(contract)` returns the v2
view of either format.

`schema_version: 2` is the format for new profiles:

```json
{
  "schema_version": 2,
  "identity": {
    "id": "uk_s4", "version": "1.0.0", "territory": "UK", "series": 4,
    "edition": "civilian", "title": "The Traitors UK Series 4"
  },
  "mechanics": { "roster": {...}, "prize": {...}, "...": {...} },
  "provenance": [
    {"claim": "finale.end_vote", "value": "unanimous",
     "source_url": "https://...", "confidence": "official", "note": "optional"}
  ],
  "omitted": [
    {"mechanic": "murder.variants:death_match", "source_url": "https://...",
     "confidence": "fan-wiki", "note": "optional"}
  ],
  "fidelity_policy": {"accept_fan_wiki": false}
}
```

- `identity.id`: lower snake case, and it must match the file name.
  `version` is semver. `territory` is an upper-case code. `series` is a
  positive integer. `edition` is one of `civilian`, `celebrity` or `spinoff`.
- `mechanics`: must contain every registered primitive and nothing else.
  Each primitive must contain every required parameter and nothing
  unregistered. A disabled `dagger`, `seer` or `recruitment` declares only
  `enabled`.
- Cross-field checks: traitors are fewer than the roster size, prize
  minimum <= ceiling, shield holders <= roster size, finale terminal_at <
  entry_count < roster size (the game starts above the fire). The terminal
  policy pack must be admitted and validated, and must agree with
  `finale.entry_count`, `finale.role_reveal` and `banishment.tie_second`.
  `early_traitor_depletion.sole_traitor` must match whether the ultimatum
  mode is enabled. `banishment.override: pardon` needs a disabled Seer
  (roster-driven fire entry); the Seer-gated sequence is not modelled with
  it. `recruitment.enabled: false` is unsupported until
  `early_traitor_depletion.sole_traitor: no_replacement` executes.
- `provenance`: a non-empty list. Each claim names `primitive.param`
  (or `identity.*`, or free text for non-parameter claims). If it carries
  `value`, the value must equal the profile's value. `confidence` is one of
  `official`, `press`, `fan-wiki`, `inferred`, `unknown`. Wikipedia counts
  as `fan-wiki`, following the research pack.
- `omitted`: real season mechanics that this profile does not execute, such as
  a death-match murder.

Bundled package profiles always win over `search_paths`, so a fixture directory
cannot shadow `uk_s3`. Ruleset ids are regex-checked before any file
lookup, which keeps path traversal out.

## Primitive registry

Values are either supported (the current engine executes them) or
unsupported (registered vocabulary from
`traitorsim-research/season-rules-2026-11/mechanics-catalogue.md` that the
engine cannot execute yet). Validation rejects anything outside the vocabulary
with `unknown value ...` straight away. Unsupported values are collected: the
rest of the profile (identity, provenance, omitted, fidelity policy) is still
validated, then load fails with `UnrunnableRulesetError` (a `RulesetError`)
whose message and `reasons` list every `unsupported value ...`. Cross-field
checks and profile assertions run only on profiles with no unsupported values.
Both checks run at load time, before any provider or agent is created.

The table below is generated by `registry_markdown_table()`.
`tests/test_ruleset_profiles_v2.py` asserts that it matches the code exactly.

| Parameter | Supported (engine executes) | Unsupported (vocabulary only) |
| --- | --- | --- |
| `roster.size` | integer >= 4 | - |
| `roster.initial_traitors` | integer >= 1 | - |
| `roster.late_arrivals` | none, resolved_before_active_roster | fake_start_reentry, intruder_mid_round_table, intruder_mission, exile_swap |
| `roster.traitor_count_disclosed` | false | true |
| `prize.currency` | GBP, EUR, USD, AUD, NZD, CAD | silver_bars |
| `prize.minimum` | number >= 0 | - |
| `prize.ceiling` | number >= 0 | - |
| `prize.beneficiary` | personal, charity | - |
| `prize.adjustments` | list of: traitor_banish_bonus (empty allowed) | traitor_secret_mission, optional_banishment_night, bribe_to_leave, personal_take_offer, shield_purchase, shield_bid, train_forfeit |
| `prize.traitor_banish_bonus` | number >= 0 | - |
| `shield.enabled` | true, false | - |
| `shield.source` | mission | armoury, challenge, vote, purchase, traitors_gift, volunteer_bid |
| `shield.protects` | murder_only | murder_and_next_banishment |
| `shield.duration` | designated_murder_cycle | next_murder_and_next_banishment |
| `shield.visibility` | per_grant | - |
| `shield.transferable` | false | must_pass, may_gift |
| `shield.failed_murder` | no_elimination | - |
| `shield.max_holders` | integer >= 0 | - |
| `shield.special` | none | sacrifice_banks_money, nobody_takes_one_blocks_murder, wrong_action_buys_shield |
| `dagger.enabled` | false | true |
| `dagger.source` | - | armoury, mission_choice, traitors_gift, tie_break_draw, stolen_card |
| `dagger.window` | - | next_banishment, any_of_next_n_round_tables |
| `dagger.vote_multiplier` | - | 2 |
| `dagger.usable_in_finale` | - | false, true |
| `dagger.visibility` | - | secret, public, traitors_chose_holder |
| `dagger.instead_of` | - | none, shield |
| `seer.enabled` | true, false | - |
| `seer.source` | mission_biggest_personal_bank | - |
| `seer.timing` | after_banishment_before_final_round_table | after_round_table_mid_game |
| `seer.uses` | 1 | - |
| `seer.reveal` | private_true_role_to_seer | public_role_reveal |
| `seer.seer_revealed_to_target` | false | true |
| `seer.post_reveal_murder` | none_final_sequence | continues |
| `recruitment.enabled` | true | false |
| `recruitment.trigger` | director_triggered | automatic_after_traitor_banished, night_one, two_traitors_remain, production_trial |
| `recruitment.modes` | list of: standard_offer, sole_traitor_ultimatum, early_recruit_chooses_murder, duel, accomplice_trial (empty allowed) | blackmail, cloak_one_of_two, midnight_plea |
| `recruitment.standard_refusal` | remains_faithful_no_murder | remains_faithful_plus_murder |
| `recruitment.standard_replaces_murder` | true | false |
| `recruitment.ultimatum_refusal` | immediate_murder | - |
| `recruitment.ultimatum_accept_night` | pair_may_murder_another_immediately | no_further_murder |
| `recruitment.role_transition` | on_acceptance | - |
| `recruitment.recruit_meets_traitors` | immediately | after_first_night |
| `murder.mode` | conclave, shortlist | plain_sight, face_to_face, death_match, blocked |
| `murder.variants` | list of: - (empty allowed) | kiss_of_death, poisoned_chalice, poisoned_apple, death_match, on_trial_shortlist, death_row, blocked_by_mission, sacrifice_chain, death_parade, cursed_object, condemnation, family_tree_cage |
| `murder.reveal_delay` | breakfast | end_of_mission, end_of_wake, immediate |
| `murder.pool` | alive_faithful, shortlist_only | - |
| `murder.traitors_know_teammates` | true | false |
| `banishment.vote` | private_then_sequential_reveal | public_show_of_hands |
| `banishment.tie_first` | runoff_tied_only | - |
| `banishment.tie_second` | random_among_tied, dagger_chest | revote_tied_immune, pleas_then_revote, unknown |
| `banishment.role_reveal` | revealed_until_stop_point | - |
| `banishment.role_reveal_stops_at` | final_round_table_and_fire, last_banishment_before_endgame | never, finale_banishments, final_day, fire_only, banishment_to_four |
| `banishment.override` | none, pardon | - |
| `early_traitor_depletion.sole_traitor` | director_ultimatum_available | automatic_ultimatum, no_replacement |
| `early_traitor_depletion.all_traitors_gone` | continue_without_murder | faithful_win_immediately, replacement_traitor_appointed |
| `early_traitor_depletion.majority_autowin` | false | true |
| `finale.entry_count` | 3, 4, 5 | 2, 3_or_4 |
| `finale.entry_murder` | false | true |
| `finale.mechanism` | vote_to_end | no_end_vote_any_traitor_wins |
| `finale.end_vote` | unanimous | majority |
| `finale.continue_aggregation` | any_banish_again | - |
| `finale.terminal_at` | 2 | 1, 3 |
| `finale.banish_vote` | private_then_sequential_reveal | public_pouches_only |
| `finale.role_reveal` | false | true |
| `finale.prize_split` | traitors_split_equally_else_faithful_split_equally | runner_up_takes, forfeited |
| `finale.dilemma` | none | share_steal, verraad_trouw |
| `finale.terminal_policy_pack` | uk_s3_vote_or_end | us_s2_vote_or_end, au_s2_three_player_dilemma |
| `lifecycle.phase_graph_policy` | uk_s3_lifecycle | - |
| `lifecycle.day_1_round_table` | false | true |
| `missions.shared_prize_building` | true | false |
| `missions.role_conditioned_sabotage` | false | true |
| `twists.enabled` | list of: secret_traitor (empty allowed) | fake_start, intruder, role_choice, pardon, questioning, gag, advisory_panel, known_traitor_count, secret_relationship_mechanic, optional_banishment_night |

Franchise finale default (UK S4 E12, broadcast-verified): a unanimous End vote,
or two players left, ends the game. Any surviving Traitor(s) take the pot and
split it equally. If only Faithfuls remain, they split it equally
(`finale.prize_split = traitors_split_equally_else_faithful_split_equally`).
The Australian Share/Steal and Netherlands S1-S2 Verraad/Trouw dilemmas are
overrides, registered as unsupported `finale.dilemma` values. The admitted
`au_s2_three_player_dilemma` and `us_s2_vote_or_end` terminal packs exist in
`terminal_policies.py`, but the engine finale only runs `uk_s3_vote_or_end`,
so they are unsupported here.

## Fidelity

`load_profile(id)["fidelity"]` (or `ruleset_fidelity(contract)`) returns:

```
{"label": "faithful" | "approximate", "accept_fan_wiki": bool,
 "rules": [param, ...], "gaps": [{"parameter": ..., "reason": ...}, ...]}
```

- Executed parameters are every parameter present in `mechanics`. A disabled
  primitive executes only `enabled`.
- A parameter is a sourced rule if its best claim is `official` or
  `press`. A `fan-wiki` claim counts only when
  `fidelity_policy.accept_fan_wiki` is true.
- `inferred` and `unknown` claims never count as rules. Each one is a gap
  (`confidence inferred` or `confidence unknown`). Unsourced parameters are
  gaps (`unsourced`).
- A detail claim `primitive.param:detail` describes one detail of an
  executed parameter, usually a choice the sources do not cover. Its parent
  must be a registered parameter, and it carries no `value`. A detail claim
  is never a rule. When its confidence is not accepted, it is a gap of its
  own (`confidence inferred`), even though the parent parameter is a sourced
  rule.
- Each `omitted` entry with confidence other than `unknown` is a gap
  (`season mechanic not modelled`).
- An executed parameter whose value is `unsupported` is always a gap
  (`unsupported by engine`), however well it is sourced. This only arises for
  unrunnable profiles, whose fidelity `list_rulesets()` still reports.
- The label is `faithful` only when there are no gaps, and `approximate`
  otherwise.

Because every executed value must already be supported to load at all, a
loadable profile always meets the supported-mechanic condition.

`uk_s3` is currently `approximate`. It accepts fan-wiki, but some parameters
are only inferred (prize minimum, shield duration, the project phase graph and
terminal pack). The BBC does not say what happens to a murder blocked by a
shield (`unknown`), and the research pack marks the absent dilemma
(`finale.dilemma`) `unknown`. Train forfeit, returnee shield pass, statue-blocked murder
and death match are recorded in `omitted`.

## Profile-level assertions

Season invariants are not global rules. They live in
`ruleset_profiles.PROFILE_ASSERTIONS`, keyed by profile id. `uk_s3` asserts UK
civilian series 3, 22 players and 3 Traitors, GBP, a 120000 ceiling and the
`uk_s3_vote_or_end` pack. The same values are legal under another id.

## Adding a season profile

1. Read the season file in `traitorsim-research/season-rules-2026-11/`.
2. Copy `tests/fixtures/rulesets/minimal_alt.json` to
   `src/traitorsim/rulesets/<id>.json` and set `identity`.
3. Fill every primitive. If the season uses a value the registry marks
   unsupported, the profile will not load. If that mechanic is core to the
   season, keep the real value: the profile ships as `unrunnable` and its
   reasons appear in `list_rulesets()`. Otherwise record it in `omitted`. To
   make it runnable, implement the mechanic in the engine with tests first,
   then move the value to `supported` in `ruleset_primitives.py` and
   regenerate the table in this doc. Record the decision in
   `docs/season-coverage.md`.
4. Add one provenance claim per parameter, using the research pack's
   confidence. Never promote Wikipedia or Fandom to `official`. Record season
   mechanics you are not modelling in `omitted`.
5. Add season invariants to `PROFILE_ASSERTIONS` if the profile should pin
   them.
6. Add tests: it loads, its fidelity label and gaps are what you expect,
   `GameConfig.from_ruleset("<id>")` derives the roster, and it appears in
   `list_rulesets()`.
