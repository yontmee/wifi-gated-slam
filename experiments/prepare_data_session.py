"""Session-parameterized version of experiments/integrated_wifi/prepare_data.py.

Builds the causal per-frame WiFi fingerprint index used by the C++ gate, and the Python-reference
expected decisions for every candidate that reaches the gate hook in the V run (passed_continuity=1).
Fingerprint/decision code is imported unchanged from scripts/shadow_wifi_gate.py.

usage: python3 prepare_data_session.py <raw_session> <v_output_dir> <out.json>
"""
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path('/root/autodl-tmp/visual_baseline')
sys.path.insert(0, str(ROOT / 'scripts'))
from common import read_frames            # noqa: E402
from audit_entry_wifi import load_scans   # noqa: E402
from shadow_wifi_gate import fingerprint, decision  # noqa: E402

CONFIG = dict(keep_db=6, reject_db=12, min_common=20, max_read_age_s=3, max_observation_age_s=5)


def prepare(raw, vout, out):
    scans, _ = load_scans(raw / 'wifi_scans.csv')
    times = [s['read_utc_ns'] for s in scans]
    originals = {s['scan_id']: s for s in scans}
    signatures, lookup, frames, by_ns = [], {}, [], {}
    for frame in read_frames(raw):
        ns = frame['host_utc_ns']
        s = fingerprint(scans, times, ns)
        sig = dict(available=s['available'], reason=s['reason'], scan_id=s['scan_id'],
                   read_ns=str(originals[s['scan_id']]['read_utc_ns']) if s['scan_id'] else '0', rssi=s['rssi'])
        key = json.dumps(sig, sort_keys=True, separators=(',', ':'))
        if key not in lookup:
            lookup[key] = len(signatures)
            signatures.append(sig)
        frames.append([ns / 1e9, str(ns), lookup[key]])
        by_ns[ns / 1e9] = (ns, s)
    expected = []
    with (vout / 'loop_candidates.csv').open() as f:
        for r in csv.DictReader(f):
            if r['passed_continuity'] != '1':
                continue
            q, c = float(r['query_timestamp_s']), float(r['cand_timestamp_s'])
            d = decision(by_ns[q][1], by_ns[c][1], CONFIG['keep_db'], CONFIG['reject_db'], CONFIG['min_common'])
            expected.append(dict(q=q, c=c, decision=d['decision'], reason=d['reason'], admit=bool(d['effective_admit']),
                                 common=d['common_bssids'], mae=d['common_rssi_mae_db']))
    doc = dict(schema=1, config=CONFIG,
               policy='Latest past read; fresh-only; per-BSSID age; no interpolation. Original absolute double '
                      'seconds map back to exact host UTC ns.',
               frames=frames, signatures=signatures, expected=expected,
               raw_sha256={n: hashlib.sha256((raw / n).read_bytes()).hexdigest()
                           for n in ['camera/frames.csv', 'wifi_scans.csv']})
    with out.open('x') as f:
        json.dump(doc, f, separators=(',', ':'), allow_nan=False)
    print('WI-FI DATA PREPARED', len(frames), 'frames', len(signatures), 'fingerprints',
          len(expected), 'expected gate pairs', out.stat().st_size, 'bytes', flush=True)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
