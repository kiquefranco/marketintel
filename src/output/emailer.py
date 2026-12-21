"""HTML email rendering + SMTP delivery."""
from __future__ import annotations
import smtplib
from datetime import datetime
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from html import escape

import re

# Streamlined, scannable area labels.
AREA_LABELS = {
    "national_policy": "Policy",
    "south_florida_competitive": "South FL Providers",
    "payer_insurance": "Payer",
    "innovation_ai": "Innovation & AI",
    "public_health_risk": "Public Health",
    "reputation_media": "Reputation",
}

# Brand palette (from the team PPT) — used throughout so the email feels native.
BRAND = "#006888"      # primary (titles, section headers, links)
INK = "#313A45"        # body text
MUTED = "#6B7480"      # secondary / meta text
BRAND_TINT = "#E6EEF0"  # pale wash of BRAND, for score chips and pills

# Contacts shown in the feedback footer (same addresses as the test recipient list).
FEEDBACK_CONTACTS = ["wef28@miami.edu"]

# Per-area color coding from the PPT palette: (solid chip/bar color, text-on-chip color).
AREA_COLORS = {
    "south_florida_competitive": ("#006888", "#FFFFFF"),  # teal
    "national_policy":           ("#F47321", "#FFFFFF"),  # orange
    "payer_insurance":           ("#005030", "#FFFFFF"),  # green
    "innovation_ai":             ("#313A45", "#FFFFFF"),  # slate
    "public_health_risk":        ("#FAC7A6", "#313A45"),  # peach
    "reputation_media":          ("#C4C5C5", "#313A45"),  # gray
}
DEFAULT_AREA_COLOR = ("#313A45", "#FFFFFF")

# Abbreviations expanded as footnotes at the bottom of the email (only those that appear).
ABBREVIATIONS = {
    "UHealth": "University of Miami Health System",
    "UM": "University of Miami",
    "NIH": "National Institutes of Health",
    "CMS": "Centers for Medicare & Medicaid Services",
    "HHS": "U.S. Department of Health and Human Services",
    "FDA": "U.S. Food and Drug Administration",
    "CDC": "Centers for Disease Control and Prevention",
    "WHO": "World Health Organization",
    "340B": "the federal 340B Drug Pricing Program",
    "GME": "Graduate Medical Education",
    "PBM": "Pharmacy Benefit Manager",
    "AI": "Artificial Intelligence",
    "M&A": "Mergers & Acquisitions",
    "S&T": "Strategy & Transformation",
    "FIU": "Florida International University",
    "HCA": "Hospital Corporation of America",
    "ER": "Emergency Room",
    "EKG": "Electrocardiogram",
    "NCI": "National Cancer Institute",
    "ACA": "Affordable Care Act",
    "DRC": "Democratic Republic of the Congo",
    "COO": "Chief Operating Officer",
    "CMIO": "Chief Medical Information Officer",
    "CFO": "Chief Financial Officer",
    "CEO": "Chief Executive Officer",
    "DSH": "Disproportionate Share Hospital",
    "VA": "U.S. Department of Veterans Affairs",
    "STEMI": "ST-Elevation Myocardial Infarction",
    "RFI": "Request for Information",
    "GLP-1": "Glucagon-Like Peptide-1 (drug class)",
}


def _abbr_footnotes_html(blob: str) -> str:
    """Footnote block defining every known abbreviation that appears in `blob`."""
    found = []
    for ab, full in ABBREVIATIONS.items():
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(ab) + r"(?![A-Za-z0-9])", blob):
            found.append((ab, full))
    if not found:
        return ""
    found.sort(key=lambda x: x[0].lower())
    items = " &nbsp;·&nbsp; ".join(
        f"<b>{escape(ab)}</b> {escape(full)}" for ab, full in found)
    return (
        f'<p style="color:{MUTED};font-size:10px;line-height:1.5;margin:16px 0 0;'
        f'border-top:1px solid #E6EBF2;padding-top:8px">'
        f'<b style="color:{BRAND}">Abbreviations</b> &nbsp; {items}</p>'
    )


