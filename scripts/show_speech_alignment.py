#!/usr/bin/env python3
"""Align TraitorBase ballot grids to episode subtitles and measure show speech length.

Reveal window: host "time for talk is over" / "write down ... name" / "time to vote"
through "you have received the most votes" / "banished". A round counts only if
>=60% of its ballot targets are named inside the window.

Outputs per-round rows + summary to the evidence dir. No network, no models.

Fixes over the 2026-11-29 pass: cue text is whitespace-normalised (wrapped lines
broke host-phrase matching), SDH tags ([music]) and leading dialogue dashes are
stripped before word counts, wider host-phrase variants.
"""
import collections
import json
import pathlib
import re
import statistics as stt
import sys

EV = pathlib.Path.home() / "evidence/traitorsim"
SUBS = EV / "calibration-2026-11/subs"
TB = json.load(open(EV / "calibration-2026-12/tb_grids.json"))

MAP_10 = {
    "uk_season-1": "uk-s1", "uk_season-2": "uk-s2", "uk_season-3": "uk-s3", "uk_season-4": "uk-s4",
    "uk_celebrity-season-1": "celeb-s1", "uk_celebrity-season-2": "celeb-s2",
    "us_celebrity-season-1": "us-s1", "us_celebrity-season-2": "us-s2",
    "us_celebrity-season-3": "us-s3", "us_celebrity-season-4": "us-s4",
}
ORIG_5 = ["uk_season-2", "uk_season-3", "uk_season-4", "uk_celebrity-season-2", "us_season-1"]
ALL = {**MAP_10, "us_season-1": "us-s5"}  # TraitorBase us/season-1 grid is the US S5 cast

START = re.compile(
    r"time for (talk|discussion|debate) is (now )?over|write (down )?(the |one |a )?name|"
    r"write (it|them|a name|one name) down|votes (are )?locked|time (now )?to vote|"
    r"time to reveal (your )?votes|time to cast", re.I)
END = re.compile(
    r"(received|have|got) the most votes|you are banished|you have been banished|"
    r"(are|will be) banished from the (game|castle)|will you now (please )?reveal|"
    r"are you a faithful or", re.I)
OPEN = re.compile(
    r"welcome (back )?to the round ?table|take your seats|round ?table (is|now) (open|in session)|"
    r"let'?s (get started|begin)|who would like to (start|begin)|who wants to (start|go first)", re.I)
HOST = re.compile(
    r"vote count|who do you believe|for the final vote|we're going to start|please come up|"
    r"most votes|time for talk|write down|locked|who (have|did) you vote|reveal your vote|"
    r"^\w+\.?$", re.I)
TALLY = re.compile(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|\d+) (votes? )?(for|each)\b", re.I)
WORD = re.compile(r"[A-Za-z']+")
SKIP = ("—", "Murdered", "Ineligible", "Left", "Withdrew", "Banished", "End Game", "Shield")


