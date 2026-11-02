# -*- coding: utf-8 -*-
"""WiFi RSSI logger for Windows (Native WiFi API; RSSI in dBm, not netsh percentages).

Usage:
  python wifi_logger.py --output <session>/wifi_scans.csv --stop-file <session>/STOP_REQUESTED
                        [--interval 3] [--max-seconds 1800] [--session-id ID]

Starts a scan every --interval seconds (or immediately after the previous one completes, if that
takes longer) until the stop file appears (normal), --max-seconds passes (safety timeout) or
--count scans were made (0 = no limit). Scan completion is detected with the Windows
scan-complete/scan-fail notifications; if Windows ignores a request (no notification within
--retry-after seconds) the request is re-sent instead of waiting for the full --scan-timeout.

wifi_scans.csv - one row per BSSID per scan (all rows returned by Windows, fresh or cached):
  session_id, scan_id
  timestamp           seconds (host UTC) when the results were READ from Windows (= read_utc_ns / 1e9)
  request_utc_ns      when WlanScan was requested
  read_utc_ns         when the BSS list was read
  entry_utc_ns        when Windows last updated THIS entry (ullHostTimestamp)
  fresh               1 if entry_utc_ns >= request_utc_ns, i.e. observed by this scan; 0 = cached copy
  scan_updated        1 if the scan completed and returned >= --min-fresh (3) fresh entries
                      (files from versions before 2026-10-27 19:30 used ">= 50 % fresh", which under-counts
                      real scans while walking; re-derive from wifi_scan_log.csv n_fresh/notification)
  bssid, ssid, rssi_dbm, link_quality, center_freq_khz, frequency_mhz (= center_freq_khz / 1000), phy_type
  host_monotonic_ns   perf_counter_ns() at read time (this PC only)
Use only fresh=1 rows as independent RSSI observations; cached rows are kept for transparency.

wifi_scan_log.csv - one row per scan (also failed ones):
  scan_id, request_utc_ns, read_utc_ns, request_monotonic_ns, scan_rc, n_entries, n_fresh, scan_updated, error,
  complete_utc_ns (notification time, empty if none), notification (complete/fail/timeout),
  fail_reason (WLAN_REASON_CODE of a scan_fail), requests (WlanScan calls incl. re-sends)
  request_utc_ns is the time of the FIRST request of the scan; fresh is measured against it.

On Windows 11 24H2+, enable Settings > Privacy & security > Location >
"Let desktop apps access your location", otherwise BSSIDs are hidden.
Exit code: 0 = clean shutdown, 1 = could not open the WLAN interface.
"""
import argparse
import csv
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes

FILETIME_UNIX_OFFSET = 116444736000000000
WLAN_NOTIFICATION_SOURCE_ACM = 0x08
ACM_SCAN_COMPLETE, ACM_SCAN_FAIL = 7, 8


class GUID(ctypes.Structure):
    _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD),
                ('Data3', wintypes.WORD), ('Data4', ctypes.c_ubyte * 8)]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [('InterfaceGuid', GUID), ('strInterfaceDescription', ctypes.c_wchar * 256),
                ('isState', ctypes.c_int)]


class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [('dwNumberOfItems', wintypes.DWORD), ('dwIndex', wintypes.DWORD),
                ('InterfaceInfo', WLAN_INTERFACE_INFO * 1)]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [('uSSIDLength', wintypes.ULONG), ('ucSSID', ctypes.c_ubyte * 32)]


class WLAN_RATE_SET(ctypes.Structure):
    _fields_ = [('uRateSetLength', wintypes.ULONG), ('usRateSet', wintypes.USHORT * 126)]


class WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [('dot11Ssid', DOT11_SSID), ('uPhyId', wintypes.ULONG),
                ('dot11Bssid', ctypes.c_ubyte * 6), ('dot11BssType', ctypes.c_int),
                ('dot11BssPhyType', ctypes.c_int), ('lRssi', wintypes.LONG),
                ('uLinkQuality', wintypes.ULONG), ('bInRegDomain', ctypes.c_ubyte),
                ('usBeaconPeriod', wintypes.USHORT), ('ullTimestamp', ctypes.c_ulonglong),
                ('ullHostTimestamp', ctypes.c_ulonglong), ('usCapabilityInformation', wintypes.USHORT),
                ('ulChCenterFrequency', wintypes.ULONG), ('wlanRateSet', WLAN_RATE_SET),
                ('ulIeOffset', wintypes.ULONG), ('ulIeSize', wintypes.ULONG)]


