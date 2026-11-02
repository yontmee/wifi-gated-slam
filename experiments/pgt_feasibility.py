"""Feasibility check for marker-constrained pseudo ground truth (read-only).

Per session: valid marker presses per marker/loop, and from a reference trajectory (a clean SLAM run): walking speed
at the press, the lowest speed within +-3 s (the operator should stand ~2 s at each marker) and its time offset,
and how far apart the same marker's "standing" positions are across loops (an upper bound of label noise + map error).

usage: python3 pgt_feasibility.py name=<raw_session>:<reference.tum> ...
"""
import csv
import itertools
import math
import statistics as st
import sys
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path


def load_tum(p):
    t, xyz = [], []
    for line in Path(p).read_text().split('\n'):
        if line.strip() and not line.startswith('#'):
            v = list(map(float, line.split()))
            t.append(v[0])
            xyz.append(v[1:4])
    return t, xyz


def main():
    for arg in sys.argv[1:]:
        name, rest = arg.split('=', 1)
        raw, ref = rest.split(':', 1)
        t, xyz = load_tum(ref)
        ev = list(csv.DictReader(open(Path(raw) / 'session_events.csv')))
        undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
        presses = [(e['marker_id'], int(e['loop']), int(e['host_utc_ns']) / 1e9) for e in ev
                   if e['event_type'] == 'MARKER' and e['event_id'] not in undone]

        def speed(ts):
            i = bisect_left(t, ts)
            if i < 5 or i > len(t) - 6:
                return None
            a, b = i - 5, i + 5           # +-5 frames (~0.17 s at 30 fps)
            return math.dist(xyz[a][::2], xyz[b][::2]) / (t[b] - t[a])

        def pos(ts):
            i = min(max(bisect_left(t, ts), 0), len(t) - 1)
            return xyz[i] if abs(t[i] - ts) < 0.1 else None

        rows = []
        for m, lp, ts in presses:
            if not (t[0] + 4 <= ts <= t[-1] - 4):
                continue
            v0 = speed(ts)
            cand = [(speed(ts + d / 10), d / 10) for d in range(-30, 31)]
            cand = [c for c in cand if c[0] is not None]
            vmin, off = min(cand)
            rows.append(dict(m=m, lp=lp, ts=ts, v0=v0, vmin=vmin, off=off, p_press=pos(ts), p_still=pos(ts + off)))
        per_m = defaultdict(list)
        for r in rows:
            per_m[r['m']].append(r)
        print(f'=== {name}: {len(rows)} presses inside the trajectory, per marker',
              {m: len(v) for m, v in sorted(per_m.items())})
        print(f'  speed at press: median {st.median(r["v0"] for r in rows):.2f} m/s; '
              f'lowest speed within +-3 s: median {st.median(r["vmin"] for r in rows):.2f} m/s, '
              f'presses with a near-stop (< 0.15 m/s) {sum(r["vmin"] < 0.15 for r in rows)}/{len(rows)}, '
              f'offset of that stop median {st.median(r["off"] for r in rows):+.1f} s')
        for key in ('p_press', 'p_still'):
            sp = []
            for m, v in per_m.items():
                ps = [r[key][::2] for r in v if r[key]]
                sp += [math.dist(a, b) for a, b in itertools.combinations(ps, 2)]
            print(f'  same-marker horizontal spread using {key}: median {st.median(sp):.2f} m, max {max(sp):.2f} m, pairs {len(sp)}')


if __name__ == '__main__':
    main()
