#!/usr/bin/env python3
"""Refresh data/contributions.json for the profile cards.

Primary source: GitHub's public contribution calendar HTML, which needs no
token. If GH_TOKEN / GITHUB_TOKEN is present, the GraphQL API is used first so
private contributions are included. The renderer only ever reads the JSON file.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
OUT = ROOT / "data" / "contributions.json"
USER = os.environ.get("GITHUB_USERNAME", PROFILE["handle"])
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
UA = "Mozilla/5.0 (compatible; profile-card-refresh/1.0)"


def graphql_days(start: dt.date, end: dt.date) -> list[dict] | None:
    if not TOKEN:
        return None
    query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays { date contributionCount }
            }
          }
          restrictedContributionsCount
        }
      }
    }
    """
    payload = json.dumps(
        {
            "query": query,
            "variables": {
                "login": USER,
                "from": f"{start.isoformat()}T00:00:00Z",
                "to": f"{end.isoformat()}T23:59:59Z",
            },
        }
    ).encode()
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": UA,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            body = json.load(response)
        if "errors" in body:
            raise RuntimeError(body["errors"])
        weeks = body["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        days = [day for week in weeks for day in week["contributionDays"]]
        if not days:
            return None
        return [{"date": d["date"], "count": int(d["contributionCount"])} for d in days]
    except Exception as exc:  # noqa: BLE001 - fall back to public HTML
        print(f"GraphQL refresh unavailable ({exc}); trying public calendar.", file=sys.stderr)
        return None


def html_days(start: dt.date, end: dt.date) -> list[dict]:
    url = (
        f"https://github.com/users/{USER}/contributions"
        f"?from={start.isoformat()}&to={end.isoformat()}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=30) as response:
        html = response.read().decode("utf-8", "replace")

    days: list[dict] = []
    cells = re.findall(
        r'<td[^>]*data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"[^>]*>',
        html,
    )
    tooltips = {
        match.group(1): match.group(2)
        for match in re.finditer(
            r'<tool-tip[^>]*for="(contribution-day-component-[^"]+)"[^>]*>([^<]*)</tool-tip>',
            html,
        )
    }
    cell_ids = re.findall(
        r'<td[^>]*data-date="(\d{4}-\d{2}-\d{2})"[^>]*id="(contribution-day-component-[^"]+)"',
        html,
    )
    counts_by_id = {}
    for cell_id, text in tooltips.items():
        number = re.match(r"\s*(\d+|No) contributions?", text.strip())
        counts_by_id[cell_id] = 0 if not number or number.group(1) == "No" else int(number.group(1))
    date_to_id = {date: cell_id for date, cell_id in cell_ids}
    for date, _level in cells:
        days.append({"date": date, "count": counts_by_id.get(date_to_id.get(date, ""), 0)})
    if not days:
        raise RuntimeError("Could not find contribution days in GitHub's calendar HTML.")
    return days


def compute(days: list[dict], start: dt.date, end: dt.date) -> dict:
    lo, hi = start.isoformat(), end.isoformat()
    # GitHub's calendar can include whole weeks that reach past the range.
    days = sorted(
        {d["date"]: int(d["count"]) for d in days if lo <= d["date"] <= hi}.items()
    )
    day_rows = [{"date": date, "count": count} for date, count in days]
    counts = {date: count for date, count in days}

    # Longest run of consecutive active days.
    longest = current = 0
    longest_range = [None, None]
    run_start = None
    cursor = start
    while cursor <= end:
        count = counts.get(cursor.isoformat(), 0)
        if count > 0:
            if current == 0:
                run_start = cursor
            current += 1
            if current > longest:
                longest = current
                longest_range = [run_start, cursor]
        else:
            current = 0
        cursor += dt.timedelta(days=1)

    # Current streak, allowing today to still be empty.
    cursor = end
    if counts.get(cursor.isoformat(), 0) == 0:
        cursor -= dt.timedelta(days=1)
    current = 0
    current_start = current_end = cursor
    while cursor >= start and counts.get(cursor.isoformat(), 0) > 0:
        current += 1
        current_start = cursor
        cursor -= dt.timedelta(days=1)
    current_range = [current_start, current_end] if current else [None, None]

    active = [row for row in day_rows if row["count"] > 0]
    busiest = max(active, key=lambda row: (row["count"], row["date"]), default=None)

    months = []
    month_cursor = start.replace(day=1)
    while month_cursor <= end:
        label = month_cursor.strftime("%Y-%m")
        total = sum(
            row["count"]
            for row in day_rows
            if row["date"].startswith(label)
        )
        months.append({"month": label, "count": total})
        month_cursor = (month_cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)

    return {
        "username": USER,
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "total": sum(row["count"] for row in day_rows),
        "active_days": len(active),
        "max_day": max((row["count"] for row in day_rows), default=0),
        "streak": {
            "current": current,
            "longest": longest,
            "current_range": [d.isoformat() if d else None for d in current_range],
            "longest_range": [d.isoformat() if d else None for d in longest_range],
        },
        "busiest": busiest,
        "months": months,
        "days": day_rows,
    }


def main() -> None:
    today = dt.date.today()
    start = today - dt.timedelta(days=364)
    days = graphql_days(start, today) or html_days(start, today)
    data = compute(days, start, today)
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Wrote {OUT.relative_to(ROOT)}: {data['total']} contributions, "
        f"{data['active_days']} active days, {data['streak']['current']}-day streak."
    )


if __name__ == "__main__":
    main()
