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
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def execute(db, sql):
    return [list(row) for row in db.execute(sql)]


def validate(case_path, seed_path):
    seed = seed_path.read_text(encoding="utf-8-sig")
    # Strip MySQL bootstrap statements; the fixture DDL/DML is shared.
    seed = seed[seed.index("DROP TABLE IF EXISTS dim_region;"):]
    cases = [json.loads(line) for line in case_path.read_text(encoding="utf-8").splitlines()]
    slices, actions = Counter(), Counter()
    ids, families, controls = set(), set(), set()

    with sqlite3.connect(":memory:") as seed_db, sqlite3.connect(":memory:") as boundary_db:
        for db in (seed_db, boundary_db):
            db.executescript(seed)
        boundary_db.executescript((ROOT / "boundary.sql").read_text(encoding="utf-8"))
        databases = {"seed": seed_db, "boundary": boundary_db}
        for case in cases:
            case_id, family = case["id"], case["family"]
            require(case_id not in ids and family not in families, f"{case_id}: duplicate ID or family")
            ids.add(case_id)
            families.add(family)
            slices[case["slice"]] += 1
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
                    if case["slice"] == "boundary":
                        sort_rows = lambda rows: sorted(map(tuple, rows))
                        require(sort_rows(actual) == sort_rows(expected["expected_rows"]),
                                f"{label}: incorrect result {actual!r}")
                        original, substitute = CONTROL_QUERIES[case_id]
                        require(original in expected["gold_sql"], f"{label}: stale control")
                        bad_sql = expected["gold_sql"].replace(original, substitute)
                        require(sort_rows(execute(db, bad_sql)) != sort_rows(actual),
                                f"{label}: fixture does not distinguish the faulty query")
                        controls.add(case_id)
                    else:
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

    require(controls == CONTROL_QUERIES.keys(), "Missing boundary controls")
    print(f"{len(cases)} cases, {sum(actions.values())} turns, {len(controls)} boundary controls")
    print(f"Slices: {dict(slices)}")
    print(f"Actions: {dict(actions)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, default=ROOT.parents[1] / "docker/mysql/dw.sql")
    args = parser.parse_args()
    validate(ROOT / "discovery_cases.jsonl", args.seed)
