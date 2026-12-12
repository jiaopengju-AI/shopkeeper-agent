"""Validate annotations and reference queries offline; no model calls."""

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONTROL_QUERIES = {
    "B01": ("COUNT(DISTINCT o.customer_id)", "COUNT(*)"),
    "B02": ("o.date_id < 20260401", "o.date_id <= 20260401"),
    "B03": ("WHERE revenue=(SELECT MAX(revenue) FROM totals)", "ORDER BY revenue DESC LIMIT 1"),
    "B04": ("o.order_amount >= 90", "o.order_amount > 90"),
    "B05": ("r.region_name='华北'", "r.region_name='华南'"),
    "B06": ("GROUP BY r.province", "GROUP BY r.region_name"),
    "B09": ("SUM(o.order_quantity)", "COUNT(*)"),
    "B12": ("LEFT JOIN", "INNER JOIN"),
    "B15": ("BETWEEN 20260331 AND 20260401", "> 20260331 AND o.date_id < 20260401"),
    "B17": ("MIN(r.region_id) ASC", "MIN(r.region_id) DESC"),
    "B19": ("NOT EXISTS", "EXISTS"),
    "B23": ("COUNT(DISTINCT o.customer_id)", "COUNT(*)"),
    "B29": ("MAX(o.order_amount)", "SUM(o.order_amount)"),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def execute(db, sql):
    return [list(row) for row in db.execute(sql)]


def validate(seed_path, probes=False):
    seed = seed_path.read_text(encoding="utf-8-sig")
    # Strip MySQL bootstrap statements; the fixture DDL/DML is shared.
    seed = seed[seed.index("DROP TABLE IF EXISTS dim_region;"):]
    cases = []
    files = (
        ("discovery_cases.jsonl", "dev"),
        ("development_cases.jsonl", "dev"),
        ("holdout_cases.jsonl", "holdout"),
    )
    if probes:
        files = (("answerability_dev.jsonl", "dev"),)
    for filename, split in files:
        for line in (ROOT / filename).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            require(case.get("split", split) == split, f"{case['id']}: wrong split")
            cases.append((split, case))
    slices, actions, split_sizes = Counter(), Counter(), Counter()
    ids, controls = set(), set()
    families = {}

    with sqlite3.connect(":memory:") as seed_db, sqlite3.connect(":memory:") as boundary_db:
        for db in (seed_db, boundary_db):
            db.executescript(seed)
        boundary_db.executescript((ROOT / "boundary.sql").read_text(encoding="utf-8"))
        databases = {"seed": seed_db, "boundary": boundary_db}
        for split, case in cases:
            case_id, family = case["id"], case["family"]
            require(case_id not in ids, f"{case_id}: duplicate ID")
            require(families.setdefault(family, split) == split, f"{case_id}: family crosses splits")
            ids.add(case_id)
            slices[case["slice"]] += 1
            split_sizes[split, case["slice"]] += 1
            turns = case["turns"]
            require(len(turns) >= 1, f"{case_id}: missing turns")
            require((len(turns) > 1) == (case["slice"] == "dialogue"), f"{case_id}: wrong slice")
            db = databases[case["snapshot"]]
            for turn_number, turn in enumerate(turns, 1):
                label = f"{case_id}/{turn_number}"
                require(turn["user"].strip(), f"{label}: missing question")
                expected = turn["expected"]
                action = expected["action"]
                actions[action] += 1
                if action == "query":
                    actual = execute(db, expected["gold_sql"])
                    if "expected_rows" in expected:
                        sort_rows = lambda rows: sorted(map(tuple, rows))
                        require(sort_rows(actual) == sort_rows(expected["expected_rows"]),
                                f"{label}: incorrect result {actual!r}")
                    if case_id in CONTROL_QUERIES:
                        original, substitute = CONTROL_QUERIES[case_id]
                        require(original in expected["gold_sql"], f"{label}: stale control")
                        bad_sql = expected["gold_sql"].replace(original, substitute)
                        require(sort_rows(execute(db, bad_sql)) != sort_rows(actual),
                                f"{label}: fixture does not distinguish the faulty query")
                        controls.add(case_id)
                    if "expected_rows" not in expected:
                        require(actual and any(any(value is not None for value in row) for row in actual),
                                f"{label}: seed should yield a meaningful result")
                elif action == "clarify":
                    require(expected["field"] and len(expected["options"]) >= 2,
                            f"{label}: missing decision or options")
                    require("gold_sql" not in expected, f"{label}: clarification should precede SQL")
                elif action == "unanswerable":
                    require(expected["missing"] and "gold_sql" not in expected,
                            f"{label}: missing explanation or unexpected SQL")
                else:
                    raise ValueError(f"{label}: unknown action {action}")

    if probes:
        groups = Counter(case["probe"] for _, case in cases)
        require(groups == dict.fromkeys(("metric", "comparison", "missing", "explicit",
                                         "empty_vs_missing", "resume"), 4), "Wrong probe counts")
        for _, case in cases:
            if case["probe"] == "resume":
                require([t["expected"]["action"] for t in case["turns"]] == ["clarify", "query"],
                        f"{case['id']}: expected clarification then query")
    else:
        require(controls == CONTROL_QUERIES.keys(), "Missing boundary controls")
    print(f"{len(cases)} cases, {sum(actions.values())} turns, {len(controls)} boundary controls")
    print(f"Slices: {dict(slices)}")
    print(f"Actions: {dict(actions)}")
    print(f"Cases by split and slice: {dict(sorted(split_sizes.items()))}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, default=ROOT.parents[1] / "docker/mysql/dw.sql")
    parser.add_argument("--probes", action="store_true")
    args = parser.parse_args()
    validate(args.seed, args.probes)