def render_html(briefing: dict, date_str: str, org_name: str, failing: list[str],
                greeting: str | None = None, runners: list[dict] | None = None,
                show_consider: bool = True) -> str:
    def sec(title):
        return (f'<h2 style="color:{BRAND};font-size:12px;margin:18px 0 6px;'
                f'text-transform:uppercase;letter-spacing:.04em">{escape(title)}</h2>')

    stories = briefing.get("stories", [])

    def _score(s):
        try:
            return float(s.get("llm_score"))
        except (TypeError, ValueError):
            return -1.0

    # Overall relevance score — average of the selected stories' LLM relevance (0-10).
    nums = [_score(s) for s in stories if _score(s) >= 0]
    avg = sum(nums) / len(nums) if nums else None
    avg_html = (
        f'<span style="background:{BRAND};color:#fff;font-size:11px;font-weight:bold;'
        f'padding:2px 9px;border-radius:10px;white-space:nowrap">Report relevance '
        f'{round(avg)}/10</span> <span style="color:{MUTED};font-size:10px">avg of {len(nums)} '
        f'stories</span>'
    ) if avg is not None else ""

    # Group by area for the snapshot, ordered by each area's AVERAGE relevance (high -> low).
    groups: dict[str, list] = {}
    for s in stories:
        groups.setdefault(s.get("area", ""), []).append(s)

    def _area_avg(area):
        vals = [_score(s) for s in groups[area] if _score(s) >= 0]
        return sum(vals) / len(vals) if vals else -1.0

    ordered_areas = sorted(groups, key=_area_avg, reverse=True)

    parts = [
        f'<div style="font-family:Arial,sans-serif;max-width:680px;margin:auto;color:{INK};'
        f'font-size:12px;line-height:1.4">',
        (f'<p style="font-size:12px;margin:0 0 3px">Good morning {escape(greeting)},</p>'
         if greeting else ''),
        f'<h1 style="color:{BRAND};font-size:16px;margin:0 0 2px">Market Intelligence Briefing — '
        f'{escape(date_str)}</h1>',
        f'<p style="color:{MUTED};font-size:10px;margin:0 0 6px">{escape(org_name)} · Highly '
        f'Confidential &nbsp; {avg_html}</p>',
    ]

    # Coverage snapshot — color-coded index of the day's areas, highest avg relevance first.
    snap = []
    for area in ordered_areas:
        bg, ontext = AREA_COLORS.get(area, DEFAULT_AREA_COLOR)
        a_avg = _area_avg(area)
        # Whole numbers only — the stored one-decimal precision is internal (see _fmt_score).
        avg_txt = f"{round(a_avg)}" if a_avg >= 0 else "—"
        snap.append(
            f'<span style="background:{bg};color:{ontext};font-size:10px;font-weight:bold;'
            f'padding:2px 8px;border-radius:3px;white-space:nowrap;display:inline-block;'
            f'margin:0 5px 4px 0">{escape(AREA_LABELS.get(area, area))} &nbsp;·&nbsp; avg '
            f'{avg_txt}/10 &nbsp;·&nbsp; Articles: {len(groups[area])}</span>'
        )
    parts.append(sec("Coverage snapshot"))
    parts.append('<p style="margin:0 0 4px">' + "".join(snap) + '</p>')

    # Stories — flat list ordered by relevance score, with breathing room between cards.
    fld = 'style="margin:3px 0;font-size:12px;line-height:1.4"'
    parts.append(sec("Today's Top Stories"))
    for s in sorted(stories, key=_score, reverse=True):
        area = s.get("area", "")
        bg, ontext = AREA_COLORS.get(area, DEFAULT_AREA_COLOR)
        score = _fmt_score(s.get("llm_score"))
        score_badge = (
            f'<span style="background:{BRAND_TINT};color:{BRAND};font-size:10px;font-weight:bold;'
            f'padding:1px 7px;border-radius:10px;white-space:nowrap">Relevance {score}/10</span>'
        ) if score else ""
        chip = (
            f'<span style="background:{bg};color:{ontext};font-size:10px;font-weight:bold;'
            f'padding:1px 7px;border-radius:3px;white-space:nowrap">'
            f'{escape(AREA_LABELS.get(area, area))}</span>'
        )
        # "What UHealth should consider" — strip any echoed label the model prepends.
        # Hidden entirely when show_consider is False (config: briefing.show_consider_section).
        ns = (s.get("next_steps") or s.get("watch_next", "")) if show_consider else ""
        ns = re.sub(r"^\s*what uhealth should consider:?\s*", "", ns, flags=re.I)
        pub = _fmt_date(s.get("published"))
        pub_html = (f'<span style="color:{MUTED};font-size:10px">&nbsp;·&nbsp; {escape(pub)}</span>'
                    if pub and pub != "—" else "")
        # Link health — if the URL is missing or verified broken, link out is unsafe; note it.
        url = s.get("url", "") or ""
        link_broken = (s.get("link_ok") is False) or (not url) or url == "#"
        # Headline = one-sentence executive topline (falls back to the raw article title).
        headline = escape(s.get("topline") or s.get("title", ""))
        title_html = (f'<a href="{escape(url)}" style="color:{INK};text-decoration:none">{headline}</a>'
                      if url and url != "#" else headline)
        broken_note = (' <span style="color:#A33;font-size:10px;font-weight:normal">'
                       '(link unavailable — search the headline)</span>' if link_broken else '')
        parts.append(
            f'<div style="border-left:4px solid {bg};padding:6px 11px;margin:10px 0;'
            f'background:#F7F9FC">'
            f'<p style="margin:0 0 3px">{chip}&nbsp; {score_badge}'
            f'<span style="color:{MUTED};font-size:10px">&nbsp; {escape(s.get("source", ""))}</span>'
            f'{pub_html}</p>'
            f'<p style="margin:0 0 3px;font-size:13px"><b>{title_html}</b>{broken_note}</p>'
            # Defense-in-depth: never render a labeled section with no content (an empty
            # "Why it matters:" in a sent briefing reads as a broken product).
            + (f'<p {fld}><b>What happened:</b></p>'
               + _bullets_html(s.get("what_happened"), "font-size:12px;color:#333;")
               if _bullets(s.get("what_happened")) else "")
            + (f'<p {fld}><b>Why it matters:</b> {escape(s.get("why_it_matters") or "")}</p>'
               if str(s.get("why_it_matters") or "").strip() else "")
            + (f'<p {fld}><b>Additional context:</b> {escape(s.get("context") or "")}</p>'
               if str(s.get("context") or "").strip() else "")
            + (f'<p {fld}><b>What UHealth should consider:</b> {escape(ns)}</p>' if ns else "")
            + '</div>'
        )

    # "Also worth noting" — the second tier: lighter items that did NOT clear the bar.
    # Rendered compactly (headline + area + score only), never as story cards, so a slow
    # news day never dresses filler up as a headline story.
    if runners:
        parts.append(sec("Also worth noting"))
        for a in runners:
            r_area = a.get("area", "")
            r_bg, r_ontext = AREA_COLORS.get(r_area, DEFAULT_AREA_COLOR)
            sc = _fmt_score(a.get("llm_score"))
            sc_txt = (f'<span style="color:{MUTED};font-size:10px">&nbsp;·&nbsp; {sc}/10</span>'
                      if sc else "")
            r_chip = (
                f'<span style="background:{r_bg};color:{r_ontext};font-size:9px;font-weight:bold;'
                f'padding:1px 6px;border-radius:3px;white-space:nowrap">'
                f'{escape(AREA_LABELS.get(r_area, r_area))}</span>'
            )
            r_url = a.get("url", "") or "#"
            parts.append(
                f'<p style="margin:3px 0;font-size:11px"><a href="{escape(r_url)}" '
                f'style="color:{INK};text-decoration:none">{escape(a.get("title", ""))}</a> '
                f'&nbsp;{r_chip}{sc_txt}</p>'
            )

    if failing:
        parts.append(
            f'<p style="color:#A33;font-size:10px;margin:10px 0 0">Source health alert — no items '
            f'for 2+ days: {escape(", ".join(failing))}</p>'
        )

    # Abbreviation footnotes — scan everything visible in the email body.
    blob = " ".join(
        f'{s.get("title","")} {" ".join(_bullets(s.get("what_happened")))} {s.get("why_it_matters","")} '
        f'{(s.get("next_steps","") or s.get("watch_next","")) if show_consider else ""} '
        f'{AREA_LABELS.get(s.get("area",""), "")}'
        for s in stories
    )
    parts.append(_abbr_footnotes_html(blob))

    # Feedback / distribution-list footer.
    contacts = " or ".join(
        f'<a href="mailto:{escape(e)}" style="color:{BRAND}">{escape(e)}</a>'
        for e in FEEDBACK_CONTACTS)
    if contacts:
        parts.append(
            f'<p style="color:{MUTED};font-size:10px;line-height:1.5;margin:12px 0 0">'
            f'We welcome your input and are continuously refining this briefing. To share '
            f'feedback or make subscription / distribution-list changes, please contact '
            f'{contacts}.</p>'
        )
    parts.append(f'<p style="color:#bbb;font-size:10px;margin:6px 0 0">Generated automatically by '
                 f'the Market Intelligence Platform.</p></div>')
    return "".join(parts)


