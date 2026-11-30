# Show-spirit calibration — votes, not outcomes

2026-11-29. Richard asked to calibrate TraitorSim against real voting records and full-season subtitles, plus viewer commentary, so the sim captures the spirit of the show rather than replicating results. Nothing pushed. No new game. No VEL production pass.

Confidence: TraitorBase figures are fan-compiled. Their own pages say some counted seasons were imported and not yet checked against the broadcast. Ballot grids for the five seasons below were parsed here from the public HTML (roles stay spoiler-gated, so per-ballot role accuracy is not computed). Reddit is fan-tier, pulled from the Arctic Shift archive after reddit.com returned 403. Not outcome-checked.

## What the round table actually does

Parsed from TraitorBase season pages, ordinary ballots only, rounds with at least 3 votes. "Leading share" is the most-named person's votes divided by ballots that round, summed across rounds.

- UK S2: 13 rounds, 148 ballots, leading share 66%, unanimous 2/13, split under 50% 2/13
- UK S3: 13 rounds, 154 ballots, 57%, unanimous 3/13, split 4/13
- UK S4: 13 rounds, 138 ballots, 60%, unanimous 1/13, split 2/13
- UK Celebrity S2: 12 rounds, 128 ballots, 74%, unanimous 2/12, split 1/12
- US S1: 11 rounds, 120 ballots, 70%, unanimous 3/11, split 1/11

Together: 62 rounds, 688 ballots, leading name takes 65%. Unanimous votes are mostly the finale. A genuinely split table (leader under half) is 10 of 62.

TraitorBase's own 11-season count, different filter (clear plurality only): 63% of 1,386 ballots went with the room. UK S2 67%, S3 55%, S4 58%, Celebrity S2 72%, "US S1" (actually US S5, see below) 64%. Same shape as the parse above.

The room is right well under half the time. TraitorBase's Turing-points page, UK series, 66 round tables: the player the real votes removed was a Traitor about 35% of the time. A random pick would be about 24%. Their clue-score method would have been about 46%, and they say that gap could still be luck.

Source pages: https://traitorbase.com/uk/season-2 (and season-3, season-4, celebrity-season-2, us/season-1), https://traitorbase.com/stats/crowd, https://traitorbase.com/theories/turing-points, https://traitorbase.com/methodology

Raw grids: `/home/hermes/evidence/traitorsim/calibration-2026-11/votes.json`

## Where the F1 games match, and where they don't

F1 Haiku games (write-up `7c798f4`): identical teammate ballots on 27 of 45 days. That herd is the show. Do not "fix" bloc voting out of the sim.

The miss is that the herd never catches anyone. Faithful ballots named a living Traitor 9%, 28%, 3%, 0%, 28% across the five games. In two games no original Traitor was ever banished. On the show the herd is often wrong. It is not structurally blind. Those two rates are not the same metric (per ballot vs per banishment) and must not be subtracted from each other. The direction is the claim.

Three further patterns, all TraitorBase, none of them in the engine:

- Early burn votes. A burn vote names someone nobody else named. In the first 3 round tables of 6 UK seasons, 26% of Traitor ballots were burns (15 of 58) against 14% of Faithful ballots (38 of 272). After that, both sides are 14%. Weak tell, small sample. https://traitorbase.com/theories/burn-votes
- Pile-on, the night a Traitor is banished. Traitors join for the first time 85% (28 of 33) against Faithfuls 56% (99 of 176). Staying out is 2.9× likelier from a Faithful (9% vs 30%). Supported on their test, same direction with any one series removed. https://traitorbase.com/theories/turing-points
- Recruits do not survive. 1 of 16 recruits won, and 1 of 16 reached the end at all, across 11 completed seasons. They could not split seduction vs ultimatum. F1 accepted 5 of 9 offers, including both death-penalty ultimatums, and those recruits helped Traitor wins. The ultimatum accept is rational under our rules. The spirit gap is that a recruited Traitor on the show is usually already dead. https://traitorbase.com/stats/recruitment-outcomes
- Runner-up curse. Whoever came second is banished at the next round table 33% of the time (19 of 58) against 13% for a comparable player, 2.5×. https://traitorbase.com/stats/runner-up-curse

## Viewer notes (Arctic Shift, fan-tier)

reddit.com and old.reddit.com both 403'd. Arctic Shift (`arctic-shift.photon-reddit.com`) returned the threads. These are seeds, not rules.

