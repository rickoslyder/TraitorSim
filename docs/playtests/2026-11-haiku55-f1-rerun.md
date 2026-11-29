# TraitorSim: five Haiku 5.5 games on the F1 build

Compared with the seven games reviewed in `2026-11-haiku55-review.md`. Same method: Python over `events.jsonl`, `host_world_snapshot.v2.json` and `host_audit.json`. Vote accuracy counts Faithful ballots cast while a Traitor was alive, against snapshot roles. Random baseline: 10–21%.

F1 build: `2d5fbc0` plus the test-only fix `86fae69`. Ran 2026-11-29, Ireland S2, UK S4, UK Celebrity S2, US S5 New Blood, UK S3, in that order. All five finished clean (`rc=0`), 4,076 player calls, 0 errors, all on `claude-haiku-5-5`. Spend $18.11 against the $40 cap ($8 per game): GM $6.34, players $11.77.

Sessions: `game_20261129_070202`, `075250`, `085156`, `093359`, `102004`.

## What changed

- **Winners flipped.** Faithful won all seven before. Traitors won all five after, at pots of $38,769–$48,183.
- **Recruitment now works.** Before: every offer refused (2 recorded, plus the review's finding across the rest). After: 5 of 9 offers accepted — 3 standard, 2 sole-traitor ultimatums. Both ultimatums were accepted, and the recorded reasoning is the new framing: "Refusing means certain murder tonight and zero winnings. Accepting keeps me in the game with a real share of the fund." The four refusals were the modes with no death cost: early recruit, duel, accomplice trial, and one standard offer.
- **Pardon reasoning is now auditable.** US S5's holder declined and said why: no clear evidence the banished player was a wronged Faithful, and the reveal itself is information. The pre-F1 pardon record stored no reasoning.
- **Leaks are gone.** Suspicion scores and statement IDs appeared in three of the seven earlier games. Zero hits in any of the five, including numeric statement references.
- **The stock phrases collapsed.** "Fair challenge" / "I'll own it" opened 8–19 statements per game before and 0 after. "and you still haven't" fell from 13–25 uses per game to 3–9. "what you actually saw" is no longer a top phrase in four of the five.
- **Players use the murders.** Murder mentions in Round Table speech went from 0–1 per game to 15–32.
- **Speaking order is no longer fixed.** Before, `player_00` opened 25 of 78 days. After, the opener is spread across 17 different players and `player_00` opened once. Opener banishments fell from 24 of 93 to 7 of 56, and opener Traitor banishments from 10 of 19 to 1 of 11.
- **Names no longer clash inside a game.** No repeated first name or surname in any of the five casts (110 players). Names still repeat across games — Marcus Thorne in 4 of 5 — which the fix never claimed to stop.

## What did not change, or went the wrong way

- **Vote accuracy got worse, not better.** 21–47% before, 0–28% after: Ireland S2 8/91, UK S4 19/69, Celebrity 3/88, US S5 0/96, UK S3 23/81. Day 2 was 0% in all five. In two games, Celebrity and US S5, no original Traitor was ever banished.
- **Traitors still vote as a bloc.** Identical Traitor ballots on 27 of 45 days with two or more Traitors alive, against 21 of 32 before. The private guidance did not move this.
- **Speech is still templated**, just on a new skeleton: "you were the only one", "what did you actually", "I'd like to hear", "in your own words".
- **The end-or-banish finale decision has never been a player decision.** Every finale decision in all twelve games, 94 of 94, is the engine fallback "No valid decision was submitted; the deterministic fallback is banish." The finale banishment ballots are real player text, 46 of 46 in the rerun. So every finale banishes until the minimum roster, and the winner is whoever holds the majority at that point. That is why a Traitor pair or trio reaching the fire wins automatically, and it predates F1.

## Why the Traitors won all five

Recruitment is the change that did it. Accepted offers replaced banished Traitors in Ireland S2, UK S4 and UK S3, and in UK S3 both endgame survivors were recruits. The other two wins needed no recruitment: the original Traitors were never identified. Low vote accuracy plus the finale fallback means a Traitor who reaches the fire cannot be voted out by choice.

## Verdict

F1 did what it was built to do. The refusals, the leaks, the ID-ordered opener, the stock phrases and the name clashes are fixed, and the fixes show up in every game rather than in one. It did not make Haiku a better detective, and the untouched finale fallback now decides games that the recruitment fix has made competitive. That is the next fix, not another prompt pass.

Not done: the Sonnet 5.5 game. Not approved.
