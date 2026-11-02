# -*- coding: utf-8 -*-
"""Stop console with live monitoring (Windows). Runs in the foreground while D455 and WiFi record.

  - every second shows elapsed time, framesets, write queue, dropped frames, WiFi scans
  - ALERT (red text + beep, repeated every 10 s) if the camera heartbeat is older than --camera-stale s,
    the WiFi heartbeat older than --wifi-stale s, a process exited unexpectedly, or frames were dropped
  - with --csi-pid (CSI recorded): shows the anchor packet rate; ALERT if the CSI logger stops (heartbeat older
    than --csi-stale s, or process exited, e.g. receiver unplugged). A low anchor rate is NOT an alert (expected
    far from the anchor); the CSI part of the status line just turns yellow below 20 packets/s.
  - keeps Windows from sleeping / turning the display off while recording
  - keys:  1..N = arrived at route marker M1..MN (N = --markers, default 6)
           M    = generic marker without an ID
           U    = undo the last marker press (writes an UNDO event; nothing is deleted)
           Q then Y = END THE SESSION (writes the stop file; D455 and WiFi finish and save)
  - marker presses are recorded exactly as pressed; a press that does not follow the expected order
    M1 -> M2 -> ... -> MN -> M1 is still recorded, flagged with note "out_of_order", and shown in yellow.

session_events.csv: event_id, event_type (START/MARKER/MARK/UNDO/ALERT/STOP), marker_id, loop,
                    host_utc_ns, host_monotonic_ns, note
  loop = loop counter shown to the operator (starts at 1, +1 each time M1 follows MN); display aid only.
  UNDO: note = "undo event <id>" of the marker press it cancels.
Exit code 0 after a confirmed Q.
"""
import argparse
import csv
import ctypes
import json
import msvcrt
import os
import time
import winsound

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
STILL_ACTIVE = 259
RED, GREEN, YELLOW, RESET = '\033[91m', '\033[92m', '\033[93m', '\033[0m'


def alive(pid):
    if not pid:
        return None
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == STILL_ACTIVE