- r/TheTraitors `1oudaip` (313 pts). Unverified claim over 11 seasons (UK 1–3 + celeb, US 1–3, AU 1–2, NZ 1–2): when a Faithful is banished, 4% of Traitor votes were against fellow Traitors; when a Traitor is banished, at least one Traitor voted for them 93% of the time; in 9 of 11 seasons the first fellow-Traitor vote was on a night a Traitor went; first round table, at least one Traitor voted with the majority in 11 of 11, and 85% of Traitors did. Commenters immediately said a Traitor should throw early votes at fellow Traitors to break the tell (`1osqbw4` makes the same UK-only claim, and notes Harry/Paul voting Ash while Brian went anyway).
- r/TheTraitorsUK `1qg2vz6` (275 pts, 173 comments). Top comment, 258 pts: production-meta talk (casting mix, cameras, who would be good television) is common in the castle and edited out. Past contestants have said so. UK S3 had an all-women Traitor trio, so "won't be all one gender" is not a rule.
- r/TheTraitorsUK `1xzdgrr`. Faithful game as viewers describe it: quiet early, a little heat rather than none (the too-Faithful get murdered), short calm defences, alliances matter as much as catches, don't volunteer for special roles, befriend a suspect instead of accusing them.
- r/TheTraitors `1y5eabl`. Every reaction is read as guilt. Long rational defences do not work. "What would actually change your mind?" is almost never asked. "I hope I'm wrong" is a stock line viewers hate.
- r/TheTraitors `1xb5fxi`. Hidden alliances and "keep a Traitor you can read rather than banish them and face a recruit" may explain votes that look senseless. Commenters say the edit cuts the bloc.
- r/TheTraitors `1xmr3mf` (236 pts). Early mutual throwaway votes would both create useful suspicion and launder the voter when the partner eventually goes. Several series have someone who was hot early and then became "already cleared."
- r/TheTraitors `1xhjr4j` (378 pts). Celebrity seasons gush while banishing ("you're iconic, I'm sorry"). Texture, not a mechanic.
- r/TheTraitors `1osqbw4` comments. Players cannot hold 20 votes in their heads at the table. Alexander (UK S3) and Charlotte Church took notes back in the room. Our players have perfect vote memory. That is un-show-like.

## VEL seeds (do not run until a specific pass is approved)

Ask a later observation pass to look for these, which a generic "what happened" pass will skip:

1. First-round-table seating: are the original Traitors spaced, or sat together?
2. Breakfast order the morning after a banishment, and who walks in last with the banished Traitor.
3. Castle talk about cameras, producers, demographics, "you'd be good TV" — and whether the edit cuts away.
4. Note-taking or vote-reconstruction the next morning, including asking someone else how they voted.
5. The night a Traitor is banished: who is voting them for the first time, and who had voted them before.
6. Lone early votes with thin reasoning, versus the same person leading a pile-on later.
7. Pairs who never vote each other across a whole season (the hidden alliance the edit skips).
8. Defence length. Short and calm, or a speech. Does the table move on, or dig in?
9. The runner-up from last night: do they become the next target, and do the Traitors leave them alive overnight?
10. Celebrity-only: apology and praise in the same breath as the vote.

## Subtitles

Complete: 255 of 255 aired English-language episodes, one English SRT each, in `/home/hermes/evidence/traitorsim/calibration-2026-11/subs/` (UK S1–S4, US S1–S5, Celebrity S1–S2, Ireland S1–S2, Canada S1–S4, Australia S1–S3, NZ S1–S3). UK S5 and US S6 have not aired. Per-file source, release and track are in `subs-manifest.json`.

Sources: OpenSubtitles via the Stremio addon (156); SubtitleCat original uploads, English-checked (48); English subtitle tracks demuxed from debrid streams with ffmpeg (51), with no video stored. Fan uploads and release-embedded tracks, not broadcaster exports.

Checks: no exact or near-duplicate files. Every file's recurring names matched its own season's cast. Two wrong-country files were caught and removed during collection (an AU S1 e11 offered as US, an AU S1 e12 offered as UK). Six Canada S1/S4 files use rolling word-by-word captions and need collapsing before any line count. Four files are thin (under 700 cues).

## Speech length against the vote grids

Each TraitorBase ballot round was matched to its episode's subtitles. The vote reveal is the stretch from the host's "time for talk is over" / "write down the name" to "you have received the most votes". A round counts as aligned only if at least 60% of its ballot targets are named in that stretch. 45 of 66 rounds pass. The other 21 are finales, double banishments and episodes where the host lines were cut or worded differently. Per-round results: `/home/hermes/evidence/traitorsim/calibration-2026-11/subs-vote-alignment.json`.

TraitorBase's `us/season-1` grid is the US S5 cast (Madeline, Arisa, Sherry, Tomica, Victor), not US S1. It matched 13 of 34 voter and target names in the US S5 subtitles and at most 3 in US S1–S4. The "US S1" figures earlier in this doc are US S5.

