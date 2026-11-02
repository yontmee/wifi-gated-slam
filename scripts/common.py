"""Strict read-only session input validation; all generated files stay outside inputs."""
import csv
import json
import math
from pathlib import Path, PurePosixPath

def outside(path, session):
    path, session = Path(path).resolve(), Path(session).resolve()
    if path == session or session in path.parents:
        raise ValueError(f'Output must be outside read-only session: {path}')
    return path

def exclusive_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='\n') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')

def read_frames(session):
    session = Path(session).resolve()
    camera = (session / 'camera').resolve()
    result, seen_paths, seen_ns = [], set(), set()
    with (camera / 'frames.csv').open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not {'frame_filename', 'host_utc_ns'} <= set(reader.fieldnames or []):
            raise ValueError('frames.csv requires frame_filename and host_utc_ns')
        for line, row in enumerate(reader, 2):
            raw = row['frame_filename'].replace('\\', '/')
            rel = PurePosixPath(raw)
            if not raw or rel.is_absolute() or '..' in rel.parts or ':' in raw:
                raise ValueError(f'Unsafe frame path at CSV line {line}: {raw}')
            path = (camera / str(rel)).resolve()
            if camera not in path.parents or not path.is_file():
                raise ValueError(f'Missing/outside frame at CSV line {line}: {path}')
            ns_text = row['host_utc_ns']
            if not ns_text or not ns_text.isdecimal():
                raise ValueError(f'Invalid host_utc_ns at CSV line {line}')
            ns = int(ns_text)
            if ns <= 0 or ns > 2**63 - 1 or ns in seen_ns or path in seen_paths:
                raise ValueError(f'Duplicate/invalid timestamp or frame at CSV line {line}')
            seen_ns.add(ns); seen_paths.add(path)
            result.append(dict(host_utc_ns=ns, path=path, relative=str(rel), input_csv_line=line))
    if not result:
        raise ValueError('Empty frames.csv')
    result.sort(key=lambda r: r['host_utc_ns'])
    for a, b in zip(result, result[1:]):
        if float(a['host_utc_ns'] / 1e9) >= float(b['host_utc_ns'] / 1e9):
            raise ValueError('Distinct nanosecond stamps collide in the SLAM double-seconds interface')
    # Unlisted RGB PNGs usually indicate an incomplete frame index; do not silently ignore them.
    on_disk = {p.resolve() for p in (camera / 'rgb').rglob('*.png')}
    if on_disk != seen_paths:
        raise ValueError(f'frames.csv / camera/rgb mismatch: {len(on_disk - seen_paths)} unlisted PNGs, '
                         f'{len(seen_paths - on_disk)} images outside camera/rgb')
    return result

def read_meta(session):
    path = Path(session) / 'camera/camera_meta.json'
    meta = json.loads(path.read_text(encoding='utf-8-sig'))
    intr = meta['intrinsics']
    stream = meta['stream']
    def number(v, name, positive=False):
        v = float(v)
        if not math.isfinite(v) or (positive and v <= 0):
            raise ValueError(f'Invalid metadata {name}: {v}')
        return v
    fx, fy = number(intr['fx'], 'fx', True), number(intr['fy'], 'fy', True)
    cx, cy = number(intr['ppx'], 'ppx'), number(intr['ppy'], 'ppy')
    coeffs = [number(x, 'coeffs') for x in intr['coeffs']]
    if len(coeffs) != 5:
        raise ValueError('Expected exactly 5 distortion coefficients')
    model = str(intr['model']).lower().removeprefix('distortion.').removeprefix('rs2_distortion_')
    fps = number(stream['fps'], 'fps', True)
    # Read exact PNG dimensions; never assume 640x480 when metadata fields are absent.
    frames = read_frames(session)
    import struct
    with frames[0]['path'].open('rb') as f:
        header = f.read(33)
    if header[:8] != b'\x89PNG\r\n\x1a\n' or header[12:16] != b'IHDR':
        raise ValueError('First image is not a PNG')
    cols, rows = struct.unpack('>II', header[16:24])
    for src in (intr, stream):
        for key, expected in [('width', cols), ('height', rows)]:
            if key in src and int(src[key]) != expected:
                raise ValueError(f'Metadata {key} disagrees with PNG')
    if cols <= 0 or rows <= 0:
        raise ValueError('Invalid PNG dimensions')
    return dict(fx=fx, fy=fy, cx=cx, cy=cy, coeffs=coeffs, model=model,
                fps=fps, cols=cols, rows=rows, source_meta=meta)

def read_depth_frames(session):
    """Validate one recorded aligned depth filename per RGB row; never resample time."""
    session = Path(session).resolve()
    camera = (session / 'camera').resolve()
    result, seen = {}, set()
    with (camera / 'frames.csv').open(encoding='utf-8-sig', newline='') as f:
        for line, row in enumerate(csv.DictReader(f), 2):
            raw = row.get('depth_filename', '').replace('\\', '/')
            rel = PurePosixPath(raw)
            if not raw or rel.is_absolute() or '..' in rel.parts or ':' in raw:
                raise ValueError(f'Invalid/missing depth_filename at CSV line {line}')
            path = (camera / str(rel)).resolve()
            if camera not in path.parents or not path.is_file() or path in seen:
                raise ValueError(f'Missing/outside/duplicate depth filename at line {line}: {path}')
            ns = int(row['host_utc_ns'])
            if ns in result: raise ValueError('Duplicate RGB-D timestamp')
            seen.add(path)
            result[ns] = dict(path=path, relative=str(rel))
    if seen != {p.resolve() for p in (camera / 'depth').rglob('*.png')}:
        raise ValueError('frames.csv / camera/depth exact file set mismatch')
    if set(result) != {r['host_utc_ns'] for r in read_frames(session)}:
        raise ValueError('RGB/depth row mismatch')
    return result