def _fmt_date(value: str | None) -> str:
    """Best-effort YYYY-MM-DD from an ISO or RFC-822 date string."""
    if not value:
        return "—"
    s = str(value).strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return s[:10] if len(s) >= 10 else s


def _bullets(value) -> list[str]:
    """Normalize a story's `what_happened` into a list of bullet strings.

    Since 2026-08-25 synthesis returns an ARRAY of short facts instead of a paragraph.
    Briefings saved before that (and the --no-llm dev path) hold a plain string, so both
    forms are accepted: a legacy string becomes a single bullet rather than breaking the
    render. Blank entries are dropped so an empty section is never labeled.
    """
    if value is None:
        return []
    if isinstance(value, str):
        v = value.strip()
        return [v] if v else []
    if isinstance(value, (list, tuple)):
        return [str(x).strip().lstrip("-•*").strip() for x in value if str(x).strip()]
    v = str(value).strip()
    return [v] if v else []


def _bullets_html(value, style: str = "") -> str:
    """<ul> of what_happened bullets, or '' when there is nothing to show."""
    items = _bullets(value)
    if not items:
        return ""
    lis = "".join(f'<li style="margin:0 0 3px">{escape(b)}</li>' for b in items)
    return (f'<ul style="{style}margin:3px 0 6px;padding-left:18px">{lis}</ul>')


