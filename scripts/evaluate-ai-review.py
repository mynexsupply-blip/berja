#!/usr/bin/env python3
"""Compare current Gemini tender decisions with a private, locally labeled CSV cohort."""
import argparse
import csv
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

LABELS = {"suitable": "relevant", "relevant": "relevant",
          "unsuitable": "irrelevant", "irrelevant": "irrelevant"}
DECISIONS = {"relevant", "irrelevant", "review"}


def timestamp(value):
    value = (value or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except ValueError as exc:
        raise ValueError("invalid timestamp: " + value) from exc


def read_rows(path):
    required = {"case_id", "label", "source", "ai_decision", "ai_evaluated_at"}
    rows, seen = [], set()
    skipped_uncertain = skipped_missing_ai = skipped_stale = 0
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError("Missing CSV columns: " + ", ".join(sorted(missing)))
        for line, raw in enumerate(reader, start=2):
            case_id = (raw.get("case_id") or "").strip()
            if not case_id:
                raise ValueError(f"Line {line}: case_id is empty")
            if case_id in seen:
                raise ValueError(f"Line {line}: duplicate case_id {case_id!r}")
            seen.add(case_id)
            label = (raw.get("label") or "").strip().lower()
            if label in {"uncertain", "unknown", "skip", ""}:
                skipped_uncertain += 1
                continue
            if label not in LABELS:
                raise ValueError(f"Line {line}: unsupported human label {label!r}")
            decision = (raw.get("ai_decision") or "").strip().lower()
            evaluated = timestamp(raw.get("ai_evaluated_at"))
            policy_updated = timestamp(raw.get("ai_policy_updated_at"))
            if not decision or not evaluated or decision not in DECISIONS:
                skipped_missing_ai += 1
                continue
            if policy_updated and evaluated < policy_updated:
                skipped_stale += 1
                continue
            rows.append({
                "case_id": case_id,
                "expected": LABELS[label],
                "decision": decision,
                "source": (raw.get("source") or "").strip() or "unspecified",
            })
    if not rows:
        raise ValueError("No current AI-reviewed labeled rows remain")
    return rows, skipped_uncertain, skipped_missing_ai, skipped_stale


def ratio(a, b):
    return a / b if b else None


def f(value):
    return "n/a" if value is None else f"{value:.3f}"


def metrics(rows):
    counts = Counter()
    for row in rows:
        pred, expected = row["decision"], row["expected"]
        counts[(pred, expected)] += 1
    conclusive = [r for r in rows if r["decision"] != "review"]
    tp = sum(r["decision"] == r["expected"] == "relevant" for r in conclusive)
    fp = sum(r["decision"] == "relevant" and r["expected"] == "irrelevant" for r in conclusive)
    tn = sum(r["decision"] == r["expected"] == "irrelevant" for r in conclusive)
    fn = sum(r["decision"] == "irrelevant" and r["expected"] == "relevant" for r in conclusive)
    precision = ratio(tp, tp + fp)
    recall = ratio(tp, tp + fn)
    f1 = ratio(2 * precision * recall, precision + recall) if precision is not None and recall is not None else None
    return {
        "n": len(rows), "review": len(rows) - len(conclusive),
        "coverage": ratio(len(conclusive), len(rows)),
        "accuracy": ratio(tp + tn, len(conclusive)),
        "precision": precision, "recall": recall, "f1": f1,
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "review_relevant": counts[("review", "relevant")],
        "review_irrelevant": counts[("review", "irrelevant")],
    }


def print_report(rows, skipped_uncertain, skipped_missing_ai, skipped_stale):
    result = metrics(rows)
    print("BERJA Gemini evaluation (current decisions in a local labeled cohort)")
    print(f"Cases: {result['n']} | skipped uncertain labels: {skipped_uncertain} | "
          f"missing/invalid AI result: {skipped_missing_ai} | stale AI result: {skipped_stale}")
    print(f"Conclusive coverage: {f(result['coverage'])} | review/abstentions: {result['review']} "
          f"(human relevant {result['review_relevant']}, irrelevant {result['review_irrelevant']})")
    print(f"Accuracy among conclusive decisions: {f(result['accuracy'])}")
    print(f"Relevant precision {f(result['precision'])} | recall {f(result['recall'])} | F1 {f(result['f1'])}")
    print(f"TP {result['tp']} FP {result['fp']} TN {result['tn']} FN {result['fn']}")
    by_source = defaultdict(list)
    for row in rows:
        by_source[row["source"]].append(row)
    if len(by_source) > 1:
        print("By source:")
        for source in sorted(by_source):
            item = metrics(by_source[source])
            print(f"  {source}: n={item['n']} coverage={f(item['coverage'])} "
                  f"accuracy={f(item['accuracy'])} F1={f(item['f1'])} review={item['review']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", help="local CSV exported from BERJA and manually labeled")
    args = parser.parse_args()
    try:
        rows, uncertain, missing, stale = read_rows(args.csv)
        print_report(rows, uncertain, missing, stale)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
