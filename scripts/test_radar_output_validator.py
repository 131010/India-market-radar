"""Regression tests for the production market-breadth publish guard."""
import json
import os
import tempfile
from datetime import datetime, timezone

from validate_radar_output import validate, report


def write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle)


def make_fixture(root):
    new_dir = os.path.join(root, "new")
    prev_dir = os.path.join(root, "prev")
    os.makedirs(new_dir)
    os.makedirs(prev_dir)
    rows = []
    for index in range(80):
        if index < 40:
            price, change = 101.0, 1.0
        elif index < 70:
            price, change = 99.0, -1.0
        else:
            price, change = 100.0, 0.0
        rows.append({
            "symbol": f"T{index}", "price": price, "previous_close": 100.0,
            "change_pct": change, "as_of": "2026-12-11",
            "previous_as_of": "2026-12-10",
        })
    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "universe_count": 100,
        "market": {"breadth": {
            "price_source": "NSE official bhavcopy",
            "as_of": "2026-12-11", "previous_as_of": "2026-12-10",
            "universe_count": 100, "valid_count": 80, "coverage_pct": 80.0,
            "advances": 40, "declines": 30, "unchanged": 10, "stocks": rows,
        }},
        "stocks": [{"symbol": "TEST", "price": 10.0}],
    }
    write_json(os.path.join(new_dir, "data.json"), data)
    write_json(os.path.join(new_dir, "fundamentals_cache.json"), {})
    for filename in ("history.csv", "universe.csv", "nifty500.csv"):
        with open(os.path.join(new_dir, filename), "w", encoding="utf-8") as handle:
            handle.write("symbol\\nTEST\\n")
        with open(os.path.join(prev_dir, filename), "w", encoding="utf-8") as handle:
            handle.write("symbol\\n")
    write_json(os.path.join(prev_dir, "fundamentals_cache.json"), {})
    return new_dir, prev_dir, data


def main():
    with tempfile.TemporaryDirectory() as root:
        new_dir, prev_dir, data = make_fixture(root)
        checks = validate(new_dir, prev_dir)
        ok, _ = report(checks)
        if not ok:
            raise SystemExit("FAIL: valid official breadth fixture was rejected: " + repr([c for c in checks if not c[1]]))

        data["market"]["breadth"]["stocks"][0]["as_of"] = "2026-12-10"
        write_json(os.path.join(new_dir, "data.json"), data)
        checks = validate(new_dir, prev_dir)
        if not any(name == "market breadth has a single dated NSE session" and not passed for name, passed, _ in checks):
            raise SystemExit("FAIL: mixed-session breadth fixture was not rejected.")

        data["market"]["breadth"]["stocks"][0]["as_of"] = "2026-12-11"
        data["market"]["breadth"]["stocks"][0]["change_pct"] = 20.0
        write_json(os.path.join(new_dir, "data.json"), data)
        checks = validate(new_dir, prev_dir)
        if not any(name == "all breadth returns match official close / previous close" and not passed for name, passed, _ in checks):
            raise SystemExit("FAIL: incorrect return arithmetic fixture was not rejected.")

    print("PASS: production validator accepts valid NSE breadth and rejects mixed dates / incorrect returns.")


if __name__ == "__main__":
    main()
