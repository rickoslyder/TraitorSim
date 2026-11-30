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

TraitorBase's own 11-season count, different filter (clear plurality only): 63% of 1,386 ballots went with the room. UK S2 67%, S3 55%, S4 58%, Celebrity S2 72%, US S1 64%. Same shape as the parse above.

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

On disk, no video pull. 205 of 255 aired English-language episodes, one English SRT each, in `/home/hermes/evidence/traitorsim/calibration-2026-11/subs/`. Main source: OpenSubtitles via the Stremio addon. Gaps filled from SubtitleCat original uploads, English-checked so translations are rejected. Fan uploads, not broadcaster exports.

- Complete: UK S2–S4, US S1–S5, Celebrity S1–S2, Canada S1–S3, Australia S1–S2, NZ S1–S2
- Partial: UK S1 11/12, Ireland S1 4/12, Ireland S2 1/12, Canada S4 2/10
- None yet: Australia S3, NZ S3
- Not aired, excluded: UK S5, US S6 (Cinemeta lists dated placeholders only)

Debrid gap-fill: ffmpeg reads the stream and copies only the subtitle track; no video stored. Probe each release first; some have no subtitle track.

Checks: no duplicate files. Every file's recurring names were matched against its own season's cast. One wrong file (Australia S1 e11 labelled as US S1 e11) was caught and removed. Six Canada files use rolling word-by-word captions and need collapsing before any line count. Four files are thin (under 700 cues).

Not yet aligned to the vote grids. First pass on UK S4 e01: median spoken line 84 characters, 90th percentile 125, longest 214. A count of "I'm voting for" is not useful; the phrase barely appears.

## What not to do with this

Do not tune the sim to reproduce these seasons' winners, vote targets, or recruit names. Do not treat the 4% / 93% Reddit claims as measured until the role-gated grids are checked against a broadcast. Do not add "I hope I'm wrong" as a stock line. The useful targets are: a herd that is often wrong but not blind, a late switch onto a doomed Traitor, early throwaway votes, recruits who usually die, a runner-up who comes back the next night, and speech that is short, emotional, and forgetful rather than templated and omniscient.
