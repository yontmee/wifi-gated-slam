"""Export RTAB-Map replay inputs from WiFi JSON and an optional rectified stella run."""

import argparse
import csv
import gzip
import json
import re
from pathlib import Path


GATE_CONFIG = {
    "keep_db": 6,
    "reject_db": 12,
    "min_common": 20,
    "max_read_age_s": 3,
    "max_observation_age_s": 5,
}
CAMERA_KEYS = ("fx", "fy", "cx", "cy", "depthmap_factor")


def read_rectified_run(run):
    camera = {}
    for line in (run / "camera.yaml").read_text(encoding="utf-8").splitlines():
        key, separator, value = line.strip().partition(":")
        if separator and key in CAMERA_KEYS:
            camera[key] = float(value.split("#", 1)[0])
    calibration = " ".join(str(camera[key]) for key in CAMERA_KEYS)
    image_root = (run / "rectified_camera").resolve()
    frames = []
    with (run / "frames.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            rgb = (image_root / row["frame_filename"]).resolve()
            depth = image_root / "depth" / rgb.name
            if not rgb.is_relative_to(image_root) or not rgb.is_file() or not depth.is_file():
                raise ValueError(f"missing rectified RGB-D pair for {row['frame_filename']}")
            if re.search(r"\s", str(rgb)) or re.search(r"\s", str(depth)):
                raise ValueError("RTAB-Map replay image paths may not contain whitespace")
            timestamp = float(row["timestamp_s"])
            frames.append((timestamp, rgb, depth))
    if not frames:
        raise ValueError(f"no frame rows in {run / 'frames.csv'}")
    return calibration, frames


def write_wifi(out, wifi):
    with (out / "wifi.txt").open("w", encoding="utf-8") as file:
        file.write(f"F {len(wifi['frames'])}\n")
        for timestamp, _, signature in wifi["frames"]:
            file.write(f"{timestamp!r} {signature}\n")
        file.write(f"S {len(wifi['signatures'])}\n")
        for index, scan in enumerate(wifi["signatures"]):
            rss = scan["rssi"]
            pairs = " ".join(f"{bssid} {value!r}" for bssid, value in rss.items())
            file.write(f"{index} {int(scan['available'])} {len(rss)} {pairs}\n")
    with (out / "expected.txt").open("w", encoding="utf-8") as file:
        for row in wifi.get("expected", []):
            file.write(f"{row['q']!r} {row['c']!r} {row['common']} {int(row['admit'])}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wifi", type=Path, help="WiFi JSON or gzip-compressed JSON")
    parser.add_argument("out", type=Path, help="new directory for the replay inputs")
    parser.add_argument("--stella-run", type=Path, help="rectified RGB-D run for image-based replay")
    args = parser.parse_args()

    open_wifi = gzip.open if args.wifi.suffix == ".gz" else open
    with open_wifi(args.wifi, "rt", encoding="utf-8") as file:
        wifi = json.load(file)
    if any(wifi["config"].get(key) != value for key, value in GATE_CONFIG.items()):
        parser.error("WiFi gate parameters differ from the paper's configuration")
    calibration = None
    if args.stella_run is not None:
        calibration, frames = read_rectified_run(args.stella_run)
        wifi_timestamps = {row[0] for row in wifi["frames"]}
        missing = next((t for t, _, _ in frames if t not in wifi_timestamps), None)
        if missing is not None:
            parser.error(f"frame {missing:.17g} is absent from the WiFi timestamp index")

    args.out.mkdir(parents=True)
    write_wifi(args.out, wifi)
    if calibration is not None:
        (args.out / "camera.txt").write_text(calibration + "\n", encoding="utf-8")
        with (args.out / "frames.txt").open("w", encoding="utf-8") as file:
            for timestamp, rgb, depth in frames:
                file.write(f"{timestamp!r} {rgb} {depth}\n")


if __name__ == "__main__":
    main()
