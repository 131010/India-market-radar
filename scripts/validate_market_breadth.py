"""Isolated live-data validation for the full-universe market breadth feed.

This script fetches the current NSE EQ universe and Yahoo Finance daily closes.
It writes only the two source-list CSVs locally in the Actions runner; it does
not write data.json, sync Supabase, push commits, or deploy GitHub Pages.
"""
import json
import math

import radar_data


def main():
    universe = radar_data.load_universe()
    if universe is None or universe.empty:
        raise SystemExit("FAIL: NSE equity universe is empty.")
    if "SYMBOL" not in universe or "NAME OF COMPANY" not in universe:
        raise SystemExit("FAIL: NSE universe is missing required columns.")

    peers = radar_data.load_peers_table()
    breadth = radar_data.get_market_breadth(universe, peers)

    total = breadth["universe_count"]
    valid = breadth["valid_count"]
    classified = breadth["advances"] + breadth["declines"] + breadth["unchanged"]

    if total <= 0:
        raise SystemExit("FAIL: no NSE EQ symbols found.")
    if valid < 0 or valid > total:
        raise SystemExit(f"FAIL: invalid quote coverage {valid}/{total}.")
    if classified != valid:
        raise SystemExit(
            f"FAIL: breadth counts ({classified}) do not equal valid prices ({valid})."
        )
    if len(breadth["stocks"]) != valid:
        raise SystemExit("FAIL: stock rows do not match valid quote count.")

    for row in breadth["stocks"]:
        if not row.get("symbol") or not row.get("as_of"):
            raise SystemExit(f"FAIL: incomplete stock row: {row}")
        for field in ("price", "change_pct"):
            value = row.get(field)
            if value is None or not math.isfinite(float(value)):
                raise SystemExit(f"FAIL: invalid {field} for {row.get('symbol')}.")

    summary = {
        "status": "PASS",
        "universe_count": total,
        "valid_count": valid,
        "coverage_pct": breadth["coverage_pct"],
        "advances": breadth["advances"],
        "declines": breadth["declines"],
        "unchanged": breadth["unchanged"],
        "as_of": breadth["as_of"],
        "sample_top_gainers": breadth["stocks"][:5],
        "sample_top_losers": sorted(
            breadth["stocks"], key=lambda item: item["change_pct"]
        )[:5],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    with open("market-breadth-validation.json", "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, ensure_ascii=False, allow_nan=False)

    try:
        import os
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write("## Full NSE market breadth validation: PASS\\n\\n")
            handle.write(f"- NSE EQ universe: **{total:,}** symbols\\n")
            handle.write(f"- Valid daily quotes: **{valid:,}** ({breadth['coverage_pct']}%)\\n")
            handle.write(
                f"- Advances / declines / unchanged: **{breadth['advances']:,} / "
                f"{breadth['declines']:,} / {breadth['unchanged']:,}**\\n"
            )
            handle.write(f"- Latest quote date: **{breadth['as_of']}**\\n")
            handle.write("- No production files, database, Git refs, or Pages deployment touched.\\n")
    except (KeyError, OSError):
        pass


if __name__ == "__main__":
    main()
