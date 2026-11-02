# -*- coding: utf-8 -*-
"""Automatic acceptance check of one capture session -> capture_summary.json.

Usage:
  python summarize_capture.py --session-dir <session> --camera-exit 0 --wifi-exit 0 --logger-exit 0
  (add --no-events for a camera+WiFi-only test without the place logger)

Status: FAIL if any hard check fails (the session must not be treated as valid data),
WARN if only soft checks fail, PASS otherwise. Reads files only; never modifies raw data.
"""
import argparse
import csv
import json
import os


def load_json(p):
    try:
        with open(p, encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--session-dir', required=True)
    ap.add_argument('--camera-exit', type=int, default=None)
    ap.add_argument('--wifi-exit', type=int, default=None)
    ap.add_argument('--logger-exit', type=int, default=None)
    ap.add_argument('--no-events', action='store_true', default=True,
                    help='RGB-D version: no place events (kept for compatibility)')
    ap.add_argument('--console-exit', type=int, default=None)
    ap.add_argument('--csi-exit', type=int, default=None)
    ap.add_argument('--output-name', default='capture_summary.json',
                    help='summary file name inside the session (use another name to re-check old sessions)')
    args = ap.parse_args()
    S = args.session_dir
    fails, warns = [], []
    out = {'session_dir': os.path.abspath(S)}

    # ---------------------------------------------------------------- camera
    cam_dir = os.path.join(S, 'camera')
    cm = load_json(os.path.join(cam_dir, 'camera_meta.json'))
    rows = []
    fp = os.path.join(cam_dir, 'frames.csv')
    if os.path.exists(fp):
        with open(fp, encoding='utf-8') as f:
            rows = list(csv.DictReader(f))
    cam = {'exit_code': args.camera_exit, 'meta_present': cm is not None, 'frames_in_csv': len(rows)}
    if cm is None:
        fails.append('camera_meta.json missing: camera did not shut down cleanly')
    if args.camera_exit not in (0, None):
        fails.append(f'camera process exit code {args.camera_exit}')
    if len(rows) < 2:
        fails.append('fewer than 2 camera frames')
    else:
        t = [int(r['host_utc_ns']) for r in rows]
        span = (t[-1] - t[0]) / 1e9
        fn = [int(r['frame_number']) for r in rows]
        gaps = [(a, b, b - a - 1) for a, b in zip(fn, fn[1:]) if b - a > 1]      # frames skipped
        missing = sum(g for _, _, g in gaps)
        repeats = sum(1 for a, b in zip(fn, fn[1:]) if b == a)                   # same color frame twice
        backwards = sum(1 for a, b in zip(fn, fn[1:]) if b < a)
        dt = [(b - a) / 1e6 for a, b in zip(t, t[1:])]
        files_missing = [r['frame_filename'] for r in rows
                         if not os.path.isfile(os.path.join(cam_dir, r['frame_filename']))]
        if 'depth_filename' in rows[0]:
            with_depth = [r for r in rows if r['depth_filename']]
            depth_missing = [r['depth_filename'] for r in with_depth
                             if not os.path.isfile(os.path.join(cam_dir, r['depth_filename']))]
            cam.update(frames_with_depth=len(with_depth), frames_without_depth=len(rows) - len(with_depth),
                       depth_png_missing=len(depth_missing), depth_missing_examples=depth_missing[:10])
            files_missing += depth_missing
            if cm and cm.get('stream', {}).get('type') == 'color+aligned_depth' and len(with_depth) < len(rows):
                warns.append(f'{len(rows) - len(with_depth)} framesets have no depth image')
        cam.update(start_utc_ns=t[0], end_utc_ns=t[-1], span_s=round(span, 3),
                   mean_fps=round((len(rows) - 1) / span, 3) if span > 0 else 0,
                   frame_number_first=fn[0], frame_number_last=fn[-1],
                   frame_number_gaps=len(gaps), frames_missing_by_number=missing,
                   repeated_color_frame_numbers=repeats, backwards_frame_numbers=backwards,
                   gap_examples=[{'after': a, 'before': b, 'missing': g} for a, b, g in gaps[:20]],
                   max_inter_frame_ms=round(max(dt), 1), png_files_missing=len(files_missing),
                   png_missing_examples=files_missing[:10])
        if files_missing:
            fails.append(f'{len(files_missing)} frames.csv rows have no PNG on disk')
        if backwards:
            fails.append(f'RealSense frame numbers go backwards {backwards} times (possible camera reset)')
        if repeats:
            warns.append(f'{repeats} color frames saved twice (same frame number, re-delivered with a new depth frame; '
                         f'logger versions from 2026-10-30 16:30 skip these)')
        if gaps:
            warns.append(f'{len(gaps)} skips in RealSense frame numbers ({missing} color frames never received)')
    if cm:
        for k in ('stop_reason', 'framesets_received', 'framesets_queued', 'written_images', 'dropped_queue_full',
                  'write_errors', 'max_queue_depth', 'missing_depth', 'duplicate_color_skipped',
                  'serial', 'firmware', 'usb_type', 'stream',
                  'intrinsics', 'depth'):
            cam[k] = cm.get(k)
        if cm.get('stop_reason') != 'stop_file':
            fails.append(f'camera stopped by "{cm.get("stop_reason")}", not by the operator stop signal')
        if cm.get('dropped_queue_full', 0) > 0:
            fails.append(f'PNG write queue overflowed: {cm["dropped_queue_full"]} frames dropped '
                         f'(listed in dropped_frames.csv)')
        if cm.get('write_errors', 0) > 0:
            fails.append(f'{cm["write_errors"]} PNG write errors')
        expected_imgs = len(rows) + sum(1 for r in rows if r.get('depth_filename'))
        if cm.get('written_images') is not None and cm.get('written_images') != expected_imgs:
            fails.append(f'written PNGs ({cm["written_images"]}) != images listed in frames.csv ({expected_imgs})')
        if str(cm.get('usb_type', '')).startswith('2'):
            warns.append(f'D455 connected via USB {cm["usb_type"]} (USB 3 recommended)')
    out['camera'] = cam

    # ---------------------------------------------------------------- wifi
    wm = load_json(os.path.join(S, 'wifi_meta.json'))
    scans = []
    sp = os.path.join(S, 'wifi_scan_log.csv')
    if os.path.exists(sp):
        with open(sp, encoding='utf-8') as f:
            scans = list(csv.DictReader(f))
    wifi = {'exit_code': args.wifi_exit, 'meta_present': wm is not None, 'scans': len(scans)}
    if wm is None:
        fails.append('wifi_meta.json missing: WiFi logger did not shut down cleanly')
    if args.wifi_exit not in (0, None):
        fails.append(f'WiFi process exit code {args.wifi_exit}')
    if scans:
        # effective update: completed scan with >= 3 fresh entries (independent of the scan_updated rule
        # of the logger version that wrote the file); falls back to scan_updated for old logs
        if 'notification' in scans[0]:
            upd = [s for s in scans if s['notification'] in ('complete', 'polled') and int(s['n_fresh']) >= 3]
        else:
            upd = [s for s in scans if s['scan_updated'] == '1']
        wifi['scan_updated_flag_count'] = sum(s['scan_updated'] == '1' for s in scans)
        failed = [s for s in scans if s['error'] or s['scan_rc'] != '0']
        req = [int(s['request_utc_ns']) for s in scans]
        ut = [int(s['read_utc_ns']) for s in upd]
        max_gap = max([(b - a) / 1e9 for a, b in zip(ut, ut[1:])], default=None)
        wifi.update(updated=len(upd), not_updated=len(scans) - len(upd), failed=len(failed),
                    first_request_utc_ns=req[0], last_request_utc_ns=req[-1],
                    max_gap_between_updated_scans_s=round(max_gap, 2) if max_gap else None,
                    stop_reason=wm.get('stop_reason') if wm else None, interface=wm.get('interface') if wm else None)
        if wm and wm.get('stop_reason') != 'stop_file':
            fails.append(f'WiFi stopped by "{wm.get("stop_reason")}", not by the operator stop signal')
        if len(upd) < 0.7 * len(scans):
            warns.append(f'only {len(upd)}/{len(scans)} WiFi scans were updated (Windows scan throttling?)')
        if failed:
            warns.append(f'{len(failed)} WiFi scans reported an error')
        if max_gap and max_gap > 15:
            warns.append(f'longest gap between updated WiFi scans {max_gap:.1f}s')
        if 'start_utc_ns' in cam:
            lead = (req[0] - cam['start_utc_ns']) / 1e9
            tail = (cam['end_utc_ns'] - req[-1]) / 1e9
            wifi.update(starts_after_camera_s=round(lead, 2), ends_before_camera_s=round(tail, 2))
            if lead > 10 or tail > 15:
                fails.append(f'WiFi does not cover the camera period (starts {lead:.1f}s late, '
                             f'ends {tail:.1f}s early)')
    else:
        fails.append('no WiFi scans recorded')
    out['wifi'] = wifi

    # ---------------------------------------------------------------- CSI (only if the session recorded it)
    cmeta = load_json(os.path.join(S, 'capture_metadata.json')) or {}
    xm = load_json(os.path.join(S, 'csi_meta.json'))
    if cmeta.get('csi_recorded') or xm is not None:
        anchor = (cmeta.get('csi_anchor_mac') or (xm or {}).get('anchor_mac') or '').lower()
        at = []                                   # host_utc_ns of anchor records
        rssi = []
        n_rec = 0
        cp = os.path.join(S, 'csi.csv')
        if os.path.exists(cp):
            with open(cp, encoding='utf-8') as f:
                for r in csv.DictReader(f):
                    n_rec += 1
                    if r['tx_mac'] == anchor:
                        at.append(int(r['host_utc_ns']))
                        rssi.append(int(r['rssi_dbm']))
        csi = {'exit_code': args.csi_exit, 'meta_present': xm is not None, 'records': n_rec, 'anchor_mac': anchor,
               'anchor_records': len(at), 'anchor_note': cmeta.get('csi_anchor_note'),
               'stop_reason': (xm or {}).get('stop_reason'), 'seq_gaps': (xm or {}).get('seq_gaps', 0),
               'firmware_queue_drops': (xm or {}).get('fw_dropped', 0)}
        if xm is None:
            fails.append('csi_meta.json missing: CSI logger did not shut down cleanly')
        if args.csi_exit not in (0, None):
            fails.append(f'CSI process exit code {args.csi_exit}')
        if xm and xm.get('stop_reason') != 'stop_file':
            fails.append(f'CSI stopped by "{xm.get("stop_reason")}", not by the operator stop signal')
        if not at:
            fails.append(f'no CSI records from the anchor {anchor}')
        else:
            rssi.sort()
            csi.update(anchor_rssi_median=rssi[len(rssi) // 2], anchor_rssi_min=rssi[0])
            if 'start_utc_ns' in cam:
                # coverage: share of camera seconds with at least one anchor record (low far from the anchor)
                t0c, t1c = cam['start_utc_ns'], cam['end_utc_ns']
                secs = int((t1c - t0c) // 10**9) + 1     # bins 0..secs-1 cover [t0c, t1c]
                hit = {int((t - t0c) // 10**9) for t in at if t0c <= t <= t1c}
                csi['camera_seconds_with_anchor'] = round(len(hit) / secs, 3)
                csi['anchor_rate_mean_per_s'] = round(len(at) / max((t1c - t0c) / 1e9, 1e-9), 1)
                lead, tail = (at[0] - t0c) / 1e9, (t1c - at[-1]) / 1e9
                csi.update(starts_after_camera_s=round(lead, 2), ends_before_camera_s=round(tail, 2))
                if csi['camera_seconds_with_anchor'] < 0.8:
                    warns.append(f'CSI anchor heard in only {csi["camera_seconds_with_anchor"]:.0%} of camera seconds '
                                 '(route partly out of anchor range)')
                if lead > 10 or tail > 15:
                    warns.append(f'CSI anchor records start {lead:.1f}s after / end {tail:.1f}s before the camera')
        if n_rec and csi['seq_gaps'] > 0.01 * n_rec:
            warns.append(f'{csi["seq_gaps"]} CSI records lost on the USB link ({csi["seq_gaps"] / n_rec:.1%})')
        if csi['firmware_queue_drops']:
            warns.append(f'{csi["firmware_queue_drops"]} CSI records dropped in the receiver firmware (queue full)')
        out['csi'] = csi

    # ---------------------------------------------------------------- place events
    if not args.no_events:
        ev = []
        epath = os.path.join(S, 'place_events', 'place_events.csv')
        if os.path.exists(epath):
            with open(epath, encoding='utf-8') as f:
                ev = list(csv.DictReader(f))
        evs = {'exit_code': args.logger_exit, 'events': len(ev)}
        if args.logger_exit not in (0, None):
            fails.append(f'place logger exit code {args.logger_exit}')
        phys = [e for e in ev if e['event_type'] in ('ENTER', 'EXIT')]
        paired, open_e, intervals = True, None, []
        for e in phys:
            if e['event_type'] == 'ENTER':
                if open_e:
                    paired = False
                open_e = e
            else:
                if not open_e or open_e['place_id'] != e['place_id']:
                    paired = False
                else:
                    intervals.append((open_e['place_id'], int(open_e['host_utc_ns']), int(e['host_utc_ns'])))
                open_e = None
        if open_e:
            paired = False
        stop = [e for e in ev if e['event_type'] == 'STOP']
        visits = {}
        for p, _, _ in intervals:
            visits[p] = visits.get(p, 0) + 1
        durs = [(b - a) / 1e9 for _, a, b in intervals]
        evs.update(enter_exit_paired=paired, intervals=len(intervals), visits_per_place=visits,
                   stop_note=stop[-1]['note'] if stop else None,
                   min_interval_s=round(min(durs), 2) if durs else None,
                   intervals_shorter_than_4s=sum(d < 4 for d in durs))
        if not ev:
            fails.append('place_events.csv missing or empty')
        if not paired:
            fails.append('ENTER/EXIT events are not properly paired')
        if not stop:
            fails.append('no STOP event in place_events.csv')
        if not intervals:
            fails.append('no complete ENTER/EXIT interval recorded')
        if 'start_utc_ns' in cam and phys:
            outside = [e for e in phys if not cam['start_utc_ns'] <= int(e['host_utc_ns']) <= cam['end_utc_ns']]
            evs['events_outside_camera_range'] = len(outside)
            if outside:
                fails.append(f'{len(outside)} ENTER/EXIT events lie outside the camera time range')
        if evs['intervals_shorter_than_4s']:
            warns.append(f'{evs["intervals_shorter_than_4s"]} place intervals shorter than 4 s (few CORE frames)')
        lab = os.path.join(S, 'frame_place_labels_provisional.csv')
        if os.path.exists(lab):
            cnt = {}
            with open(lab, encoding='utf-8') as f:
                for r in csv.DictReader(f):
                    k = r['label_class'] + (':' + r['place_id'] if r['place_id'] else '')
                    cnt[k] = cnt.get(k, 0) + 1
            evs['label_frame_counts'] = cnt
            core_places = {k.split(':')[1] for k in cnt if k.startswith('CORE:')}
            missing_core = sorted(set(visits) - core_places)
            if missing_core:
                warns.append(f'places without any CORE frame: {missing_core}')
        out['place_events'] = evs

    # ---------------------------------------------------------------- stop console events
    sev = []
    sp2 = os.path.join(S, 'session_events.csv')
    if os.path.exists(sp2):
        with open(sp2, encoding='utf-8') as f:
            sev = list(csv.DictReader(f))
    alerts = [e['note'] for e in sev if e['event_type'] == 'ALERT']
    stop_ev = [e for e in sev if e['event_type'] == 'STOP']
    out['session_events'] = {'console_exit_code': args.console_exit, 'events': len(sev),
                             'markers': sum(e['event_type'] == 'MARK' for e in sev),
                             'alerts': alerts, 'stop_note': stop_ev[-1]['note'] if stop_ev else None}
    # route markers (digit keys): undone presses are excluded, nothing is re-ordered or inferred
    undone = {e['note'].split()[-1] for e in sev if e['event_type'] == 'UNDO' and e['note'].startswith('undo event')}
    marks = [e for e in sev if e['event_type'] == 'MARKER' and e['event_id'] not in undone]
    scene = load_json(os.path.join(S, 'scene.json'))
    scene_ids = [m['id'] for m in scene.get('markers', [])] if scene else []
    if scene:
        out['scene'] = {'scene_id': scene.get('scene_id'), 'display_name': scene.get('display_name'),
                        'markers': {m['id']: m.get('name', '') for m in scene.get('markers', [])},
                        'twins': scene.get('twins', []), 'planned_loops': scene.get('planned_loops')}
        if sev and not marks:
            warns.append('scene defines route markers but no marker key was pressed')
        if scene.get('names_pending'):
            out['scene']['names_pending'] = True
            warns.append('new scene: marker names not yet annotated - run extract_marker_frames.py and annotate')
    if marks:
        per = {i: 0 for i in scene_ids}
        for e in marks:
            per[e['marker_id']] = per.get(e['marker_id'], 0) + 1
        never = [i for i, c in per.items() if c == 0]
        if never:
            warns.append(f'markers never pressed: {never}')
        loops_done = max(int(e['loop']) for e in marks)
        if scene and scene.get('planned_loops') and loops_done < int(scene['planned_loops']):
            warns.append(f'only {loops_done} loops reached (planned {scene["planned_loops"]})')
        ooo = [e for e in marks if e['note'].startswith('out_of_order')]
        info = {'valid_presses': len(marks), 'undone': len(undone),
                'presses_per_marker': dict(sorted(per.items())),
                'loops_shown_to_operator': max(int(e['loop']) for e in marks),
                'out_of_order': [{'event_id': e['event_id'], 'marker': e['marker_id'], 'note': e['note']} for e in ooo]}
        if 'start_utc_ns' in cam:
            outside = [e['event_id'] for e in marks
                       if not cam['start_utc_ns'] <= int(e['host_utc_ns']) <= cam['end_utc_ns']]
            info['outside_camera_range'] = outside
            if outside:
                warns.append(f'{len(outside)} marker presses lie outside the camera time range')
        out['markers'] = info
        if ooo:
            warns.append(f'{len(ooo)} marker presses out of the expected order (check operator log): '
                         f'{[(e["event_id"], e["marker_id"]) for e in ooo][:8]}')
        counts = list(per.values())
        if len(counts) > 1 and max(counts) - min(counts) > 1:
            warns.append(f'uneven marker counts {dict(sorted(per.items()))}: some markers were missed or extra')
    if args.console_exit not in (0, None):
        fails.append(f'stop console exit code {args.console_exit}')
    if sev and not stop_ev:
        fails.append('no STOP event: the session was not ended with Q + Y')
    if alerts:
        warns.append(f'{len(alerts)} live alerts during recording: {alerts[:5]}')

    # ---------------------------------------------------------------- logs, metadata
    for name in ('camera_stderr.txt', 'wifi_stderr.txt', 'csi_stderr.txt'):
        p = os.path.join(S, name)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            with open(p, encoding='utf-8', errors='replace') as f:
                tail = f.read()[-600:]
            warns.append(f'{name} not empty: {tail.strip()[-200:]}')
    meta = load_json(os.path.join(S, 'capture_metadata.json')) or {}
    out['metadata'] = {k: meta.get(k) for k in ('acquisition_kind', 'power_at_start', 'power_at_end',
                                                 'loops_completed_reported', 'stop_method')}
    if meta.get('acquisition_kind') == 'formal' and 'AC' in str(meta.get('power_at_start', '')):
        fails.append('formal capture was not on battery power')
    stopf = load_json(os.path.join(S, 'STOP_REQUESTED'))
    out['stop_request'] = stopf

    out['status'] = 'FAIL' if fails else ('WARN' if warns else 'PASS')
    out['failures'], out['warnings'] = fails, warns
    out_path = os.path.join(S, args.output_name)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print(f'\n===== ACCEPTANCE: {out["status"]} =====')
    if 'span_s' in cam:
        print(f'camera : {cam["frames_in_csv"]} framesets ({cam.get("frames_with_depth", 0)} with depth), '
              f'{cam["span_s"]} s, {cam["mean_fps"]} fps, '
              f'frame-number skips {cam["frame_number_gaps"]} ({cam["frames_missing_by_number"]} missing), '
              f'repeats {cam["repeated_color_frame_numbers"]}, duplicates skipped {cam.get("duplicate_color_skipped")}, '
              f'dropped {cam.get("dropped_queue_full")}, write errors {cam.get("write_errors")}, '
              f'max queue {cam.get("max_queue_depth")}, PNG missing {cam["png_files_missing"]}, '
              f'stop={cam.get("stop_reason")}')
    print(f'wifi   : {wifi.get("scans")} scans, {wifi.get("updated")} updated, {wifi.get("failed")} failed, '
          f'stop={wifi.get("stop_reason")}')
    if 'csi' in out:
        c = out['csi']
        print(f'csi    : {c["records"]} records, anchor {c["anchor_records"]} '
              f'({c.get("anchor_rate_mean_per_s", "-")}/s, heard in {c.get("camera_seconds_with_anchor", "-")} of camera '
              f'seconds, RSSI median {c.get("anchor_rssi_median", "-")} dBm), lost {c["seq_gaps"]}, '
              f'stop={c["stop_reason"]}')
    if 'place_events' in out:
        e = out['place_events']
        print(f'places : {e["intervals"]} intervals {e["visits_per_place"]}, paired={e["enter_exit_paired"]}, '
              f'stop={e["stop_note"]}, labels={e.get("label_frame_counts")}')
    if 'markers' in out:
        mi = out['markers']
        print(f'markers: {mi["valid_presses"]} presses ({mi["undone"]} undone), per marker {mi["presses_per_marker"]}, '
              f'loops {mi["loops_shown_to_operator"]}, out of order {len(mi["out_of_order"])}')
    for x in fails:
        print('  FAIL:', x)
    for x in warns:
        print('  WARN:', x)
    print('written', out_path)


if __name__ == '__main__':
    main()
