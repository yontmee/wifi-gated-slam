#!/usr/bin/env python3
import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

def rows(path):
    with Path(path).open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))

def check(out, require_success=True):
    out = Path(out)
    frames = rows(out / 'frames.csv')
    kfs = rows(out / 'keyframes.csv')
    candidates = rows(out / 'loop_candidates.csv')
    ids = {k['kf_id'] for k in kfs}
    timestamps = {k['kf_id']: float(k['timestamp_s']) for k in kfs}
    if len(ids) != len(kfs): raise ValueError('Duplicate keyframe IDs')
    pairs = set()
    for r in candidates:
        pair = (r['query_kf_id'], r['cand_kf_id'])
        if pair in pairs: raise ValueError(f'Duplicate candidate pair: {pair}')
        pairs.add(pair)
        if not set(pair) <= ids: raise ValueError(f'Candidate has untraceable keyframe ID: {pair}')
        if (float(r['query_timestamp_s']) != timestamps[r['query_kf_id']] or
            float(r['cand_timestamp_s']) != timestamps[r['cand_kf_id']]):
            raise ValueError(f'Candidate timestamp does not match keyframe table: {pair}')
        if not r['stage_rejected']: raise ValueError(f'Missing terminal stage: {pair}')
        if r['accepted_loop'] == '1' and (r['geo_verified'] != '1' or r['stage_rejected'] != 'accepted'):
            raise ValueError(f'Invalid acceptance flags: {pair}')
    segments, start = [], None
    for i, r in enumerate(frames + [dict(tracking_state='EOF')]):
        if r['tracking_state'] == 'Lost' and start is None: start = i
        elif r['tracking_state'] != 'Lost' and start is not None:
            segments.append(dict(start_sequence=start, end_sequence=i-1,
                                 start_host_utc_ns=frames[start]['host_utc_ns'],
                                 end_host_utc_ns=frames[i-1]['host_utc_ns'], frames=i-start))
            start = None
    report = dict(frames=len(frames), keyframes_total=len(kfs),
                  keyframes_retained=sum(r['pose_source'] == 'final_map' for r in kfs),
                  loop_candidate_pairs=len(candidates),
                  accepted_loops=sum(r['accepted_loop'] == '1' for r in candidates),
                  candidate_stages=dict(Counter(r['stage_rejected'] for r in candidates)),
                  tracking_states=dict(Counter(r['tracking_state'] for r in frames)),
                  lost_segments=segments)
    if require_success:
        status = json.loads((out / 'status.json').read_text(encoding='utf-8'))
        if status['status'] != 'success': raise ValueError(f'Run did not succeed: {status}')
        for name in ('map.msg','frame_trajectory.tum','keyframe_trajectory.tum','full_frame_trajectory.csv'):
            if not (out / name).is_file() or not (out / name).stat().st_size:
                raise ValueError(f'Missing/empty output: {name}')
    return report

if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('output', type=Path); a = p.parse_args()
    try: print(json.dumps(check(a.output), ensure_ascii=False, indent=2))
    except Exception as e: print(f'ERROR: {e}', file=sys.stderr); sys.exit(1)