def clean(t):
    t = re.sub(r"<[^>]+>|\{[^}]+\}", "", t)
    t = re.sub(r"\[[^\]]*\]|\([A-Z ]+\)|♪", " ", t)
    t = re.sub(r"(^|\n)\s*-\s*", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


def cues(fname):
    """Return (start, end, text, new_speaker) cues.

    A cue is split into one pseudo-cue per speaker: lines starting with '-' or a
    change of subtitle colour (UK files colour-code speakers) start a new speaker.
    """
    t = (SUBS / fname).read_text(errors="replace").replace("\r", "")
    out = []
    prev_col = None
    for b in re.split(r"\n\s*\n", t):
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", b)
        if not m:
            continue
        g = list(map(int, m.groups()))
        s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        segs = []
        for line in b[m.end():].strip().split("\n"):
            col = re.search(r'color="?([#\w]+)', line)
            col = col.group(1).lower() if col else None
            plain = re.sub(r"<[^>]+>|\{[^}]+\}", "", line).strip()
            new = plain.startswith("-") or (col is not None and prev_col is not None and col != prev_col)
            if col is not None:
                prev_col = col
            txt = clean(line)
            if not txt:
                continue
            if segs and not new:
                segs[-1][1] += " " + txt
            else:
                segs.append([new, txt])
        for new, txt in segs:
            out.append((s, e, txt, new))
    return out


def ballots(season):
    obj = TB[season]
    by = collections.defaultdict(list)
    for ci, rh in enumerate(obj["rounds"]):
        ep = int(rh.split()[1])
        rows = []
        width = 1
        for row in obj["grid"]:
            raw = row[ci + 1].replace(" Hidden", "").strip() if ci + 1 < len(row) else ""
            parts = [p.strip() for p in raw.split("/")]
            width = max(width, len(parts))
            rows.append((row[0], parts))
        for pi in range(width):
            label = f"{ep}" if width == 1 else f"{ep}.{pi + 1}"
            for voter, parts in rows:
                if pi >= len(parts):
                    continue
                cell = parts[pi]
                if cell.startswith("Banished — voted "):
                    cell = cell[len("Banished — voted "):].strip()
                if not cell or cell.startswith(SKIP):
                    continue
                by[label].append((voter, cell))
    return {r: v for r, v in by.items() if len(v) >= 3}


def windows(C):
    ends = [i for i, c in enumerate(C) if END.search(c[2])]
    clusters = []
    for i in ends:
        if clusters and C[i][0] - C[clusters[-1][-1]][0] < 240:
            clusters[-1].append(i)
        else:
            clusters.append([i])
    out = []
    for cl in clusters:
        j = cl[0]
        st = next((k for k in range(j, -1, -1) if START.search(C[k][2]) and C[j][0] - C[k][0] < 1200), None)
        if st is None:
            continue
        op = next((k for k in range(st, -1, -1) if OPEN.search(C[k][2]) and C[st][0] - C[k][0] < 1800), None)
        out.append(dict(open=op, start=st, end=j))
    return out


def run(seasons):
    rows, unal = [], []
    for season in seasons:
        pre = ALL[season]
        B = ballots(season)
        byep = collections.defaultdict(list)
        for r in sorted(B, key=lambda r: [float(x) for x in r.split(".")]):
            byep[int(r.split(".")[0])].append(r)
        for ep, rs in sorted(byep.items()):
            f = f"{pre}-e{ep:02d}.srt"
            if not (SUBS / f).exists():
                unal += [dict(season=season, round=r, why="nofile") for r in rs]
                continue
            C = cues(f)
            W = windows(C)
            if not W:
                unal += [dict(season=season, round=r, why="nowindow") for r in rs]
                continue
            for r, w in zip(rs, W[-len(rs):] if len(W) >= len(rs) else W):
                text = " ".join(c[2] for c in C[w["start"]:w["end"] + 1])
                hit = sum(1 for _, tg in B[r] if re.search(rf"\b{re.escape(tg.split()[0])}\b", text, re.I))
                body = [c[2] for c in C[w["start"]:w["end"] + 1]
                        if not HOST.search(c[2]) and not TALLY.search(c[2])]
                turns = []
                if w["open"] is not None:
                    cur, last = [], None
                    for s, e, t, new in C[w["open"]:w["start"]]:
                        if last is not None and (s - last > 1.2 or new):
                            turns.append(len(WORD.findall(" ".join(cur))))
                            cur = []
                        cur.append(t)
                        last = e
                    if cur:
                        turns.append(len(WORD.findall(" ".join(cur))))
                cnt = sorted(collections.Counter(t for _, t in B[r]).values(), reverse=True)
                rows.append(dict(season=season, round=r, file=f, ballots=len(B[r]), hit=hit,
                                 ok=hit >= 0.6 * len(B[r]),
                                 ballot_words=len(WORD.findall(" ".join(body))) / len(B[r]),
                                 turns=turns, top_share=cnt[0] / sum(cnt), distinct=len(cnt)))
            if len(W) < len(rs):
                unal += [dict(season=season, round=r, why="fewer-windows") for r in rs[:len(rs) - len(W)]]
    return rows, unal


def pct(a, q):
    a = sorted(a)
    return a[min(len(a) - 1, int(q * len(a)))]


def summary(rows, unal, seasons):
    ok = [x for x in rows if x["ok"]]
    bw = [x["ballot_words"] for x in ok]
    tw = [t for x in ok for t in x["turns"]]
    total = sum(len(ballots(s)) for s in seasons)
    return dict(
        seasons=seasons, grid_rounds=total, aligned_ok=len(ok), rounds_with_talk=sum(1 for x in ok if x["turns"]),
        per_season={s: sum(1 for x in ok if x["season"] == s) for s in seasons},
        per_season_total={s: len(ballots(s)) for s in seasons},
        ballot_words_median=round(stt.median(bw), 1), ballot_words_p10=round(pct(bw, .1), 1),
        ballot_words_p90=round(pct(bw, .9), 1),
        turn_words_median=stt.median(tw) if tw else None, turn_words_p90=pct(tw, .9) if tw else None,
        turn_words_max=max(tw) if tw else None, turns=len(tw),
        turn_spread=round(pct(tw, .9) / stt.median(tw), 2) if tw else None,
        near_unanimous_aligned=[sum(x["top_share"] >= .9 for x in ok), len(ok)],
        distinct_targets_median_aligned=stt.median(x["distinct"] for x in ok),
        unaligned=len(unal), aligned_not_ok=len(rows) - len(ok),
    )


if __name__ == "__main__":
    out = EV / "calibration-2026-12"
    res = {}
    for name, seasons in [("orig5", ORIG_5), ("ten", list(MAP_10))]:
        rows, unal = run(seasons)
        res[name] = summary(rows, unal, seasons)
        json.dump(dict(rows=rows, unaligned=unal), open(out / f"speech_alignment_{name}.json", "w"), indent=1)
    json.dump(res, open(out / "speech_metrics.json", "w"), indent=1)
    json.dump(res, sys.stdout, indent=1)
