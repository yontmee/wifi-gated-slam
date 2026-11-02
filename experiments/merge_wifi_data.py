"""Merge two sessions' gate WiFi data (prepare_data_session.py output) into one file for multi-session runs
(--load-map): frames of both sessions, signatures concatenated (second session's indices shifted). Read-only on inputs.
usage: python3 merge_wifi_data.py <map_session_wifi_data.json> <live_session_wifi_data.json> <out.json>"""
import json, sys
from pathlib import Path

a, b = (json.loads(Path(p).read_text()) for p in sys.argv[1:3])
if a['schema'] != b['schema'] or a['config'] != b['config']:
    raise RuntimeError('schema/config differ')
off = len(a['signatures'])
frames = a['frames'] + [[t, ns, i + off] for t, ns, i in b['frames']]
if len({f[0] for f in frames}) != len(frames):
    raise RuntimeError('overlapping frame timestamps')
out = dict(schema=a['schema'], config=a['config'], policy=a['policy'], frames=frames,
           signatures=a['signatures'] + b['signatures'], expected=[],
           raw_sha256={'map_session': a['raw_sha256'], 'live_session': b['raw_sha256']},
           merged_from=[str(Path(p).resolve()) for p in sys.argv[1:3]])
Path(sys.argv[3]).parent.mkdir(parents=True, exist_ok=True)
with open(sys.argv[3], 'x') as f:
    json.dump(out, f)
print(f'MERGED {len(frames)} frames, {len(out["signatures"])} signatures -> {sys.argv[3]}')
