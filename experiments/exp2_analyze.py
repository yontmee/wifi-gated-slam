"""Experiment 2 (multi-session: another floor's map loaded first) - what happened in each run (read-only).
Per run: how the live session was tracked (relocalised into the loaded map or not), loop candidates whose candidate
keyframe belongs to the loaded map (= cross-floor, always false), what the WiFi gate and geometry did with them, and
accepted loops.
usage: python3 exp2_analyze.py <out.md> <repeat_dir>..."""
import csv
import sys
from collections import Counter
from pathlib import Path


def rows(p):
    with open(p) as f:
        return list(csv.DictReader(f))


L = ['# Experiment 2: multi-session runs (map of another floor loaded first)', '']
for d in sys.argv[2:]:
    d = Path(d)
    L += [f'## {d.name}', '', '| run | live frames | tracked | first tracked frame | relocalizations (succeeded) | reloc gate: admitted / rejected | cross cand. | '
          'cross: wifi rejected | cross: geo attempted | cross: geo verified | cross accepted | live accepted |',
          '|' + '---|' * 12]
    for r in sorted(p for p in d.iterdir() if p.is_dir()):
        if not (r / 'frames.csv').exists():
            continue
        fr = rows(r / 'frames.csv')
        ts = [float(x['timestamp_s']) for x in fr]
        lo, hi = min(ts), max(ts)
        st = [x['tracking_state'] for x in fr]
        first = next((i for i, s in enumerate(st) if s == 'Tracking'), None)
        log = (r / 'run.log').read_text(errors='replace')
        reloc = sum('relocalization succeeded' in line for line in log.splitlines())
        g = rows(r / 'wifi_gate.csv') if (r / 'wifi_gate.csv').exists() else []
        rg = [x for x in g if x['mode'] == 'reloc_filter']
        rg_txt = f"{sum(x['effective_admit'] == '1' for x in rg)} / {sum(x['effective_admit'] == '0' for x in rg)}" if rg else '-'
        lc = rows(r / 'loop_candidates.csv') if (r / 'loop_candidates.csv').exists() else []
        cross = [x for x in lc if not lo - 1 <= float(x['cand_timestamp_s']) <= hi + 1]
        live = [x for x in lc if lo - 1 <= float(x['cand_timestamp_s']) <= hi + 1]
        stages = Counter(x['stage_rejected'] for x in cross)
        geo_try = [x for x in cross if x['stage_rejected'] not in
                   ('graph_distance_or_connected', 'common_words', 'continuity', 'bow_matches', 'bow_score', 'wifi_gate')]
        L.append(f"| {r.name} | {len(fr)} | {st.count('Tracking')} | {first} | {reloc} | {rg_txt} | {len(cross)} | "
                 f"{stages['wifi_gate']} | {len(geo_try)} | {sum(x['geo_verified'] == '1' for x in cross)} | "
                 f"{sum(x['accepted_loop'] == '1' for x in cross)} | {sum(x['accepted_loop'] == '1' for x in live)} |")
    L.append('')
Path(sys.argv[1]).write_text('\n'.join(L) + '\n')
print('\n'.join(L))
