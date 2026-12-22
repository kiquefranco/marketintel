"""Story file export: every story we ingested in a window, with both lenses' scores.

Built for the Accenture FWD engineers closing scoring gaps against our output
(requested via Pranav, 2026-12-21). They score the SAME article pool, so the
comparison is score-to-score; that only works if this file carries the whole
pool, including everything below our bars. A file of briefed stories only would
let them tune to agree with us on the easy cases while every disagreement stays
invisible.

Daily and temporary by design ("while we compare"), so this is a standalone
script rather than anything wired into run_briefing.py. It is triggered by the
story-file job in daily-briefing.yml, after the briefing has succeeded.

Columns, one row per article:
  date ingested, area, source, headline, strategy score, strategy band,
  ambulatory score, ambulatory band, briefed, strategy rationale,
  ambulatory rationale, url, published

BANDS, not "what was sent". A band is where the score falls against the
thresholds: Card at/above select_threshold, Also worth noting at/above the
per-area secondary floor, otherwise Below bar. Actual tier-2 selection also
applies a daily cap (secondary_max), so a story in the "Also worth noting" band
may not have shipped. `briefed` is the recorded fact: it is the briefed_on
stamp, which marks tier-1 cards only.

Usage:
  python scripts/export_story_file.py                 # last N days, send
  python scripts/export_story_file.py --days 14       # override the window
  python scripts/export_story_file.py --dry-run       # build, save, do not send
  python scripts/export_story_file.py --out FILE.xlsx # explicit output path
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import config                                  # noqa: E402
from src.output import emailer                          # noqa: E402

log = logging.getLogger("story_file")

SMTP_ENV_KEYS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "EMAIL_FROM")

HEADERS = ["Date ingested", "Area", "Source", "Headline",
           "Strategy score", "Strategy band",
           "Ambulatory score", "Ambulatory band", "Briefed",
           "Strategy rationale", "Ambulatory rationale", "URL", "Published"]
WIDTHS = [14, 24, 26, 60, 13, 18, 14, 18, 10, 60, 60, 44, 12]


def _band(score, area, bar, floors, default_floor):
    """Where a 0-10 score sits against the thresholds for its area."""
    if score is None:
        return ""
    pts = score * 10
    if pts >= bar:
        return "Card"
    if pts >= float(floors.get(area, default_floor)):
        return "Also worth noting"
    return "Below bar"


def collect(con, days: int, bcfg: dict, profile: str) -> list[list]:
    bar = float(bcfg.get("select_threshold", 80))
    floors = bcfg.get("secondary_floor_by_area") or {}
    default_floor = float(bcfg.get("secondary_floor", 70))
    # Inclusive of today, so days=1 is today only (days=7 is today plus the prior six).
    since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    rows = con.execute("""
        SELECT substr(a.fetched, 1, 10), a.area, a.source, a.title,
               a.composite_score / 10.0, p.score,
               CASE WHEN a.briefed_on IS NULL THEN 'No' ELSE 'Yes' END,
               a.llm_rationale, p.rationale, a.url, a.published
        FROM articles a
        LEFT JOIN profile_scores p
               ON p.article_id = a.id AND p.profile = ?
        WHERE substr(a.fetched, 1, 10) >= ?
          AND a.composite_score IS NOT NULL
        ORDER BY a.fetched DESC, a.composite_score DESC
    """, (profile, since)).fetchall()

    out = []
    for (d, area, source, title, house, amb, briefed,
         h_rat, a_rat, url, published) in rows:
        out.append([d, area, source, title,
                    house, _band(house, area, bar, floors, default_floor),
                    amb, _band(amb, area, bar, floors, default_floor),
                    briefed, h_rat, a_rat, url, published])
    return out


def build_workbook(rows: list[list], path: Path, window: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Stories"
    ws.append(HEADERS)
    for r in rows:
        ws.append(r)

    for i in range(1, len(HEADERS) + 1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for i, w in enumerate(WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cell in row:
            cell.alignment = Alignment(vertical="top",
                                       wrap_text=cell.column in (4, 10, 11))
        row[4].number_format = "0.0"
        row[6].number_format = "0.0"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{ws.max_row}"

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log.info("Story file written: %s (%d rows, %s)", path, len(rows), window)


def body_html(rows: list[list], window: str, days: int) -> str:
    scored = sum(1 for r in rows if r[6] is not None)
    briefed = sum(1 for r in rows if r[8] == "Yes")
    return (
        f"<p>Story file for {window} ({days} day{'' if days == 1 else 's'}).</p>"
        f"<p>{len(rows)} stories ingested and scored by the strategy lens, "
        f"{scored} of them also scored by the ambulatory lens, "
        f"{briefed} stamped as briefed.</p>"
        "<p>Every story ingested in the window is included, not only the ones that "
        "were sent, so score disagreements below the bars are visible. Scores are "
        "0-10 with one decimal. A band is where a score falls against the thresholds, "
        "not a record of what shipped: tier-2 selection is also capped per day. "
        "The Briefed column is the recorded fact and marks top-tier cards only.</p>"
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=None, help="window length in days")
    ap.add_argument("--dry-run", action="store_true", help="build but do not send")
    ap.add_argument("--out", type=Path, default=None, help="output .xlsx path")
    args = ap.parse_args()

    cfg = config.load_all()
    settings = cfg["settings"]
    scfg = (settings.get("briefing") or {}).get("story_file") or {}
    if not scfg.get("enabled", False):
        log.info("briefing.story_file.enabled is false — nothing to do.")
        return 0

    days = args.days or int(scfg.get("days", 7))
    profile = scfg.get("profile", "Ambulatory-Rafic")
    recipients = list(scfg.get("recipients") or [])

    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days - 1)
    window = end.isoformat() if days == 1 else f"{start.isoformat()} to {end.isoformat()}"
    out = args.out or (config.DATA_DIR / "story_files" /
                       f"story_file_{end.isoformat()}.xlsx")

    con = sqlite3.connect(config.DATA_DIR / "intel.db")
    try:
        rows = collect(con, days, settings["briefing"], profile)
    finally:
        con.close()

    if not rows:
        log.warning("No scored stories in the last %d days — not sending.", days)
        return 0

    build_workbook(rows, out, window)

    if args.dry_run:
        log.info("Dry run: story file saved, not sent.")
        return 0
    if not recipients:
        log.warning("Story file saved but NOT sent (no briefing.story_file.recipients).")
        return 0
    if not all(config.env(k, required=False) for k in SMTP_ENV_KEYS):
        log.warning("Story file saved but NOT sent (SMTP not ready).")
        return 0

    smtp_cfg = {"host": config.env("SMTP_HOST"), "port": config.env("SMTP_PORT"),
                "user": config.env("SMTP_USER"), "password": config.env("SMTP_PASS"),
                "from": config.env("EMAIL_FROM"), "to": recipients}
    subject = f'{scfg.get("subject_prefix", "Story file")} — {window}'
    emailer.send(body_html(rows, window, days), subject, smtp_cfg,
                 attachments=[(out.name, out.read_bytes())])
    log.info("Story file (%d rows) emailed to %s", len(rows), ", ".join(recipients))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
