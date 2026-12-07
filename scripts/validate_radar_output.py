"""Validate generated radar files before they are published."""
import argparse, csv, json, math, os, sys
from datetime import datetime, timezone

MAX_AGE_MIN = 30
UNIVERSE_FLOOR = 100
SHRINK_LIMIT = 0.90
CACHE_SHRINK = 0.80
BAD_PRICE_SHARE = 0.20


def _no_constants(name):
    raise ValueError("non-finite number in JSON: " + name)


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f, parse_constant=_no_constants)


def csv_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return max(0, sum(1 for _ in csv.reader(f)) - 1)


def walk_finite(node, path="data"):
    if isinstance(node, float) and not math.isfinite(node):
        yield path
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from walk_finite(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_finite(v, f"{path}[{i}]")


def validate(new_dir, prev_dir, now=None):
    now = now or datetime.now(timezone.utc)
    checks = []
    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
    try:
        data = load_json(os.path.join(new_dir, "data.json"))
    except Exception as exc:
        check("data.json is valid JSON without NaN/Infinity", False, str(exc)[:160])
        return checks
    check("data.json is valid JSON without NaN/Infinity", True)
    bad = list(walk_finite(data))
    check("no non-finite numbers anywhere", not bad, ", ".join(bad[:3]))
    missing = [k for k in ("generated_at", "universe_count", "market", "stocks") if k not in data]
    check("required keys present", not missing, ", ".join(missing))
    try:
        gen = datetime.fromisoformat(str(data.get("generated_at")).replace("Z", "+00:00"))
        age = (now - gen).total_seconds() / 60
        check(f"generated_at is fresh (< {MAX_AGE_MIN} min old)", -5 <= age <= MAX_AGE_MIN, f"{age:.1f} min")
    except Exception as exc:
        check("generated_at parses", False, str(exc)[:100])
    prev_data = None
    try:
        prev_data = load_json(os.path.join(prev_dir, "data.json"))
    except Exception:
        pass
    uni = data.get("universe_count") or 0
    floor = UNIVERSE_FLOOR
    if prev_data and isinstance(prev_data.get("universe_count"), (int, float)):
        floor = max(floor, math.floor(prev_data["universe_count"] * SHRINK_LIMIT))
    check("universe_count not collapsed", isinstance(uni, (int, float)) and uni >= floor, f"{uni} (floor {floor})")
    stocks = data.get("stocks")
    check("stocks is a non-empty list", isinstance(stocks, list) and bool(stocks), f"{len(stocks) if isinstance(stocks, list) else 'invalid'} entries")
    if not isinstance(stocks, list):
        stocks = []
    malformed = [s for s in stocks if not isinstance(s, dict)]
    check("stock records have valid structure", not malformed, f"{len(malformed)} malformed records")
    valid_stocks = [s for s in stocks if isinstance(s, dict)]
    bad_syms = [s.get("symbol") for s in valid_stocks if not s.get("symbol")]
    check("every stock has a symbol", not bad_syms, f"{len(bad_syms)} without")
    if valid_stocks:
        bad_price = [s.get("symbol") for s in valid_stocks if not isinstance(s.get("price"), (int, float)) or not math.isfinite(s["price"]) or s["price"] <= 0]
        share = len(bad_price) / len(valid_stocks)
        check(f"stocks with valid price (>= {int((1-BAD_PRICE_SHARE)*100)}%)", share <= BAD_PRICE_SHARE,
              f"{len(valid_stocks)-len(bad_price)}/{len(valid_stocks)} valid; bad: {', '.join(map(str,bad_price[:5]))}")
    try:
        h_new = csv_rows(os.path.join(new_dir, "history.csv"))
        try: h_old = csv_rows(os.path.join(prev_dir, "history.csv"))
        except Exception: h_old = 0
        check("history.csv did not shrink", h_new >= h_old, f"{h_new} rows (previous {h_old})")
    except Exception as exc:
        check("history.csv readable", False, str(exc)[:100])
    for name in ("universe.csv", "nifty500.csv"):
        try:
            n_new = csv_rows(os.path.join(new_dir, name))
            try: n_old = csv_rows(os.path.join(prev_dir, name))
            except Exception: n_old = 0
            check(f"{name} not shrunk", n_new >= math.floor(n_old*SHRINK_LIMIT) and n_new > 0, f"{n_new} rows (previous {n_old})")
        except Exception as exc:
            check(f"{name} readable", False, str(exc)[:100])
    try:
        c_new = load_json(os.path.join(new_dir, "fundamentals_cache.json"))
        try: c_old = len(load_json(os.path.join(prev_dir, "fundamentals_cache.json")))
        except Exception: c_old = 0
        check("fundamentals cache not shrunk", len(c_new) >= math.floor(c_old*CACHE_SHRINK), f"{len(c_new)} entries (previous {c_old})")
    except Exception as exc:
        check("fundamentals_cache.json valid", False, str(exc)[:100])
    return checks


def report(checks):
    ok = all(c[1] for c in checks)
    lines = ["## Radar data validation: " + ("PASSED" if ok else "FAILED"), "", "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {n} | {'pass' if k else '**FAIL**'} | {d} |" for n,k,d in checks]
    return ok, "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--prev", required=True)
    ap.add_argument("--new", default=".")
    args = ap.parse_args()
    ok, md = report(validate(args.new, args.prev))
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(md + "\n")
    sys.exit(0 if ok else 1)