def read_json(p):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--session-dir', required=True)
    ap.add_argument('--stop-file', required=True)
    ap.add_argument('--camera-pid', type=int, default=0)
    ap.add_argument('--wifi-pid', type=int, default=0)
    ap.add_argument('--camera-stale', type=float, default=5.0)
    ap.add_argument('--wifi-stale', type=float, default=20.0)
    ap.add_argument('--csi-pid', type=int, default=0, help='CSI logger process; 0 = CSI not recorded')
    ap.add_argument('--csi-stale', type=float, default=5.0)
    ap.add_argument('--markers', type=int, default=6, help='number of route markers (keys 1..N, N <= 9)')
    ap.add_argument('--scene-file', default='', help='scene.json; marker names are shown to the operator')
    args = ap.parse_args()
    names = {}
    if args.scene_file:
        sc = read_json(args.scene_file)
        if sc and sc.get('markers'):
            names = {int(m['id'][1:]): m.get('name', '') for m in sc['markers']}
            args.markers = len(sc['markers'])
    args.markers = max(1, min(9, args.markers))
    label = lambda k: f'M{k} {names.get(k, "")}'.strip()
    os.system('')                                   # enable ANSI colours in the Windows console
    kernel = ctypes.windll.kernel32
    kernel.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    S = args.session_dir
    cam_status = os.path.join(S, 'camera', 'status.json')
    wifi_status = os.path.join(S, 'wifi_status.json')
    csi_status = os.path.join(S, 'csi_status.json')
    ev_path = os.path.join(S, 'session_events.csv')
    if os.path.exists(ev_path):
        raise SystemExit(f'refusing to overwrite {ev_path}')

    t0 = time.time()
    f = open(ev_path, 'w', newline='', encoding='utf-8')
    w = csv.writer(f)
    w.writerow(['event_id', 'event_type', 'marker_id', 'loop', 'host_utc_ns', 'host_monotonic_ns', 'note'])
    eid = [0]
    mk = {'last': 0, 'loop': 1, 'history': []}     # history: (event_id, marker, last_before, loop_before)

    def log(kind, note='', marker='', loop=''):
        utc = time.time_ns()
        w.writerow([eid[0], kind, marker, loop, utc, time.perf_counter_ns(), note])
        f.flush()
        eid[0] += 1
        return utc

    def expected():
        return mk['last'] % args.markers + 1 if mk['last'] else 1

    def press_marker(k):
        exp = expected()
        before = (mk['last'], mk['loop'])
        if k == 1 and mk['last'] == args.markers:
            mk['loop'] += 1
        note = '' if k == exp else f'out_of_order (expected M{exp})'
        ev = eid[0]
        log('MARKER', note, f'M{k}', mk['loop'])
        mk['history'].append((ev, k, *before))
        mk['last'] = k
        colour = YELLOW if note else GREEN
        print('\n' + colour + f'  {label(k)} recorded (loop {mk["loop"]})' +
              (f'  !! expected {label(exp)} - recorded as pressed; press U if it was a mistake' if note else
               f'  -> next: {label(expected())}') + RESET, flush=True)

    def undo():
        if not mk['history']:
            print('\n  nothing to undo', flush=True)
            return
        ev, k, last_before, loop_before = mk['history'].pop()
        log('UNDO', f'undo event {ev}', f'M{k}')
        mk['last'], mk['loop'] = last_before, loop_before
        print('\n' + YELLOW + f'  marker M{k} (event {ev}) undone' + RESET, flush=True)

    log('START')
    print(f'Keys: 1-{args.markers} = arrived at M1-M{args.markers} | U = undo last marker | M = marker without ID | '
          f'Q then Y = END SESSION', flush=True)
    if names:
        print('Markers: ' + '  '.join(f'[{k}] {label(k)}' for k in range(1, args.markers + 1)), flush=True)
    last_alert, active_alerts, last_dropped = 0.0, set(), 0
    last_cs = last_ws = last_xs = None
    csi_prev = None                                 # (time, anchor_records) of the previous status read
    csi_rate = 0.0
    try:
        while True:
            now = time.time()
            # a read can fail while the logger is replacing the file; keep the last good heartbeat instead of
            # treating one failed read as "no heartbeat since start" (gave false CAMERA/WIFI alerts)
            cs, ws = read_json(cam_status) or last_cs, read_json(wifi_status) or last_ws
            last_cs, last_ws = cs, ws
            xs = (read_json(csi_status) or last_xs) if args.csi_pid else None
            last_xs = xs
            problems = []
            cam_age = (time.time_ns() - cs['host_utc_ns']) / 1e9 if cs else now - t0
            wifi_age = (time.time_ns() - ws['host_utc_ns']) / 1e9 if ws else now - t0
            if cam_age > args.camera_stale and now - t0 > 8:
                problems.append(f'CAMERA: no new frames for {cam_age:.0f}s')
            if wifi_age > args.wifi_stale and now - t0 > 15:
                problems.append(f'WIFI: no scan for {wifi_age:.0f}s')
            if alive(args.camera_pid) is False:
                problems.append('CAMERA PROCESS HAS EXITED')
            if alive(args.wifi_pid) is False:
                problems.append('WIFI PROCESS HAS EXITED')
            if args.csi_pid:
                csi_age = (time.time_ns() - xs['host_utc_ns']) / 1e9 if xs else now - t0
                if csi_age > args.csi_stale and now - t0 > 8:
                    problems.append(f'CSI: logger silent for {csi_age:.0f}s (receiver unplugged?)')
                if alive(args.csi_pid) is False:
                    problems.append('CSI PROCESS HAS EXITED')
                if xs and 'anchor_records' in xs:
                    if csi_prev and xs['host_utc_ns'] > csi_prev[0]:
                        csi_rate = (xs['anchor_records'] - csi_prev[1]) / ((xs['host_utc_ns'] - csi_prev[0]) / 1e9)
                    if not csi_prev or xs['host_utc_ns'] > csi_prev[0]:
                        csi_prev = (xs['host_utc_ns'], xs['anchor_records'])
            dropped = cs.get('dropped_queue_full', 0) if cs else 0
            if dropped > last_dropped:
                problems.append(f'CAMERA DROPPED FRAMES: {dropped} so far (write queue full)')
                last_dropped = dropped
            for p in problems:
                if p not in active_alerts:
                    log('ALERT', p)
            active_alerts = set(problems)
            if problems and now - last_alert >= 10:
                last_alert = now
                print('\n' + RED + '!!! ALERT: ' + ' | '.join(problems) + RESET, flush=True)
                try:
                    winsound.Beep(1200, 400)
                    winsound.Beep(800, 400)
                except RuntimeError:
                    pass
            el = now - t0
            line = (f'\r[{int(el // 60):02d}:{int(el % 60):02d}] '
                    f'frames {cs["framesets"] if cs else 0:>6}  queue {cs["queue"] if cs and "queue" in cs else 0:>3}  '
                    f'dropped {dropped}  | WiFi scans {ws["scans"] if ws and "scans" in ws else 0:>4} '
                    f'(last fresh {ws.get("last_fresh", "-") if ws else "-"})  | loop {mk["loop"]} next M{expected()}  ')
            base = RED if problems else GREEN
            if args.csi_pid:
                rssi = xs.get('anchor_last_rssi') if xs else None
                csi_txt = f'| CSI anchor {csi_rate:5.0f}/s {rssi if rssi is not None else "-":>4} dBm  '
                line += (YELLOW if csi_rate < 20 and not problems else base) + csi_txt
            print(base + line + RESET, end='', flush=True)

            t_wait = time.time() + 1.0
            while time.time() < t_wait:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch().upper()
                    if ch.isdigit() and 1 <= int(ch) <= args.markers:
                        press_marker(int(ch))
                    elif ch == 'U':
                        undo()
                    elif ch == 'M':
                        log('MARK')
                        print('\n  marker recorded', flush=True)
                    elif ch == 'Q':
                        print('\n' + YELLOW + '  Press Y to END THE SESSION (D455 + WiFi stop and save); '
                              'any other key cancels.' + RESET, flush=True)
                        if msvcrt.getwch().upper() == 'Y':
                            utc = log('STOP', 'operator_Q')
                            with open(args.stop_file, 'w', encoding='utf-8') as sf:
                                json.dump({'reason': 'operator_Q', 'host_utc_ns': utc}, sf)
                            print('  stop signal sent - D455, WiFi' + (' and CSI' if args.csi_pid else '') +
                                  ' are finishing and saving...', flush=True)
                            return
                        print('  cancelled - still recording', flush=True)
                time.sleep(0.05)
    finally:
        f.close()
        kernel.SetThreadExecutionState(ES_CONTINUOUS)   # allow sleep again


if __name__ == '__main__':
    main()