def _bullets_text(value) -> list[str]:
    """Plain-text bullet lines for the text digest."""
    return [f"    - {b}" for b in _bullets(value)]


def _fmt_score(value) -> str:
    """Format an LLM relevance score for READER display, or '' if missing.

    Scores are stored to one decimal (7.4) — that precision exists to rank items that would
    otherwise tie, and it is deliberately NOT shown to the reader: a briefing that argues 7.4
    vs 7.2 in the inbox invites the wrong conversation. The decimal is surfaced only in the
    feedback/review workbook, where calibrating it is the whole point.

    TRUNCATED, not rounded, so the badge never contradicts the bar: with the cut at 8.0, a
    7.9 item shows 7 rather than rounding up to an 8 that did not make the briefing.
    """
    if value is None or value == "":
        return ""
    try:
        return str(int(float(value)))
    except (TypeError, ValueError):
        return ""


def _norm_url(u: str | None) -> str:
    """Normalize a URL for matching (drop scheme, www, query, fragment, trailing /)."""
    if not u:
        return ""
    u = str(u).strip().lower().split("?")[0].split("#")[0].rstrip("/")
    for prefix in ("https://", "http://"):
        if u.startswith(prefix):
            u = u[len(prefix):]
    if u.startswith("www."):
        u = u[4:]
    return u


