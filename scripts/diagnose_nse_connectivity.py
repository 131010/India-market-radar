"""Read-only NSE Integrated Filing connectivity and XBRL diagnostic."""
import argparse
import logging
import os
import sys

from nse_financials import fetch_nse_annual_statements


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="RELIANCE")
    parser.add_argument("--company-name", default="")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    cookie = os.environ.get("NSE_COOKIE", "")
    if not cookie:
        print("DIAGNOSTIC FAILED: NSE_COOKIE secret is missing.")
        return 2

    print(f"Read-only NSE diagnostic starting for {args.symbol.upper()}.")
    rows, error = fetch_nse_annual_statements(
        args.symbol.upper(), args.company_name or args.symbol.upper(), cookie
    )
    if error:
        print(f"DIAGNOSTIC FAILED: {error}")
        return 1

    statements = sorted({row["statement"] for row in rows})
    periods = sorted({row["period_end"] for row in rows})
    print(
        "DIAGNOSTIC PASSED: "
        f"{len(rows)} statement-period rows; "
        f"statements={','.join(statements)}; "
        f"periods={','.join(periods)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
