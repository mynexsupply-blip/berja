#!/usr/bin/env python3
"""Build a local, stratified BERJA relevance-review cohort from exported CSV pages."""
import argparse
import csv
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

DECISIONS = {"relevant", "irrelevant", "review"}


def parse_time(value, line):
    value = (value or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except ValueError as exc:
        raise ValueError(f"Line {line}: invalid ISO timestamp") from exc


def load_exports(paths, mode):
    rows = {}
    columns = None
    for path in paths:
        with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise ValueError(f"{path}: missing CSV header")
            current_columns = list(reader.fieldnames)
            if columns is None:
                columns = current_columns
            elif current_columns != columns:
                raise ValueError(f"{path}: CSV columns do not match other input files")
            required = {"case_id", "rank", "priority", "source", "feedback", "label"}
            if mode == "ai":
                required.update({"ai_decision", "ai_evaluated_at", "ai_policy_updated_at"})
            missing = required - set(current_columns)
            if missing:
                raise ValueError(f"{path}: missing columns: " + ", ".join(sorted(missing)))
            for line, row in enumerate(reader, start=2):
                case_id = (row.get("case_id") or "").strip()
                if not case_id:
                    raise ValueError(f"{path}, line {line}: empty case_id")
                if case_id in rows:
                    if rows[case_id] != row:
                        raise ValueError(f"Duplicate case_id {case_id!r} has conflicting exports")
                    continue
                if mode == "ranking" and (row.get("feedback") or "").strip():
                    continue
                if mode == "ai":
                    decision = (row.get("ai_decision") or "").strip().lower()
                    evaluated = parse_time(row.get("ai_evaluated_at"), line)
                    policy = parse_time(row.get("ai_policy_updated_at"), line)
                    if decision not in DECISIONS or not evaluated or (policy and evaluated < policy):
                        continue
                row["label"] = ""
                rows[case_id] = row
    if not rows:
        raise ValueError("No eligible rows found in the supplied exports")
    return columns, list(rows.values())


def allocate(groups, size):
    total = sum(len(items) for items in groups.values())
    target = min(size, total)
    exact = {key: target * len(items) / total for key, items in groups.items()}
    quotas = {key: min(len(groups[key]), int(value)) for key, value in exact.items()}
    remaining = target - sum(quotas.values())
    order = sorted(groups, key=lambda key: (-(exact[key] - int(exact[key])), str(key)))
    while remaining:
        changed = False
        for key in order:
            if quotas[key] < len(groups[key]):
                quotas[key] += 1
                remaining -= 1
                changed = True
                if remaining == 0:
                    break
        if not changed:
            break
    return quotas


def select(rows, mode, size, seed):
    strata = defaultdict(list)
    for row in rows:
        if mode == "ranking":
            key = (row.get("priority") or "unknown", row.get("source") or "unknown")
        else:
            key = (row.get("ai_decision") or "unknown", row.get("source") or "unknown")
        strata[key].append(row)
    quotas = allocate(strata, size)
    rng = random.Random(seed)
    chosen = []
    for key in sorted(strata):
        candidates = strata[key][:]
        rng.shuffle(candidates)
        chosen.extend(candidates[:quotas[key]])
    rng.shuffle(chosen)
    return chosen, strata, quotas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="+", help="one or more BERJA CSV page exports")
    parser.add_argument("--mode", choices=("ranking", "ai"), default="ranking")
    parser.add_argument("--size", type=int, default=100, help="maximum cohort size (default: 100)")
    parser.add_argument("--seed", type=int, default=42, help="repeatable sampling seed")
    parser.add_argument("--output", required=True, help="local output CSV path")
    args = parser.parse_args()
    if args.size < 1:
        parser.error("--size must be positive")
    try:
        columns, rows = load_exports(args.csv, args.mode)
        chosen, strata, quotas = select(rows, args.mode, args.size, args.seed)
        with Path(args.output).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(chosen)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Prepared {len(chosen)} {args.mode} cases from {len(rows)} eligible lots.")
    print("The output contains procurement details; keep it local and do not commit it.")
    print("Selected per stratum (priority/decision, source):")
    for key in sorted(strata):
        print(f"  {key[0]} / {key[1]}: {quotas[key]} of {len(strata[key])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