def _runner_lines_text(runners: list[dict] | None) -> list[str]:
    """Plain-text second tier — title, score, link only (never a full story block)."""
    if not runners:
        return []
    out = ["", "—" * 30, "ALSO WORTH NOTING:", ""]
    for a in runners:
        sc = _fmt_score(a.get("llm_score"))
        tag = f" (LLM relevance {sc}/10)" if sc else ""
        out.append(f'- {a.get("title", "")}{tag}\n  {a.get("url", "")}')
    return out


def _runners_html(runners: list[dict] | None) -> str:
    """HTML second tier — 'Also worth noting'. Lighter items that did NOT clear the
    selection bar: headline (linked), score and source only, never a full story card."""
    if not runners:
        return ""
    rows = [
        '<div style="margin-top:30px;border-top:1px solid #ddd;padding-top:14px">'
        f'<p style="color:{BRAND};font-size:13px;font-weight:bold;margin:0 0 8px">'
        'Also worth noting</p>'
    ]
    for a in runners:
        sc = _fmt_score(a.get("llm_score"))
        tag = (f'<span style="color:#888">&nbsp;·&nbsp;LLM relevance {sc}/10</span>') if sc else ""
        src = escape(str(a.get("source", "") or ""))
        src_txt = f'<span style="color:#aaa">&nbsp;·&nbsp;{src}</span>' if src else ""
        url = escape(str(a.get("url", "") or "#"))
        title = escape(str(a.get("title", "")))
        rows.append(
            f'<p style="margin:5px 0;font-size:13px">'
            f'<a href="{url}" style="color:{BRAND}">{title}</a>{tag}{src_txt}</p>'
        )
    rows.append("</div>")
    return "".join(rows)


def _article_meta_lookup(articles: list[dict] | None):
    """Index the source DB rows, and return `lookup(story) -> meta` for the digests.

    The synthesized story carries no Captured/Published date, source or area — the LLM
    does not produce them — so each story is matched back to its DB row by normalized
    URL, falling back to an exact lowercased title, and an unmatched story gets {}.
    Both digest renderers built this index and ran this lookup with identical code.
    """
    by_url, by_title = {}, {}
    for a in articles or []:
        meta = {"fetched": a.get("fetched"), "published": a.get("published"),
                "source": a.get("source"), "area": a.get("area"),
                "llm_score": a.get("llm_score")}
        if a.get("url"):
            by_url[_norm_url(a["url"])] = meta
        if a.get("title"):
            by_title[str(a["title"]).strip().lower()] = meta

    def lookup(story: dict) -> dict:
        return (by_url.get(_norm_url(story.get("url", "")))
                or by_title.get(str(story.get("title", "")).strip().lower())
                or {})
    return lookup


def render_digest(stories: list[dict], date_str: str, org_short: str,
                  articles: list[dict] | None = None, top_n: int = 5,
                  runners: list[dict] | None = None,
                  show_consider: bool = True) -> str:
    """Plain-text digest of the top N stories in the per-story bullet format.

    `articles` are the source DB rows; we match each story to one (by URL, then by
    title) to fill Captured/Published dates that the LLM doesn't produce.
    """
    meta_for = _article_meta_lookup(articles)

    out = [f"Market Intelligence Briefing — {date_str}", ""]
    for s in stories[:top_n]:
        meta = meta_for(s)
        captured = _fmt_date(meta.get("fetched"))
        published = _fmt_date(s.get("published") or meta.get("published"))
        src = meta.get("source") or s.get("source", "")
        area = meta.get("area") or s.get("area", "")
        area_label = AREA_LABELS.get(area, area)
        label = s.get("coverage_label") or f'{src or "source"} coverage'
        url = s.get("url", "")
        score = _fmt_score(meta.get("llm_score") if meta.get("llm_score") is not None
                           else s.get("llm_score"))
        title_line = s.get("title", "")
        if score:
            title_line = f'{title_line}  (LLM relevance {score}/10)'
        out += [
            f'[{area_label}]  ·  {src}',
            title_line,
            "",
            '* What happened:', *_bullets_text(s.get("what_happened")),
            f'* Why it matters to {org_short}: {s.get("why_it_matters", "")}',
            f'* Institutional exposure: {s.get("exposure", "")}',
        ] + (
            # Hidden when show_consider is False (config: briefing.show_consider_section).
            [f'* What to watch next: {s.get("watch_next", "")}'] if show_consider else []
        ) + [
            f'* Supporting coverage: Read more through [{label}]({url})',
            f'* Captured Date: {captured}',
            f'* Published Date: {published}',
            "",
        ]
    for line in _runner_lines_text(runners):
        out.append(line)
    return "\n".join(out).rstrip() + "\n"


