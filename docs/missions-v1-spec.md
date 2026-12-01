# Missions v1 — player-decided missions (spec)

Evidence: `~/evidence/traitorsim/missions-2026-12/SURVEY.md` (TraitorBase 121 eps,
fan-wiki mechanics + 54 coded UK missions, 255 English SRTs, 264 Reddit posts).
No subtitle text is reproduced here.

## Problem
Today a mission is a dice roll (intellect x random). No agent decides anything, nothing
is written to the event log, and only batch-2's summary line reaches the Round Table.
On the show, missions matter socially through *choices made in public* and *shield
information*, not through money or skill.

## Calibration targets (from the survey)
- Mission outcome: almost always "succeeded" (94/97); banked share median ~0.83,
  IQR 0.60-1.00, rising late season (median 1.0). Zero-bank is rare (~3%).
- Shields: ~0.5 episodes in 1 have none; typical 1 shield, rare mass-shield days.
- Round Table: mission/shield references in ~85% of RTs but only ~3% of lines;
  mostly shield-knowledge and vibes ("hung at the back", "brilliant at missions").
  Sabotage accusations occur but are usually wrong.
- Turret: ~half of murder-planning scenes reference shields (avoid / test a shield,
  "who knows who has it"); mission money almost never.

## Scope v1
1. **Mission decision step** (new, between dice resolution and day-record):
   each mission template declares 0-2 *public choices* drawn from:
   - `pick_participants` — group nominates who goes in / who sits out (vote or
     volunteer); sitting out removes earning + shield eligibility.
   - `shield_vs_money` — individual (or team) choice to take a shield at a pot cost.
   - `award_shield` — group or winning team chooses who receives the shield.
   - `give_shield` — shield holder may secretly pass it to another player.
   Players answer through a single structured tool call each (short reason, <=20
   words, stored publicly only where the choice was public on the show).
2. **Shield secrecy choice**: shield winner chooses `reveal` / `hide` at the next
   breakfast/chat. Track who-knew sets (`shield_knowers`) from witnesses
   (same team / present) + reveals.
3. **Murder deduction hook**: if a shielded player is targeted (blocked murder),
   breakfast record includes it; players get the public fact plus their private
   knowledge ("you were one of N who knew").
4. **Turret hook**: traitors see the shields they *know about* (own witnessing) and
   a "strong mission performer" flag; prompt keeps it a factor, not a rule.
5. **Mission behaviour as weak evidence**: public day record gets 1-2 observable
   cues per mission (top/bottom performer, who sat out, who took the shield, who
   chose money over shield). RT prompt frames these as weak, vibe-level evidence.
6. **Events**: `MISSION_COMPLETE` (template, banked, max, participants, public
   choices) and `SHIELD_DECISION` (public/private split) into `events.jsonl`,
   replay, producer and `events.ts`.
7. **Pot model recalibration**: draw banked share from the observed distribution
   (late-season uplift), keep performance scores for who-did-well flags.

Out of v1: traitor-only secret missions, murder-cancel missions, dagger/Seer
redesign (existing paths kept), mass-shield templates.

## Gate (added to show_calibration_gate)
- banked share median in [0.70, 0.95]; zero-bank rate < 10%
- RTs with >=1 mission/shield reference >= 60%; mission/shield share of RT
  statements in [1%, 8%]
- turret prompts that cite a known shield >= 30% of turrets where one exists
- no role leak: public mission record contains no private shield/role facts

## Tests
Unit: choice tool validation, knower-set propagation, secret give, blocked-murder
record, event schema. Integration: one seeded 5-day game asserting events exist
and RT tool_context carries mission facts only from public/witnessed sources.
