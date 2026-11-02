"""Cross-session WiFi fingerprint comparison at route markers (read-only).

For every pair of sessions (A, B) of the same route, compare the fingerprint at each marker press in A with
the fingerprint at each marker press in B, using the same causal fingerprint and decision code as the gate
(shadow_wifi_gate.fingerprint / decision, thresholds keep 6 dB / reject 12 dB / >= 20 common BSSIDs).
Pair label: same marker = positive; different markers = twin / adjacent / other (from scene_annotated.json).
Within-session pairs (different laps) are reported as the reference.

Answers: does the same place still look the same to WiFi hours later, and do the fixed thresholds still hold?

usage: python3 cross_session_wifi.py <scene_annotated.json> <out.md> name=/root/autodl-tmp/raw/<session> [...]
"""
import csv
import itertools
import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, '/root/autodl-tmp/visual_baseline/scripts')
from audit_entry_wifi import load_scans            # noqa: E402
from shadow_wifi_gate import decision, fingerprint  # noqa: E402

KINDS = ('positive', 'neg_twin', 'neg_adjacent', 'neg_other')


def rows(p):
    with open(p, newline='') as f:
        return list(csv.DictReader(f))


def auroc(pos, neg):
    if not pos or not neg:
        return float('nan')
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def main():
    scene = json.load(open(sys.argv[1], encoding='utf-8'))
    out_p = sys.argv[2]
    ids = [m['id'] for m in scene['markers']]
    twins = {frozenset(p) for p in scene.get('twins', [])}
    adjacent = {frozenset((ids[i], ids[(i + 1) % len(ids)])) for i in range(len(ids))}

    def kind(a, b):
        if a == b:
            return 'positive'
        p = frozenset((a, b))
        return 'neg_twin' if p in twins else ('neg_adjacent' if p in adjacent else 'neg_other')

    sess = {}
    for arg in sys.argv[3:]:
        name, raw = arg.split('=', 1)
        scans, _ = load_scans(Path(raw) / 'wifi_scans.csv')
        times = [s['read_utc_ns'] for s in scans]
        ev = rows(raw + '/session_events.csv')
        undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO'}
        presses = [(e['marker_id'], int(e['loop']), int(e['host_utc_ns'])) for e in ev
                   if e['event_type'] == 'MARKER' and e['event_id'] not in undone]
        sess[name] = [(m, lp, fingerprint(scans, times, ns)) for m, lp, ns in presses]
        sess[name + '__bssids'] = set().union(*(s['rssi'].keys() for s in scans))

    names = [k for k in sess if not k.endswith('__bssids')]
    out = ['# Cross-session WiFi fingerprints at route markers', '',
           'Fingerprint at each digit-key press (same causal fingerprint as the gate). MAE = mean |RSS difference| over '
           'common BSSIDs. Gate decision with the fixed thresholds (keep <= 6 dB, reject >= 12 dB, >= 20 common).', '',
           '## BSSIDs seen per session and overlap', '']
    for a, b in itertools.combinations(names, 2):
        A, B = sess[a + '__bssids'], sess[b + '__bssids']
        out.append(f'- {a} ({len(A)}) vs {b} ({len(B)}): common {len(A & B)}, Jaccard {len(A & B) / len(A | B):.2f}')
    out += ['', '## Pairs by session pair and label', '',
            '| sessions | label | pairs | comparable | MAE median (p10-p90) dB | common median | retain | insufficient | reject |',
            '|---|---|---|---|---|---|---|---|---|']
    summary = []
    for a, b in list(itertools.combinations_with_replacement(names, 2)):
        groups = defaultdict(list)
        pairs = (itertools.combinations(sess[a], 2) if a == b else itertools.product(sess[a], sess[b]))
        for (ma, la, fa), (mb, lb, fb) in pairs:
            if a == b and la == lb:
                continue
            d = decision(fa, fb)
            groups[kind(ma, mb)].append(d)
        for k in KINDS:
            ds = groups.get(k, [])
            comp = [d for d in ds if d['common_rssi_mae_db'] is not None]
            maes = sorted(d['common_rssi_mae_db'] for d in comp)
            com = sorted(d['common_bssids'] for d in comp)
            dec = defaultdict(int)
            for d in ds:
                dec[d['decision']] += 1
            q = (lambda v, f: v[min(len(v) - 1, int(f * len(v)))]) if maes else None
            mae_s = f'{st.median(maes):.1f} ({q(maes, .1):.1f}-{q(maes, .9):.1f})' if maes else '--'
            out.append(f'| {a} x {b} | {k} | {len(ds)} | {len(comp)} | {mae_s} | {st.median(com) if com else "--"} | '
                       f'{dec["retain"]} | {dec["insufficient"]} | {dec["reject"]} |')
        pos = [-d['common_rssi_mae_db'] for d in groups['positive'] if d['common_rssi_mae_db'] is not None]
        tw = [-d['common_rssi_mae_db'] for d in groups['neg_twin'] if d['common_rssi_mae_db'] is not None]
        neg = [-d['common_rssi_mae_db'] for k in KINDS[1:] for d in groups[k] if d['common_rssi_mae_db'] is not None]
        pos_rej = sum(d['decision'] == 'reject' for d in groups['positive'])
        tw_rej = sum(d['decision'] == 'reject' for d in groups['neg_twin'])
        summary.append((f'{a} x {b}', auroc(pos, tw), auroc(pos, neg), pos_rej, len(groups['positive']),
                        tw_rej, len(groups['neg_twin'])))
    out += ['', '## Summary', '',
            '| sessions | AUROC same vs twin (-MAE) | AUROC same vs all different | positives rejected by gate | twins rejected by gate |',
            '|---|---|---|---|---|']
    for s, a1, a2, pr, pn, tr, tn in summary:
        out.append(f'| {s} | {a1:.3f} | {a2:.3f} | {pr}/{pn} | {tr}/{tn} |')
    open(out_p, 'w', encoding='utf-8').write('\n'.join(out) + '\n')
    print('\n'.join(out))


if __name__ == '__main__':
    main()