def render_digest_html(stories: list[dict], date_str: str, org_short: str,
                       articles: list[dict] | None = None, top_n: int = 5,
                       runners: list[dict] | None = None,
                       show_consider: bool = True) -> str:
    """HTML version of the digest — same content, with larger article titles."""
    meta_for = _article_meta_lookup(articles)

    parts = [
        '<div style="font-family:Arial,sans-serif;max-width:680px;margin:auto;'
        f'color:{INK};font-size:14px;line-height:1.5">',
        f'<p style="color:{BRAND};font-size:15px;font-weight:bold;margin:0 0 4px">'
        f'Market Intelligence Briefing — {escape(date_str)}</p>',
    ]
    for s in stories[:top_n]:
        meta = meta_for(s)
        captured = _fmt_date(meta.get("fetched"))
        published = _fmt_date(s.get("published") or meta.get("published"))
        src = meta.get("source") or s.get("source", "")
        area = meta.get("area") or s.get("area", "")
        area_label = AREA_LABELS.get(area, area)
        label = s.get("coverage_label") or f'{src or "source"} coverage'
        url = escape(s.get("url", ""))
        score = _fmt_score(meta.get("llm_score") if meta.get("llm_score") is not None
                           else s.get("llm_score"))
        score_html = (
            f'<span style="font-size:13px;color:#6b7a90;font-weight:normal;white-space:nowrap">'
            f'&nbsp;&nbsp;<span style="background:{BRAND_TINT};color:{BRAND};padding:1px 7px;'
            f'border-radius:10px">LLM relevance {score}/10</span></span>'
        ) if score else ""
        # Background line (earlier reporting) — rendered ONLY when the story has a history.
        # Requires the background sentence itself: a bare list of links is not context.
        ac = s.get("additional_context") or {}
        ac_html = ""
        if ac.get("summary"):
            def _links(items):
                return " &nbsp;·&nbsp; ".join(
                    f'<a href="{escape(r.get("url",""))}" style="color:{BRAND}">'
                    f'{escape((r.get("title") or "source")[:80])}</a>'
                    f'{(" (" + escape(r["date"]) + ")") if r.get("date") else ""}'
                    for r in (items or []) if r.get("url"))
            prior_links = _links(ac.get("related"))
            web_links = _links(ac.get("web"))
            ac_html = (
                f'<p style="margin:5px 0;background:#F7F9FC;border-left:3px solid #6b7a90;'
                f'padding:6px 10px"><b>Background:</b> {escape(ac.get("summary",""))}'
                + (f'<br><span style="font-size:12px;color:#666">Earlier reporting: {web_links}</span>' if web_links else "")
                + (f'<br><span style="font-size:12px;color:#666">Prior coverage: {prior_links}</span>' if prior_links else "")
                + '</p>')
        parts.append(
            f'<p style="margin:26px 0 2px">'
            f'<span style="background:{BRAND};color:#fff;font-size:11px;font-weight:bold;'
            f'padding:2px 8px;border-radius:3px;letter-spacing:.03em">{escape(area_label)}</span>'
            f'<span style="color:#888;font-size:12px">&nbsp;&nbsp;{escape(src)}</span></p>'
            f'<h2 style="font-size:21px;color:{BRAND};margin:2px 0 8px">'
            f'{escape(s.get("title", ""))}{score_html}</h2>'
            f'<p style="margin:5px 0 2px"><b>What happened:</b></p>'
            + _bullets_html(s.get("what_happened"))
            + f'<p style="margin:5px 0"><b>Why it matters to {escape(org_short)}:</b> '
            f'{escape(s.get("why_it_matters", ""))}</p>'
            f'<p style="margin:5px 0"><b>Institutional exposure:</b> {escape(s.get("exposure", ""))}</p>'
            # Hidden when show_consider is False (config: briefing.show_consider_section).
            + (f'<p style="margin:5px 0"><b>What to watch next:</b> '
               f'{escape(s.get("watch_next", ""))}</p>' if show_consider else "")
            + f'{ac_html}'
            f'<p style="margin:5px 0"><b>Supporting coverage:</b> '
            f'<a href="{url}" style="color:{BRAND}">{escape(label)}</a></p>'
            f'<p style="margin:5px 0;color:#666;font-size:12px">'
            f'Captured: {captured} &nbsp;·&nbsp; Published: {published}</p>'
        )
    parts.append(_runners_html(runners))
    parts.append("</div>")
    return "".join(parts)


