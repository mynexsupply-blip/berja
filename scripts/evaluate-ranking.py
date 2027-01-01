#!/usr/bin/env python3
"""Evaluate BERJA's saved tender ranking against a private labeled CSV cohort.

The input is intentionally local. Do not commit real tender exports or labels.
"""
import argparse
import csv
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

RELEVANT_PRIORITIES = frozenset({"high", "promising", "review"})
KNOWN_PRIORITIES = RELEVANT_PRIORITIES | {"no_match", "rejected"}
KNOWN_LABELS = {"suitable": 1, "relevant": 1, "unsuitable": 0, "irrelevant": 0}


def read_rows(path):
    required = {"case_id", "label", "rank", "priority"}
    rows = []
    seen_ids = set()
    seen_ranks = set()
    skipped_feedback = 0
    skipped_uncertain = 0
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError("Missing CSV columns: " + ", ".join(sorted(missing)))
        for line, raw in enumerate(reader, start=2):
            case_id = (raw.get("case_id") or "").strip()
            if not case_id:
                raise ValueError(f"Line {line}: case_id is empty")
            if case_id in seen_ids:
                raise ValueError(f"Line {line}: duplicate case_id {case_id!r}")
            seen_ids.add(case_id)

            # Human feedback changes BERJA's displayed priority. Keep these rows
            # out of the algorithm baseline so the model is evaluated on its own.
            if (raw.get("feedback") or "").strip():
                skipped_feedback += 1
                continue

            label_text = (raw.get("label") or "").strip().lower()
            if label_text in {"uncertain", "unknown", "skip"}:
                skipped_uncertain += 1
                continue
            if label_text not in KNOWN_LABELS:
                raise ValueError(
                    f"Line {line}: unsupported label {label_text!r}; use "
                    "suitable/unsuitable or relevant/irrelevant"
                )
            try:
                rank = int((raw.get("rank") or "").strip())
            except ValueError as exc:
                raise ValueError(f"Line {line}: rank must be a positive integer") from exc
            if rank < 1:
                raise ValueError(f"Line {line}: rank must be a positive integer")
            if rank in seen_ranks:
                raise ValueError(f"Line {line}: duplicate rank {rank}")
            seen_ranks.add(rank)

            priority = (raw.get("priority") or "").strip().lower()
            if priority not in KNOWN_PRIORITIES:
                raise ValueError(f"Line {line}: unknown priority {priority!r}")
            rows.append({
                "case_id": case_id,
                "label": KNOWN_LABELS[label_text],
                "rank": rank,
                "priority": priority,
                "source": (raw.get("source") or "").strip() or "unspecified",
            })
    if not rows:
        raise ValueError("No eligible labeled rows remain after exclusions")
    return rows, skipped_feedback, skipped_uncertain


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def ranking_metrics(rows, ks):
    ordered = sorted(rows, key=lambda row: row["rank"])
    positives = sum(row["label"] for row in ordered)
    results = {"n": len(ordered), "positives": positives, "precision": {}, "recall": {}}
    for k in ks:
        head = ordered[:k]
        found = sum(row["label"] for row in head)
        results["precision"][k] = ratio(found, len(head))
        results["recall"][k] = ratio(found, positives)

    results["mrr"] = next(
        (1 / index for index, row in enumerate(ordered, start=1) if row["label"]),
        0.0,
    )
    dcg = sum(row["label"] / math.log2(index + 1) for index, row in enumerate(ordered, start=1))
    ideal_count = min(positives, len(ordered))
    idcg = sum(1 / math.log2(index + 1) for index in range(1, ideal_count + 1))
    results["ndcg"] = dcg / idcg if idcg else None
    return results


def classification_metrics(rows):
    tp = fp = tn = fn = 0
    by_priority = Counter()
    for row in rows:
        predicted = row["priority"] in RELEVANT_PRIORITIES
        expected = bool(row["label"])
        by_priority[row["priority"]] += 1
        if predicted and expected:
            tp += 1
        elif predicted:
            fp += 1
        elif expected:
            fn += 1
        else:
            tn += 1
    precision = ratio(tp, tp + fp)
    recall = ratio(tp, tp + fn)
    f1 = ratio(2 * precision * recall, precision + recall) if precision is not None and recall is not None else None
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": precision,
            "recall": recall, "f1": f1, "by_priority": by_priority}


def fmt(value):
    return "n/a" if value is None else f"{value:.3f}"


def print_report(rows, ks, skipped_feedback, skipped_uncertain):
    overall = ranking_metrics(rows, ks)
    classification = classification_metrics(rows)
    print("BERJA ranking evaluation (labeled cohort; not a population estimate)")
    print(f"Cases: {overall['n']} | suitable/relevant: {overall['positives']} | "
          f"unsuitable/irrelevant: {overall['n'] - overall['positives']}")
    print(f"Excluded: {skipped_feedback} with existing manager feedback, "
          f"{skipped_uncertain} uncertain/unlabeled")
    print("Ranking order: ascending saved rank from the same BERJA snapshot.")
    print("Relevant prediction: priority high, promising, or review.")
    print(f"MRR: {fmt(overall['mrr'])} | NDCG: {fmt(overall['ndcg'])}")
    for k in ks:
        print(f"@{k}: precision {fmt(overall['precision'][k])} | "
              f"recall {fmt(overall['recall'][k])}")
    print("Classification: "
          f"precision {fmt(classification['precision'])} | "
          f"recall {fmt(classification['recall'])} | "
          f"F1 {fmt(classification['f1'])} | "
          f"TP {classification['tp']} FP {classification['fp']} "
          f"TN {classification['tn']} FN {classification['fn']}")
    print("Priority counts: " + ", ".join(
        f"{key}={classification['by_priority'][key]}"
        for key in ("high", "promising", "review", "no_match", "rejected")
    ))
    sources = defaultdict(list)
    for row in rows:
        sources[row["source"]].append(row)
    if len(sources) > 1:
        print("By source (labeled cohort):")
        for source in sorted(sources):
            metrics = ranking_metrics(sources[source], ks)
            print(f"  {source}: n={metrics['n']} relevant={metrics['positives']} "
                  f"MRR={fmt(metrics['mrr'])} NDCG={fmt(metrics['ndcg'])}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", help="local labeled cohort CSV; see docs/RELEVANCE_EVALUATION.md")
    parser.add_argument("--k", default="5,10,20", help="comma-separated cutoffs (default: 5,10,20)")
    args = parser.parse_args()
    try:
        ks = sorted({int(part) for part in args.k.split(",")})
        if not ks or any(k < 1 for k in ks):
            raise ValueError("--k values must be positive integers")
        rows, skipped_feedback, skipped_uncertain = read_rows(args.csv)
        print_report(rows, ks, skipped_feedback, skipped_uncertain)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