Compared with the five F1 games (`events.jsonl`, 792 round-table statements, 614 ballot explanations):

- Ballot explanation: the show's players say about 22 words per vote, median (10th–90th percentile 16–40, host lines and tallies removed). The sim's public explanations run 63 words median, 91 at the 90th percentile. About three times too long. Show votes are mostly a name, an apology, and one reason ("Hugo, I'm sorry. Given your speech this morning...").
- Round-table talk turns: the show's merged subtitle turns run 30 words median, 142 at the 90th percentile, with a long tail (the longest is a 986-word defence run). The sim's statements run 66 median, 84 at the 90th, and never exceed 101. The sim is uniformly medium. The show is mostly short, with a few very long defences.
- Total talk per round table: aired debate is about 1,400 words over 7.5 minutes (17 rounds where the host's opening line was found). The sim speaks about 1,200 words per day across 18 statements. Similar volume, but the show's is edited footage, so the real table talks longer.
- Reveal pace: about 3.3 minutes of aired reveal per round, ~178 words a minute in debate.

Caveats: subtitle turns are merged by timing gaps, so two quick speakers can merge into one turn. Aired footage is cut. Word counts include filler ("erm", "like").

Target for the sim: ballot explanations of one or two short sentences, around 20–30 words. Most round-table turns short, with room for an occasional long defence rather than a fixed medium length.

## What not to do with this

Do not tune the sim to reproduce these seasons' winners, vote targets, or recruit names. Do not treat the 4% / 93% Reddit claims as measured until the role-gated grids are checked against a broadcast. Do not add "I hope I'm wrong" as a stock line. The useful targets are: a herd that is often wrong but not blind, a late switch onto a doomed Traitor, early throwaway votes, recruits who usually die, a runner-up who comes back the next night, and speech that is short, emotional, and forgetful rather than templated and omniscient.

## First slice: speech length and vote independence

Implemented after the comparison above (changes 1, 2 and 4 of the proposal):

- **Vote explanations.** The ballot prompt asks for the show's shape: name, an optional softener, one reason, one or two short sentences, about 30 words at most. An explanation over 45 words is refused once with feedback; the retry is accepted as is. `BALLOT_SPEECH_STYLE`, `BALLOT_WORD_LIMIT` in `core/deliberation.py`.
- **Turn lengths.** Each Round Table turn draws a length (short 20 / medium 45 / long 80 words) from a seeded draw weighted by the speaker's extraversion. Accusations are mostly short. A defence against three or more accusations is always long, against two medium. A turn more than half again over its budget is refused once. `turn_length`, `TURN_BUDGETS`. The 500-character hard cap is unchanged.
- **Vote independence.** The ballot prompt tells players to vote their own read: their own suspect, someone who came for them, or holding out when the table swings. `BALLOT_INDEPENDENCE`.

Gate: `scripts/show_calibration_gate.py <game dirs>` scores games against the show. The five F1 games fail all five gates:

- vote explanation median 63 words (gate 15–35, show 22)
- turn median 67 words (gate ≤45, show 30)
- turn p90/median 1.27 (gate ≥2.5)
- near-unanimous rounds 22% (gate ≤10%, show 2%)
- distinct names per vote, median 2 (gate ≥3, show 3)

### Rerun results (2026-11-30, Haiku 5.5 players, same five rulesets)

- **cal1** (one at a time, template host lines): sessions `game_20261130_{191918,200203,204448,212112,220459}`.
- **cal2** (five side by side, host narration via `agy` on the Google AI plan, API key fallback): sessions `game_20261130_{221822,221827,221833,221839}`. Two games started in the same second and share `221833` (two `session_started` events); the gate counts both. Fixed afterwards: generated session ids now get a `_N` suffix on collision.

All five gates pass on both batches:

- vote explanation median: F1 63, cal1 33, cal2 33 words (show 22)
- turn median: F1 67, cal1 27, cal2 26 words (show 30)
- turn p90/median: F1 1.27, cal1 2.52, cal2 2.54
- near-unanimous rounds: F1 22%, cal1 3.6%, cal2 8.7% (show 2.2%)
- distinct names per vote, median: F1 2, cal1 3, cal2 3 (show 3)

Still off the show: explanations sit near the top of the band (33 vs 22 words), and the longest turn is ~95 words where show defences run to several hundred. Wall time: cal2 ran five games in ~42 minutes against ~4 hours serial for F1. cal2 narration: 196 of 205 host calls on the plan, 9 single-call fallbacks to the API key.