def render_quiet_html(date_str: str, org_name: str, lookback_hours: int,
                      failing: list[str] | None = None,
                      runners: list[dict] | None = None,
                      greeting: str | None = None) -> str:
    """Short 'nothing material today' note — sent so a quiet day isn't silent.

    `greeting` renders the same "Good morning <name>," line as render_html, so a quiet
    day can be delivered per profile as individual emails rather than one shared note
    with everybody in the To: line (which is what happened on 2026-09-04, and which also
    silently dropped any profile not on briefing.digest_recipients, e.g. AXS).
    """
    days = max(1, round(lookback_hours / 24))
    parts = [
        '<div style="font-family:Arial,sans-serif;max-width:680px;margin:auto;'
        f'color:{INK};font-size:14px;line-height:1.5">',
        (f'<p style="font-size:12px;margin:0 0 3px">Good morning {escape(greeting)},</p>'
         if greeting else ''),
        f'<p style="color:{BRAND};font-size:15px;font-weight:bold;margin:0 0 8px">'
        f'Market Intelligence Briefing — {escape(date_str)}</p>',
        f'<p>No developments cleared the relevance threshold over the past {days} days — '
        f'nothing material to report this morning for {escape(org_name)}.</p>',
        '<p style="color:#666;font-size:12px">This is an automated note confirming the '
        'briefing ran; it is not a delivery error.</p>',
    ]
    # A quiet day still shows what moved — as the compact second tier, never as stories.
    if runners:
        parts.append(_runners_html(runners))
    if failing:
        parts.append(
            '<p style="color:#A33;font-size:12px">Note: these sources have returned nothing '
            f'for 2+ days, so coverage may be incomplete — {escape(", ".join(failing))}.</p>'
        )
    parts.append("</div>")
    return "".join(parts)


def send(body: str, subject: str, smtp_cfg: dict, subtype: str = "html",
         attachments: list[tuple[str, bytes]] | None = None):
    """Send one email. `attachments` is a list of (filename, raw bytes) pairs.

    With no attachments the structure is unchanged from before: a single
    multipart/alternative carrying the body. With attachments the body is nested
    inside a multipart/mixed, because a binary part in an "alternative" container
    tells the client it is an interchangeable rendering of the body and some
    clients then hide it.
    """
    inner = MIMEMultipart("alternative")
    inner.attach(MIMEText(body, subtype))
    if attachments:
        msg = MIMEMultipart("mixed")
        msg.attach(inner)
        for filename, raw in attachments:
            part = MIMEApplication(raw)
            part.add_header("Content-Disposition", "attachment", filename=filename)
            msg.attach(part)
    else:
        msg = inner
    msg["Subject"] = subject
    msg["From"] = smtp_cfg["from"]
    msg["To"] = ", ".join(smtp_cfg["to"])
    with smtplib.SMTP(smtp_cfg["host"], int(smtp_cfg["port"])) as server:
        server.starttls()
        server.login(smtp_cfg["user"], smtp_cfg["password"])
        server.sendmail(smtp_cfg["from"], smtp_cfg["to"], msg.as_string())