class WLAN_BSS_LIST(ctypes.Structure):
    _fields_ = [('dwTotalSize', wintypes.DWORD), ('dwNumberOfItems', wintypes.DWORD),
                ('wlanBssEntries', WLAN_BSS_ENTRY * 1)]


def write_status(path, d):
    """Heartbeat for the stop console. Must never stop the recording: all errors are swallowed."""
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(d, f)
        try:
            os.replace(tmp, path)
        except OSError:                      # some file systems refuse the atomic replace
            with open(path, 'w') as f:
                json.dump(d, f)
            os.remove(tmp)
    except OSError:
        pass


class WLAN_NOTIFICATION_DATA(ctypes.Structure):
    _fields_ = [('NotificationSource', wintypes.DWORD), ('NotificationCode', wintypes.DWORD),
                ('InterfaceGuid', GUID), ('dwDataSize', wintypes.DWORD), ('pData', ctypes.c_void_p)]


NOTIFY_CB = ctypes.WINFUNCTYPE(None, ctypes.POINTER(WLAN_NOTIFICATION_DATA), ctypes.c_void_p)


class Wlan:
    def __init__(self, iface_index):
        self.api = ctypes.WinDLL('wlanapi.dll')
        self.h = wintypes.HANDLE()
        ver = wintypes.DWORD()
        if self.api.WlanOpenHandle(2, None, ctypes.byref(ver), ctypes.byref(self.h)):
            raise OSError('WlanOpenHandle failed')
        p = ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)()
        if self.api.WlanEnumInterfaces(self.h, None, ctypes.byref(p)):
            raise OSError('WlanEnumInterfaces failed')
        n = p.contents.dwNumberOfItems
        if n == 0:
            raise OSError('no WLAN interface')
        arr = ctypes.cast(ctypes.byref(p.contents.InterfaceInfo), ctypes.POINTER(WLAN_INTERFACE_INFO * n)).contents
        self.guid = GUID.from_buffer_copy(arr[iface_index].InterfaceGuid)
        self.desc = arr[iface_index].strInterfaceDescription
        self.api.WlanFreeMemory(p)
        # scan-complete / scan-fail notifications (callback runs on a Windows thread pool thread)
        self.done = threading.Event()
        self.last = {}
        self._cb = NOTIFY_CB(self._on_notify)          # keep a reference, or it is garbage-collected
        prev = wintypes.DWORD()
        self.notify_ok = self.api.WlanRegisterNotification(
            self.h, WLAN_NOTIFICATION_SOURCE_ACM, True, self._cb, None, None, ctypes.byref(prev)) == 0

    def _on_notify(self, pdata, _ctx):
        d = pdata.contents
        if d.NotificationSource != WLAN_NOTIFICATION_SOURCE_ACM or d.NotificationCode not in (ACM_SCAN_COMPLETE,
                                                                                                ACM_SCAN_FAIL):
            return
        if bytes(d.InterfaceGuid) != bytes(self.guid):
            return
        reason = ''
        if d.NotificationCode == ACM_SCAN_FAIL and d.pData and d.dwDataSize >= 4:
            reason = ctypes.cast(d.pData, ctypes.POINTER(wintypes.DWORD)).contents.value
        self.last = {'kind': 'complete' if d.NotificationCode == ACM_SCAN_COMPLETE else 'fail',
                     'utc_ns': time.time_ns(), 'reason': reason}
        self.done.set()

    def scan(self):
        return self.api.WlanScan(self.h, ctypes.byref(self.guid), None, None, None)

    def entries(self):
        p = ctypes.POINTER(WLAN_BSS_LIST)()
        rc = self.api.WlanGetNetworkBssList(self.h, ctypes.byref(self.guid), None, 3, False, None, ctypes.byref(p))
        if rc:
            raise OSError(f'WlanGetNetworkBssList rc={rc}')
        n = p.contents.dwNumberOfItems
        rows = []
        if n:
            arr = ctypes.cast(ctypes.byref(p.contents.wlanBssEntries), ctypes.POINTER(WLAN_BSS_ENTRY * n)).contents
            for e in arr:
                ht = e.ullHostTimestamp
                rows.append({
                    'bssid': ':'.join('%02x' % b for b in e.dot11Bssid),
                    'ssid': bytes(e.dot11Ssid.ucSSID[:e.dot11Ssid.uSSIDLength]).decode('utf-8', 'replace'),
                    'rssi_dbm': e.lRssi, 'link_quality': e.uLinkQuality,
                    'center_freq_khz': e.ulChCenterFrequency,
                    'frequency_mhz': '%.3f' % (e.ulChCenterFrequency / 1000.0),
                    'phy_type': e.dot11BssPhyType,
                    'entry_utc_ns': (ht - FILETIME_UNIX_OFFSET) * 100 if ht > FILETIME_UNIX_OFFSET else 0,
                })
        self.api.WlanFreeMemory(p)
        return rows

    def close(self):
        if self.notify_ok:
            self.api.WlanRegisterNotification(self.h, 0, True, None, None, None, None)
        self.api.WlanCloseHandle(self.h, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--scan-log', default='', help='default: wifi_scan_log.csv next to --output')
    ap.add_argument('--session-id', default='')
    ap.add_argument('--interval', type=float, default=1.0,
                    help='seconds between scan starts; if a scan takes longer, the next starts right after it')
    ap.add_argument('--scan-timeout', type=float, default=8.0, help='max seconds to wait for one scan')
    ap.add_argument('--retry-after', type=float, default=4.0,
                    help='re-send the request if no scan notification arrived after this many seconds')
    ap.add_argument('--max-requests', type=int, default=3, help='WlanScan calls per scan incl. re-sends')
    ap.add_argument('--min-fresh', type=int, default=3, help='fresh entries needed for scan_updated=1')
    ap.add_argument('--max-seconds', type=float, default=1800, help='safety timeout')
    ap.add_argument('--count', type=int, default=0, help='0 = unlimited')
    ap.add_argument('--stop-file', default='')
    ap.add_argument('--iface', type=int, default=0)
    args = ap.parse_args()
    out_dir = os.path.dirname(os.path.abspath(args.output))
    scan_log = args.scan_log or os.path.join(out_dir, 'wifi_scan_log.csv')
    for pth in (args.output, scan_log):
        if os.path.exists(pth):
            raise SystemExit(f'refusing to overwrite {pth}')
    stop_requested = lambda: bool(args.stop_file) and os.path.exists(args.stop_file)

    try:
        wl = Wlan(args.iface)
    except OSError as ex:
        print('WIFI START FAILED:', ex, flush=True)
        raise SystemExit(1)
    print('WiFi interface:', wl.desc, '| scan notifications:', 'on' if wl.notify_ok else 'OFF (polling)', flush=True)
    status_path = os.path.join(out_dir, 'wifi_status.json')   # heartbeat for the stop console
    fields = ['session_id', 'scan_id', 'timestamp', 'request_utc_ns', 'read_utc_ns', 'entry_utc_ns', 'fresh',
              'scan_updated', 'bssid', 'ssid', 'rssi_dbm', 'link_quality', 'center_freq_khz', 'frequency_mhz',
              'phy_type', 'host_monotonic_ns']
    stats = {'scans': 0, 'updated': 0, 'failed': 0}
    t_start = time.time()
    stop_reason = 'max_seconds_timeout'
    with open(args.output, 'w', newline='', encoding='utf-8') as f, \
            open(scan_log, 'w', newline='', encoding='utf-8') as fl:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        wlog = csv.writer(fl)
        wlog.writerow(['scan_id', 'request_utc_ns', 'read_utc_ns', 'request_monotonic_ns', 'scan_rc',
                       'n_entries', 'n_fresh', 'scan_updated', 'error', 'complete_utc_ns', 'notification',
                       'fail_reason', 'requests'])
        next_start = time.time()
        scan_id = 0
        stats['requests'] = 0
        try:
            while True:
                while time.time() < next_start and not stop_requested():
                    time.sleep(0.2)
                if stop_requested():
                    stop_reason = 'stop_file'
                    break
                if time.time() - t_start >= args.max_seconds:
                    break
                if args.count and scan_id >= args.count:
                    stop_reason = 'count'
                    break
                next_start = time.time() + args.interval
                rows, err, fresh = [], '', 0
                note, complete_ns, reason = 'timeout', '', ''
                t0 = time.time()
                wl.done.clear()
                req, req_mono = time.time_ns(), time.perf_counter_ns()
                rc, requests, last_req = wl.scan(), 1, time.time()
                try:
                    if wl.notify_ok:
                        # wait for scan-complete/fail; re-send if Windows silently ignored the request
                        while time.time() - t0 < args.scan_timeout:
                            remaining = args.scan_timeout - (time.time() - t0)
                            wait = remaining if requests >= args.max_requests else \
                                min(args.retry_after - (time.time() - last_req), remaining)
                            if wait > 0 and wl.done.wait(wait):
                                note, complete_ns, reason = wl.last['kind'], wl.last['utc_ns'], wl.last['reason']
                                break
                            if requests < args.max_requests and time.time() - last_req >= args.retry_after:
                                wl.done.clear()
                                rc, last_req = wl.scan(), time.time()   # keep req = FIRST request time
                                requests += 1
                        rows = wl.entries()
                        fresh = sum(r['entry_utc_ns'] >= req for r in rows)
                    else:
                        time.sleep(1.5)
                        while True:  # fallback: poll until >= half of the entries were updated by this scan
                            rows = wl.entries()
                            fresh = sum(r['entry_utc_ns'] >= req for r in rows)
                            if (rows and fresh >= 0.5 * len(rows)) or time.time() - t0 >= args.scan_timeout:
                                note = 'polled'
                                break
                            time.sleep(0.5)
                except OSError as ex:
                    err = str(ex)
                stats['requests'] += requests
                got, got_mono = time.time_ns(), time.perf_counter_ns()
                # A scan counts as updated if it completed and returned >= min_fresh entries observed by it.
                # (Not a share of all entries: while walking, Windows keeps APs cached from earlier places,
                # so the list grows and a real scan can have < 50 % fresh entries.)
                updated = int(note in ('complete', 'polled') and fresh >= args.min_fresh)
                failed = bool(err) or rc != 0 or note == 'fail'
                stats['scans'] += 1
                stats['updated'] += updated
                stats['failed'] += int(failed)
                for r in rows:
                    r.update(session_id=args.session_id, scan_id=scan_id, timestamp='%.6f' % (got / 1e9),
                             request_utc_ns=req, read_utc_ns=got, fresh=int(r['entry_utc_ns'] >= req),
                             scan_updated=updated, host_monotonic_ns=got_mono)
                    w.writerow(r)
                wlog.writerow([scan_id, req, got, req_mono, rc, len(rows), fresh, updated, err,
                               complete_ns, note, reason, requests])
                f.flush()
                fl.flush()
                print(f'scan {scan_id}: {len(rows)} BSSIDs, {fresh} fresh, updated={updated}, {note}, '
                      f'requests={requests}, rc={rc} {err}', flush=True)
                write_status(status_path, {'host_utc_ns': got, 'scans': scan_id + 1, 'last_fresh': fresh,
                                           'last_updated': updated, **stats})
                scan_id += 1
        except KeyboardInterrupt:
            stop_reason = 'ctrl_c'
    wl.close()
    meta = {'interface': wl.desc, 'stop_reason': stop_reason, 'start_utc_ns': int(t_start * 1e9),
            'stop_utc_ns': time.time_ns(), 'settings': vars(args), **stats,
            'timestamp_definition': 'timestamp = read_utc_ns / 1e9 (time results were read from Windows)'}
    with open(os.path.join(out_dir, 'wifi_meta.json'), 'w', encoding='utf-8') as fm:
        json.dump(meta, fm, ensure_ascii=False, indent=2)
    write_status(status_path, {'host_utc_ns': time.time_ns(), 'finished': True, 'stop_reason': stop_reason, **stats})
    print(f'WiFi done: reason={stop_reason} scans={stats["scans"]} updated={stats["updated"]} '
          f'failed={stats["failed"]}', flush=True)


if __name__ == '__main__':
    main()
