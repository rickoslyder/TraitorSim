# TraitorSim: review of seven Haiku 5.5 games

Method: Python over events.jsonl, host_world_snapshot.v2.json and host_audit.json. Vote accuracy counts Faithful ballots cast while a Traitor was alive. Random baseline: 10–21%.

## Cross-game findings
- Traitors were all gone by day 7–11 in every game. Play then ran 2–6 more days of Faithful banishing Faithful.
- Vote accuracy was 21–47% overall, about 2–3x random. Day 2 was 0–17% everywhere. Accuracy spikes on single pile-on days (17/17, 13/13, 15/15).
- Evidence was thin.
  - 24–50% of Faithful accusations cite a vote or banishment; 31–58% use vibe or "no proof" language.
  - Murders are almost never used as evidence (0–1 mentions per game).
  - The signal that worked was "you accused on a vibe". Most banished Traitors had opened on a persona gimmick (Mercury, "babes", "gut feeling").
- Speaking order is biased. `_run_public_deliberation_async` (core/game_engine_async.py:1620) sorts speakers by player_id, so the first speaker must accuse into an empty transcript.
  - 10 of 19 Traitor banishments fell on that day's opener, against 23 of 79 for all banishments.
  - In both D1 games, player_01 Traitors opened day 7 and were banished that day.
- Traitor play was competent but generic.
  - Their lies reuse the Faithful frame: "you admitted no proof, name one concrete thing".
  - They bloc-voted the same target repeatedly (081713 days 4–7; 011951 days 2–4). No Faithful noticed.
  - One bussing: 072949 day 4, two Traitors joined an already-unanimous vote on Robin Hartley.
- Transcripts feel templated.
  - "and you still haven't" is a top 4-gram in all seven games (13–25 uses each).
  - 64–78% of defences open with "Fair challenge" or "I'll own it".
  - Persona voice is a tic on one shared sentence skeleton.
  - 44 of 77 names repeat across games; 064310 has three Gemmas. Surname overlap fed accusations in 094645 and 011951.
- Leaks:
  - No Faithful hidden-information leak found ("shield" hits were the ordinary word "shielding").
  - No Traitor referenced the turret in public.
  - Self-incrimination: Eilidh's public vote explanation, "I'm voting with the majority to avoid drawing suspicion onto myself." She was banished the next day, 13/15.
  - Meta leak: players say tool suspicion scores ("holding my suspicion at 0.55") and statement IDs ("your line at 003") aloud, in 085757, 094645 and 011951.

## Recruitment refusals: mostly prompt framing, partly disposition
- `decide_recruitment_async` (agents/player_agent_sdk.py:731) passes only the directive_id, mode string and "a boolean decision". No mode meaning, stakes, or what accepting wins.
- `_get_system_prompt` (:337) fixes the Faithful goal as "identify and banish all Traitors to win the prize pot", so accepting contradicts the only stated goal.
- The reasoning echoes it: "My goal is to help banish the Traitors, not join them" (NB ultimatum); "not enough to switch sides on an offer I can't verify" (NB accomplice).
- The only stakes text is one season-brief line (world/mechanics_prose.py:164): "Refusing an ultimatum means immediate murder." Nothing says a recruit can win the pot.
- Disposition plays a part: uk_s3's "I'd rather go out honest than wake up as someone I can't live with" moralises its way into certain death.
- The engine assumes acceptance: the technical fallback accepts (core/game_engine_async.py:2515), as does agents/agent_service.py:420.
- Pardon: Rae declined to save Darren Willetts (Faithful). pardon_record stores no reasoning, so it can't be audited.

## Why the Faithful won all seven
- Traitor play: generic deflection, bloc votes, vibe openers that got punished.
- Votes: modest accuracy, but pile-ons turn one slip into a near-unanimous banishment.
- Recruitment: every offer refused, so Traitor numbers never recovered.
- Engine: ID-ordered speaking exposes low-ID Traitors.

## Per-game examples
- 064310 ie_s2. Traitors: Charlie Whitmore, Gemma Ashworth-Clarke, Gemma Whitworth.
  - Best: Charlie, "Give us specifics, or we should weigh your accusation as lightly as you weighed yours."
  - Worst: Gemma W., "Explain yourself, babe, not me."
- 072949 uk_s4. Traitors: Robin Hartley, Donna Priestley, Alex Okonkwo-Davies, Aisha Okonkwo.
  - Worst: Alex, "Mercury's in retrograde, but so is your talking."
  - Best: Morgan (Faithful), "A diagnosis without signs is a guess."
- 081713 uk_celebrity_s2. Traitors: Gemma Hartley, Fiona Drummond-Hartley.
  - Worst: Gemma, "my gut's usually wrong but never boring."
  - Faithful accuracy 0% on days 2–5.
- 085757 us_s5_nb, pre-D1. Traitors: Sam Okonkwo, Gemma Okonkwo.
  - Best deflection: Gemma O., "five people are echoing you. Name one thing you've actually observed."
  - Worst: the 18-line "shielding claim" chorus on day 3.
- 094645 uk_s3, pre-D1, crashed day 14. Traitors: Jordan Whitworth, Marcus Thorne, Sasha Pemberton-Clarke.
  - Best evidence, but a meta leak: Fiona, "your line at 003 came before Ryan's at 004."
  - Sasha survived 6 days at 0% Faithful accuracy.
- 003948 uk_s3, D1. Traitors: Sam Okonkwo, Eilidh Murchison, Rowan McAllister.
  - Worst: Eilidh, "avoid drawing suspicion onto myself."
  - Also weak: Rowan, "I just got a feeling in my chest."
- 011951 us_s5_nb, D1. Traitors: Rowan Findlay, Karen Whitmore.
  - Worst: Rowan, "Mercury's in a mood, and I don't trust it."
  - Best: Rae, "you haven't explained how you knew his surname connection."

## Overall verdict
- Haiku 5.5 is a reliable, rule-following player: clean tool use, no hidden-information leaks.
- It is a weak social-deduction player: templated speech, little use of murders or vote patterns, one-note Traitors, a bias toward "honest" refusals. Fine for regression runs; not credible as drama.

## Top 3 fixes, ranked by impact
1. Recruitment and pardon framing.
   - In `decide_recruitment_async` (agents/player_agent_sdk.py:731) and `_get_system_prompt` (:337): explain each mode, the cost of refusing, that a recruit plays for the Traitor win and pot; frame the goal as "win the money".
   - Store pardon reasoning in pardon_record (core/game_engine_async.py ~1600).
2. Deliberation structure.
   - Randomise or rotate speaking order in `_run_public_deliberation_async` (core/game_engine_async.py:1620).
   - Give speakers a summary of earlier days: murder victims, vote graph, prior statements.
   - Forbid suspicion numbers and statement IDs in `make_public_roundtable_statement_async` (agents/player_agent_sdk.py ~945).
3. Traitor guidance and variety.
   - Traitor-specific guidance: vary votes from teammates, bus doomed teammates, don't open on vibes.
   - Filter self-incriminating phrasing from public vote explanations.
   - De-duplicate names and surnames at casting (data/personas/library/personas.json).
   - Add an anti-repetition hint of phrases used that day.
