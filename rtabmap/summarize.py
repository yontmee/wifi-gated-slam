"""Recompute the thesis's RTAB-Map Table 5.2 and pair-level exact McNemar tests."""

import argparse
import csv
from collections import defaultdict
from math import comb
from pathlib import Path
import re


CONDITIONS = {"off": "V-off", "g2": "G2", "casc": "Cascade"}
PAIR_NAME = re.compile(r"M_(.+)_to_(.+)_(off|g2|casc)_(\d+)")
REOPENED_NAME = re.compile(r"AR_(off|g2|casc)_(\d+)")


def read_table(path, pattern):
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            match = pattern.fullmatch(row["run"])
            if match is None:
                raise ValueError(f"unrecognized run identifier in {path}: {row['run']}")
            yield match.groups(), row


def pair_runs(data, files):
    runs = defaultdict(dict)
    for filename in files:
        for (first, second, condition, repeat), row in read_table(data / filename, PAIR_NAME):
            repeats = runs[first, second, condition]
            number = int(repeat)
            if number in repeats:
                raise ValueError(f"duplicate run {row['run']}")
            repeats[number] = row
    return runs


def wrong_floor(row):
    return int(row["g_xfloor"]) > 0


def fraction(rows, predicate=wrong_floor):
    return f"{sum(predicate(row) for row in rows)}/{len(rows)}"


def print_mcnemar(pairs, failing_off, failing_other, name):
    off_only = len(failing_off - failing_other)
    other_only = len(failing_other - failing_off)
    n = off_only + other_only
    probability = min(1, 2 * sum(comb(n, k) for k in range(min(off_only, other_only) + 1)) / 2**n)
    print(f"V-off vs {name} ({pairs} ordered pairs): {off_only} vs {other_only} discordant, p={probability:g}")


def print_table(data):
    matrix = pair_runs(data, ["matrix-runs.csv", "cascade-runs.csv"])
    repeats = pair_runs(data, ["repeat-runs.csv"])
    reopened = defaultdict(dict)
    for (condition, order), row in read_table(data / "reopened-runs.csv", REOPENED_NAME):
        if order in reopened[condition]:
            raise ValueError(f"duplicate reopened order {row['run']}")
        reopened[condition][order] = row

    pairs = {(first, second) for first, second, _ in matrix}
    cross = {pair for pair in pairs if pair[0][:2] != pair[1][:2]}
    same = pairs - cross
    if (len(cross), len(same)) != (80, 30):
        raise ValueError("expected 80 cross-floor and 30 same-floor ordered pairs")
    failing = {
        condition: {pair for pair in cross if any(map(wrong_floor, matrix[pair + (condition,)].values()))}
        for condition in CONDITIONS
    }
    selected = failing["off"]
    if len(selected) != 7:
        raise ValueError("expected seven V-off failing pairs in the selected repeats")

    print("| Condition | Cross-floor runs | Cross-floor pairs | Selected repeats | Reopened orders | Same-floor connected |")
    print("|---|---:|---:|---:|---:|---:|")
    for condition, title in CONDITIONS.items():
        initial = [row for pair in cross for row in matrix[pair + (condition,)].values()]
        repeated = [row for pair in selected for row in repeats[pair + (condition,)].values()]
        same_floor = [row for pair in same for row in matrix[pair + (condition,)].values()]
        if (
            any(set(matrix[pair + (condition,)]) != {1, 2, 3} for pair in pairs)
            or any(set(repeats[pair + (condition,)]) != set(range(4, 14)) for pair in selected)
            or set(map(int, reopened[condition])) != set(range(1, 21))
        ):
            raise ValueError(f"incomplete run identifiers for {title}")
        counts = (
            fraction(initial),
            f"{len(failing[condition])}/{len(cross)}",
            fraction(repeated),
            fraction(list(reopened[condition].values())),
            fraction(same_floor, lambda row: int(row["g_inter_same"]) > 0),
        )
        print("| " + " | ".join((title, *counts)) + " |")
    print()
    for condition in ("g2", "casc"):
        print_mcnemar(len(cross), selected, failing[condition], CONDITIONS[condition])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", nargs="?", type=Path, default=Path(__file__).resolve().parents[1] / "data/rtabmap")
    print_table(parser.parse_args().data)
