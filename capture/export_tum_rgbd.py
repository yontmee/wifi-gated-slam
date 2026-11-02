# -*- coding: utf-8 -*-
"""Export TUM RGB-D style file lists for a capture session (no images are copied or modified).

Usage:
  python export_tum_rgbd.py --session-dir <session> [--out <session>/derived/tum_rgbd] [--time host|rs]

Writes into --out (refuses to overwrite):
  rgb.txt            "timestamp filename"       (TUM format, '#' header lines)
  depth.txt          "timestamp filename"
  associations.txt   "t_rgb rgb_file t_depth depth_file"   (color and its aligned depth share one frameset)
  camera.json        intrinsics, depth factor (units per meter) and the exact source of every value
Paths are relative to --out and point into the original camera/ folder.
Timestamps: --time host = host_utc_ns / 1e9 (default; same clock as the WiFi data),
            --time rs   = rs_timestamp_ms / 1e3 (RealSense global time).
Note: TUM's own datasets use depth factor 5000; this data uses camera_meta.json depth_factor_units_per_m
(normally 1000), so set the depth factor accordingly in stella_vslam / RTAB-Map / evaluation tools.
"""
import argparse
import csv
import json
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--session-dir', required=True)
    ap.add_argument('--out', default='')
    ap.add_argument('--time', choices=['host', 'rs'], default='host')
    args = ap.parse_args()
    S = os.path.abspath(args.session_dir)
    cam = os.path.join(S, 'camera')
    out = os.path.abspath(args.out or os.path.join(S, 'derived', 'tum_rgbd'))
    if os.path.exists(out) and os.listdir(out):
        raise SystemExit(f'refusing to overwrite non-empty {out}')
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(cam, 'camera_meta.json'), encoding='utf-8') as f:
        meta = json.load(f)
    with open(os.path.join(cam, 'frames.csv'), encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    rel = lambda p: os.path.relpath(os.path.join(cam, p), out).replace('\\', '/')

    def ts(r, depth=False):
        if args.time == 'host':
            return '%.6f' % (int(r['host_utc_ns']) / 1e9)
        return '%.6f' % (float(r['depth_rs_timestamp_ms' if depth else 'rs_timestamp_ms']) / 1e3)

    n_assoc, missing = 0, []
    hdr = f'# exported from {S}\n# timestamps: {args.time}\n'
    with open(os.path.join(out, 'rgb.txt'), 'w') as fr, open(os.path.join(out, 'depth.txt'), 'w') as fd, \
            open(os.path.join(out, 'associations.txt'), 'w') as fa:
        fr.write(hdr + '# timestamp filename\n')
        fd.write(hdr + '# timestamp filename\n')
        for r in rows:
            cpath = os.path.join(cam, r['frame_filename'])
            if not os.path.isfile(cpath):
                missing.append(r['frame_filename'])
                continue
            fr.write(f'{ts(r)} {rel(r["frame_filename"])}\n')
            d = r.get('depth_filename', '')
            if d:
                if not os.path.isfile(os.path.join(cam, d)):
                    missing.append(d)
                    continue
                fd.write(f'{ts(r, True)} {rel(d)}\n')
                fa.write(f'{ts(r)} {rel(r["frame_filename"])} {ts(r, True)} {rel(d)}\n')
                n_assoc += 1
    intr = meta['intrinsics']
    info = {
        'source_session': S, 'timestamps': args.time, 'frames': len(rows), 'associations': n_assoc,
        'missing_files': missing[:20], 'n_missing_files': len(missing),
        'width': meta['stream']['width'], 'height': meta['stream']['height'], 'fps': meta['stream']['fps'],
        'fx': intr['fx'], 'fy': intr['fy'], 'cx': intr['ppx'], 'cy': intr['ppy'],
        'distortion_model_realsense': intr['model'], 'distortion_coeffs_realsense': intr['coeffs'],
        'distortion_note': 'RealSense coefficients copied unchanged; check the model before using them as OpenCV k1 k2 p1 p2 k3',
        'depth_aligned_to_color': 'depth' in meta,
        'depth_factor_units_per_m': meta.get('depth', {}).get('depth_factor_units_per_m'),
        'depth_scale_m_per_unit': meta.get('depth', {}).get('depth_scale_m_per_unit'),
    }
    with open(os.path.join(out, 'camera.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, indent=2)
    print(f'exported {len(rows)} frames, {n_assoc} rgb-depth associations, {len(missing)} missing files -> {out}')
    if missing:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
