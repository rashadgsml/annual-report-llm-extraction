"""Step 7: compare stored results with the hand-labelled data/ground_truth.csv.

Run:  python -m fin_extract.evaluate [model_name]
"""
import csv
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import psycopg

from fin_extract.config import ROOT
from fin_extract.db import connect
from fin_extract.schema import FIELD_NAMES
from fin_extract.validate import to_decimal

GROUND_TRUTH = ROOT / "data" / "ground_truth.csv"


def classify(truth: Decimal | None, value: Decimal | None, status: str) -> str:
    """Compare ONE stored figure with the truth. truth=None means 'the report does not print this figure'.

    Returns one of: correct, correct_missing, wrong, missed.
    """
    if truth is None:
        return "correct_missing" if status == "missing" else "wrong"     # a value for something not printed is wrong
    if status == "missing":
        return "missed"                                                   # printed, but we found nothing
    return "correct" if value == truth else "wrong"


def load_truth(path: Path) -> dict[tuple[str, str], Decimal | None]:
    truth, unlabelled = {}, []
    for row in csv.DictReader(open(path, newline="")):
        raw = row["true_value"].strip()
        if not raw:
            unlabelled.append(f"{row['filename']} / {row['field']}")
        else:
            truth[(row["filename"], row["field"])] = None if raw.upper() == "NA" else to_decimal(raw)
    if unlabelled:
        raise SystemExit(f"{len(unlabelled)} rows in {path.name} are still empty, e.g. {unlabelled[0]}. Fill them in first.")
    return truth


def latest_results(conn: psycopg.Connection, model: str) -> dict[tuple[str, str], tuple[Decimal | None, str]]:
    rows = conn.execute(
        """SELECT DISTINCT ON (d.filename, v.field_name) d.filename, v.field_name, v.value, v.status
           FROM extracted_values v
           JOIN extraction_runs r ON r.id = v.run_id
           JOIN documents d ON d.id = r.document_id
           WHERE r.status = 'succeeded' AND r.model = %s
           ORDER BY d.filename, v.field_name, r.id DESC""",
        (model,),
    ).fetchall()
    return {(fn, field): (value, status) for fn, field, value, status in rows}


def evaluate(conn: psycopg.Connection, truth_path: Path, model: str) -> dict:
    truth, stored = load_truth(truth_path), latest_results(conn, model)
    per_field = {f: defaultdict(int) for f in FIELD_NAMES}
    for key, true_value in truth.items():
        if key not in stored:
            raise SystemExit(f"No stored result for {key} (model {model}). Run the pipeline first.")
        value, status = stored[key]
        field, outcome = key[1], classify(true_value, value, status)
        s = per_field[field]
        s["n"] += 1
        s[outcome] += 1
        if outcome == "wrong":
            s["wrong_caught" if status == "failed_check" else "wrong_slipped"] += 1   # slipped = marked verified
        if outcome in ("correct", "correct_missing") and status == "failed_check":
            s["false_alarm"] += 1
    cost = conn.execute(
        """SELECT count(*), coalesce(sum(cost_usd),0), coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0)
           FROM extraction_runs WHERE status = 'succeeded' AND model = %s""", (model,)).fetchone()
    return {"fields": per_field, "docs": cost[0], "cost_usd": cost[1], "input_tokens": cost[2], "output_tokens": cost[3]}


def print_report(report: dict, model: str) -> None:
    print(f"Evaluation for model: {model}\n")
    print(f"{'field':18}{'n':>3}{'correct':>9}{'wrong':>7}{'caught':>8}{'slipped':>9}{'missed':>8}{'false alarm':>13}")
    total = defaultdict(int)
    for field, s in report["fields"].items():
        ok = s["correct"] + s["correct_missing"]
        print(f"{field:18}{s['n']:>3}{ok:>9}{s['wrong']:>7}{s['wrong_caught']:>8}{s['wrong_slipped']:>9}{s['missed']:>8}{s['false_alarm']:>13}")
        for k, v in s.items():
            total[k] += v
    ok = total["correct"] + total["correct_missing"]
    print(f"\nAccuracy: {ok}/{total['n']} figures equal the hand-labelled truth")
    print(f"Wrong values: {total['wrong']}  ->  caught by validation: {total['wrong_caught']}, SLIPPED THROUGH as 'verified': {total['wrong_slipped']}")
    print(f"Printed but reported missing: {total['missed']}   |   Correct values flagged anyway (false alarms): {total['false_alarm']}")
    docs = max(report["docs"], 1)
    print(f"Cost: ${report['cost_usd']} total over {report['docs']} documents = ${report['cost_usd'] / docs} per document "
          f"({report['input_tokens']} input / {report['output_tokens']} output tokens)")


if __name__ == "__main__":
    model = sys.argv[1] if len(sys.argv) > 1 else "claude-code-session"
    with connect() as conn:
        print_report(evaluate(conn, GROUND_TRUTH, model), model)
