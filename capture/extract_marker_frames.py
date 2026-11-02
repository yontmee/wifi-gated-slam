# -*- coding: utf-8 -*-
"""Extract the frames at every route-marker press for post-capture annotation (raw data is only read).

Usage:
  python extract_marker_frames.py --session-dir <session> [--out <session>/derived/marker_review]
                                  [--offsets -1,0,1] [--thumb-width 320]

For each valid MARKER press in session_events.csv (presses cancelled with U are excluded) it finds the
color frame closest in host time to the press and the frames closest to press + each offset (seconds).

Writes into --out (refuses to overwrite a non-empty folder):
  marker_presses.csv   marker, loop, event_id, press_host_utc_ns, offset_s, capture_index,
                       frame_filename, frame_host_utc_ns, dt_ms (frame time - target time)
  M1.jpg, M2.jpg ...   one contact sheet per marker: one row per press (loop), one column per offset
  overview.jpg         the press frame (offset 0) of every marker, one row per loop
The sheets are reduced-size JPEG copies for viewing; the original PNG files are never modified.
"""
import argparse
import bisect
import csv
import os

from PIL import Image, ImageDraw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--session-dir', required=True)
    ap.add_argument('--out', default='')
    ap.add_argument('--offsets', default='-1,0,1', help='seconds relative to the key press')
    ap.add_argument('--thumb-width', type=int, default=320)
    args = ap.parse_args()
    S = os.path.abspath(args.session_dir)
    cam = os.path.join(S, 'camera')
    out = os.path.abspath(args.out or os.path.join(S, 'derived', 'marker_review'))
    if os.path.exists(out) and os.listdir(out):
        raise SystemExit(f'refusing to overwrite non-empty {out}')
    os.makedirs(out, exist_ok=True)
    offsets = [float(x) for x in args.offsets.split(',')]

    with open(os.path.join(S, 'session_events.csv'), encoding='utf-8') as f:
        ev = list(csv.DictReader(f))
    undone = {e['note'].split()[-1] for e in ev if e['event_type'] == 'UNDO' and e['note'].startswith('undo event')}
    presses = [e for e in ev if e['event_type'] == 'MARKER' and e['event_id'] not in undone]
    if not presses:
        raise SystemExit('no marker presses in session_events.csv')
    with open(os.path.join(cam, 'frames.csv'), encoding='utf-8') as f:
        frames = list(csv.DictReader(f))
    ft = [int(r['host_utc_ns']) for r in frames]

    def nearest(t):
        k = bisect.bisect_left(ft, t)
        cands = [i for i in (k - 1, k) if 0 <= i < len(ft)]
        return min(cands, key=lambda i: abs(ft[i] - t))

    W = args.thumb_width
    H = W * 3 // 4
    rows, by_marker = [], {}
    for e in presses:
        t0 = int(e['host_utc_ns'])
        for off in offsets:
            target = t0 + int(off * 1e9)
            i = nearest(target)
            r = frames[i]
            rows.append([e['marker_id'], e['loop'], e['event_id'], t0, off, r['capture_index'],
                         r['frame_filename'], ft[i], round((ft[i] - target) / 1e6, 1)])
            by_marker.setdefault(e['marker_id'], []).append((e, off, r))
    with open(os.path.join(out, 'marker_presses.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['marker', 'loop', 'event_id', 'press_host_utc_ns', 'offset_s', 'capture_index',
                    'frame_filename', 'frame_host_utc_ns', 'dt_ms'])
        w.writerows(rows)

    def thumb(r):
        p = os.path.join(cam, r['frame_filename'])
        try:
            return Image.open(p).convert('RGB').resize((W, H))
        except OSError:
            im = Image.new('RGB', (W, H), 'gray')
            ImageDraw.Draw(im).text((8, 8), 'missing ' + r['frame_filename'], fill='white')
            return im

    t_start = ft[0]
    for mid, items in sorted(by_marker.items(), key=lambda kv: int(kv[0][1:])):
        presses_m = []
        for e, off, r in items:
            if not presses_m or presses_m[-1][0]['event_id'] != e['event_id']:
                presses_m.append((e, []))
            presses_m[-1][1].append((off, r))
        sheet = Image.new('RGB', (len(offsets) * W, len(presses_m) * (H + 20)), 'white')
        d = ImageDraw.Draw(sheet)
        for row, (e, cells) in enumerate(presses_m):
            for col, (off, r) in enumerate(cells):
                x, y = col * W, row * (H + 20)
                sheet.paste(thumb(r), (x, y + 20))
                d.text((x + 4, y + 4), f'{mid} loop {e["loop"]}  ev {e["event_id"]}  '
                       f'{off:+.0f}s  t={(int(r["host_utc_ns"]) - t_start) / 1e9:.1f}s  #{r["capture_index"]}',
                       fill='black')
        sheet.save(os.path.join(out, f'{mid}.jpg'), quality=85)

    loops = sorted({int(e['loop']) for e in presses})
    mids = sorted(by_marker, key=lambda m: int(m[1:]))
    ov = Image.new('RGB', (len(mids) * (W // 2), len(loops) * (H // 2 + 16)), 'white')
    d = ImageDraw.Draw(ov)
    for e, off, r in (x for m in mids for x in by_marker[m]):
        if off != 0:
            continue
        col, row = mids.index(e['marker_id']), loops.index(int(e['loop']))
        x, y = col * (W // 2), row * (H // 2 + 16)
        ov.paste(thumb(r).resize((W // 2, H // 2)), (x, y + 16))
        d.text((x + 3, y + 2), f'{e["marker_id"]} L{e["loop"]}', fill='black')
    ov.save(os.path.join(out, 'overview.jpg'), quality=85)
    print(f'{len(presses)} marker presses ({len(undone)} undone excluded), markers {mids}, loops {loops} -> {out}')


if __name__ == '__main__':
    main()
