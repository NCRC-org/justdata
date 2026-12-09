"""Social preview image for a share: one table of the report, 1200x630 PNG.

Drawn once, in the admin's request when the share is made, from the stored report data
with Pillow (already a dependency), and kept with the share in Firestore. A visitor or a
link-preview crawler only ever reads the stored PNG.

Why drawn here and not screenshotted with headless Chromium: the Docker image installs the
playwright package but never runs `playwright install` or the Chromium system libraries,
so no browser exists on Cloud Run. Adding one means a much larger image, a browser
launch inside a web request, and a page whose tables are drawn by JavaScript that would
have to load and finish first. Drawing from the stored rows has no browser, no network
call, and takes well under a second.

The table, by report type (in the page's own wording and number formats):
    DataExplorer Lender  Section 2, Table 1: Loans by race and ethnicity, lender against peers
                         (section2.by_purpose['all'], the first purpose view: all loans, or the
                         one chosen purpose). Lender, Peers, Diff. under each year; the
                         earliest years are left out when they do not fit (Jay, 2026-12-08).
    DataExplorer Area    Table 2: Originations (or Applications) by loan purpose, or "for
                         home purchase" etc. when one purpose was chosen (loan_purpose_over_time):
                         the lending table after the population table in Section 1. The page
                         draws it as a bar chart; here it is a table, one row per chosen
                         purpose and one column per year (Jay, 2026-12-08). A report without it
                         uses Table 1: Adult population by race and ethnicity
                         (historical_census_data, population-weighted across counties).
    LendSight            Table 1: Loans by Race and Ethnicity (demographic_overview)
    BizSight             Table 1: County Summary, Number of Loans (county_summary_table)
    BranchSight          Table 1: Yearly Branch Summary (summary). The Geography Context
                         table above it is census background, not the report's own data.

Under the report title, the share's one-sentence summary is drawn as a subtitle when it fits
on one line at its size; otherwise it is left out.

A table taller than the frame shows the title and as many rows as fit, then "See the full
report". Text is never drawn smaller than the sizes below; columns that do not fit are left
out (earlier years first) and the footer says so. Any failure returns None, and the share
then uses the JustData logo.
"""
import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

W, H = 1200, 630
PAD = 48
NO_DATA = "—"          # the reports' own no-data mark in table cells
FONT_DIR = Path(__file__).resolve().parents[1] / "pdf" / "fonts"
TOKENS_CSS = Path(__file__).resolve().parents[1] / "web" / "static" / "css" / "tokens.css"

TITLE_PX, HEADING_PX, CELL_PX, FOOT_PX = 40, 26, 22, 18
SUBTITLE_PX = 22
BAND_H, BAND_SUBTITLE_H = 112, 148
ROW_H, HEAD_ROW_H = 40, 44
MIN_NUM_COL = 118
FIRST_COL_MIN, FIRST_COL_MAX = 300, 470


@dataclass
class Table:
    heading: str
    columns: List[str]
    rows: List[List[str]]
    total_rows: set = field(default_factory=set)     # row indexes drawn bold
    source: str = ""
    # Grouped columns (the Lender Report's Lender / Peers / Diff. under each year):
    # group_labels[i] heads columns 1 + i*group_size .. ; groups are dropped whole, earliest first.
    group_labels: List[str] = field(default_factory=list)
    group_size: int = 1
    # Marks a cell may end with, and what they mean, e.g. {"*": "Statistically significant gap."}.
    # The footer explains only the marks that appear in the cells actually drawn.
    marks: Dict[str, str] = field(default_factory=dict)


def mark_legend(table: "Table", rows: List[List[str]], cols: List[int]) -> str:
    """'* Statistically significant gap. † Too few loans to test.' for the marks present in the drawn
    cells (rows shown, columns kept), in the order table.marks lists them; '' when none."""
    present = [m for m in table.marks
               if any(ci < len(r) and m in str(r[ci]) for r in rows for ci in cols)]
    return " ".join(f"{m} {table.marks[m]}" for m in present)


# ---- number formats (the pages' own) -----------------------------------------

def _num(v) -> Optional[float]:
    try:
        if v is None or v == "" or isinstance(v, bool):
            return None
        n = float(str(v).replace(",", "")) if isinstance(v, str) else float(v)
        return n if n == n and abs(n) != float("inf") else None
    except (TypeError, ValueError):
        return None


def js_round(n: float, places: int = 0):
    """Rounding as the pages do it (JavaScript toFixed and Math.round): an exact half goes
    toward positive infinity (41.25 -> 41.3, 2.5 -> 3), not to the even digit as Python's
    round() does."""
    from decimal import ROUND_HALF_DOWN, ROUND_HALF_UP, Decimal
    q = Decimal(1).scaleb(-places)
    d = Decimal(n).quantize(q, rounding=ROUND_HALF_UP if n >= 0 else ROUND_HALF_DOWN)
    return int(d) if places == 0 else d


def _already_formatted(v) -> Optional[str]:
    """A value the server sent as display text ("10.1%", "$1,200", "+1.0pp", the em dash)
    is drawn as it is: only raw numbers are formatted here, so no unit is ever doubled."""
    if isinstance(v, str) and v.strip() and _num(v) is None:
        return v.strip()
    return None


def fmt_int(v) -> str:
    shown = _already_formatted(v)
    if shown is not None:
        return shown
    n = _num(v)
    return NO_DATA if n is None else f"{js_round(n):,}"


def fmt_pct(v) -> str:
    shown = _already_formatted(v)
    if shown is not None:
        return shown
    n = _num(v)
    return NO_DATA if n is None else f"{js_round(n, 1)}%"


def signed_int(v) -> str:
    shown = _already_formatted(v)
    if shown is not None:
        return shown
    n = _num(v)
    if n is None:
        return NO_DATA
    return ("+" if n > 0 else "") + f"{js_round(n):,}"


def _text(v) -> str:
    return NO_DATA if v is None or v == "" else str(v)


def _years(cols) -> List[str]:
    return sorted(c for c in cols if re.fullmatch(r"\d{4}", str(c)))


def _year_span(years) -> str:
    ys = [str(y) for y in years]
    return "" if not ys else (ys[0] if len(ys) == 1 else f"{ys[0]} to {ys[-1]}")


# ---- first table per report type ----------------------------------------------

def _unified(heading, label, data, total_names, source) -> Optional[Table]:
    """LendSight's year-by-year table as ls_tables.js draws it: label, years, Change."""
    if not data:
        return None
    cols = list(data[0].keys())
    years = [c for c in cols if c not in ("Metric", "Population Share (%)") and not c.startswith("Change")
             and str(c)[:4].isdigit()]
    years.sort()
    change = next((c for c in cols if c == "Change" or c.startswith("Change Over Time")), None)
    rows, totals = [], set()
    for i, r in enumerate(data):
        row = [_text(r.get("Metric"))] + [_text(r.get(y)) for y in years]
        if change:
            row.append(_text(r.get(change)))
        rows.append(row)
        if r.get("Metric") in total_names:
            totals.add(i)
    return Table(heading, [label] + years + (["Change"] if change else []), rows, totals, source)


def _lendsight(report: Dict) -> Optional[Table]:
    data = (report.get("data") or {}).get("demographic_overview") or []
    years = _year_span(_years(data[0].keys())) if data else ""
    return _unified("Table 1: Loans by Race and Ethnicity", "Race / Ethnicity", data, {"Total Loans"},
                    f"Source: HMDA{', ' + years if years else ''}.")


def _branchsight(report: Dict) -> Optional[Table]:
    rows = (report.get("data") or {}).get("summary") or []
    if not rows:
        return None
    years = _years(rows[0].keys())
    data = []
    for r in rows:
        row = {"Metric": r.get("Variable")}
        row.update({y: fmt_int(r.get(y)) for y in years})
        row["Change"] = signed_int(r.get("Net Change"))
        data.append(row)
    return _unified("Table 1: Yearly Branch Summary", "Variable", data, {"Total Branches"},
                    f"Source: FDIC Summary of Deposits, {_year_span(years)}.")


def _bizsight(report: Dict) -> Optional[Table]:
    county = report.get("county_summary_table") or []
    rows = [r for r in county if "Loans" in str(r.get("Variable") or r.get("variable") or "")
            and "Amount" not in str(r.get("Variable") or r.get("variable") or "")]
    if not rows:
        return None
    years = _years(county[0].keys())
    first, last = years[0], years[-1]

    def value(var, v):
        return fmt_pct(v) if "%" in var else fmt_int(v)

    def change(var, a, b):
        a, b = _num(a), _num(b)
        if a is None or b is None:
            return NO_DATA
        if "%" in var:
            pp = b - a
            return ("+" if pp >= 0 else "") + f"{js_round(pp, 1)}pp"
        if not a:
            return NO_DATA
        pc = (b - a) / a * 100
        return ("+" if pc >= 0 else "") + f"{js_round(pc, 1)}%"

    data = []
    for r in rows:
        var = str(r.get("Variable") or r.get("variable") or "")
        row = {"Metric": var}
        row.update({y: value(var, r.get(y)) for y in years})
        row["Change"] = change(var, r.get(first), r.get(last))
        data.append(row)
    return _unified(f"Table 1: County Summary, Number of Loans ({first} to {last})", "Variable", data,
                    {"Total Loans"}, f"Source: FFIEC CRA small business data, {first} to {last}.")


_DE_UNIT_RULES = ((r"\bLoans\b", "Applications"), (r"\bloans\b", "applications"),
                  (r"\bOriginations\b", "Applications"), (r"\boriginations\b", "applications"))
_PURPOSE_LONG = {"purchase": "Home purchase", "refinance": "Refinance", "equity": "Home equity"}
_PURPOSE_SHORT = {"purchase": "Purchase", "refinance": "Refinance", "equity": "Home equity"}
_PURPOSE_FROM_PANEL = {"home-purchase": "purchase", "refinance": "refinance", "home-equity": "equity"}


def _de_t(apps: bool, text: str) -> str:
    """de_units.js t(): loan wording becomes application wording when applications were chosen."""
    if not apps or text is None:
        return text
    for pattern, repl in _DE_UNIT_RULES:
        text = re.sub(pattern, repl, text)
    return text


def _de_first_view_label(apps: bool, chosen) -> str:
    """The label of the first Section 2 view (de_units.js purposeViews): All loans, the two
    chosen purposes, or the one chosen purpose."""
    order = ["purchase", "refinance", "equity"]
    picked = []
    for p in ([chosen] if isinstance(chosen, str) else list(chosen or [])):
        k = _PURPOSE_FROM_PANEL.get(p, p)
        if k in order and k not in picked:
            picked.append(k)
    picked = [k for k in order if k in picked] or order
    if len(picked) == 3:
        return "All applications" if apps else "All loans"
    if len(picked) == 2:
        return f"{_PURPOSE_SHORT[picked[0]]} and {_PURPOSE_LONG[picked[1]].lower()}"
    return _PURPOSE_LONG[picked[0]]


def _de_lender(result: Dict) -> Optional[Table]:
    """Section 2, Table 1 as de_lender_tables.js draws it: the first purpose view (by_purpose
    'all', which is the single chosen purpose when only one was chosen), lender, peers and
    the difference for each year. Shares drop their % sign under the "(%)" measure name;
    Total Loans keeps its count and has no difference."""
    rd, md = result.get("report_data") or {}, result.get("metadata") or {}
    f = md.get("filters") or {}
    apps = rd.get("data_type") == "applications" or md.get("data_type") == "applications" \
        or f.get("actionTaken") == "application"
    rows_in = (((rd.get("section2") or {}).get("by_purpose") or {}).get("all") or {}).get("loans_by_race_ethnicity") or []
    if not rows_in:
        return None
    years = sorted({m.group(1) for c in rows_in[0] for m in [re.match(r"^(\d{4})_Subject$", c)] if m})
    if not years:
        return None

    def cell(v, is_total):
        if v is None or v == "" or v == "N/A":
            return NO_DATA
        return str(v) if is_total else str(v).replace("%", "", 1)

    def diff(r, y):
        raw = r.get(f"{y}_Diff")
        if raw is None or raw in ("", NO_DATA, "N/A"):
            return NO_DATA
        return str(raw) + ("\u2020" if r.get(f"{y}_Diff_Tested") is False else "")

    rows, totals = [], set()
    for i, r in enumerate(rows_in):
        metric = str(r.get("Metric") or "")
        label = re.sub(r"\([^)]+\)", "", metric).strip()
        is_total = label == "Total Loans"
        shown = _de_t(apps, label if is_total else f"{label} (%)")
        row = [shown]
        for y in years:
            row += [cell(r.get(f"{y}_Subject"), is_total), cell(r.get(f"{y}_Peer"), is_total),
                    NO_DATA if is_total else diff(r, y)]
        rows.append(row)
        if is_total:
            totals.add(i)
    view = _de_first_view_label(apps, (md.get("hmda_filters") or {}).get("loan_purpose"))
    span = _year_span(years)
    return Table(_de_t(apps, f"Table 1: Loans by race and ethnicity ({view})"),
                 ["Measure"] + ["Lender", "Peers", "Diff."] * len(years), rows, totals,
                 _de_t(apps, f"Source: HMDA, {span}. Lender compared with peers. Differences in percentage points."),
                 group_labels=years, group_size=3,
                 marks={"*": "Statistically significant gap.", "†": _de_t(apps, "Too few loans to test.")})


POP_GROUPS = [("white_percentage", "White"), ("black_percentage", "Black"), ("hispanic_percentage", "Hispanic"),
              ("asian_percentage", "Asian"), ("native_american_percentage", "Native American"),
              ("hopi_percentage", "Hawaiian or Pacific Islander"), ("multi_racial_percentage", "Multiracial")]


def _period_label(key, sample) -> str:
    if key == "census2010":
        return "2010 Census"
    if key == "census2020":
        return "2020 Census"
    y = _num((sample or {}).get("year") or (sample or {}).get("data_year"))
    return f"{int(y) - 4} to {int(y)} ACS" if y else "Latest ACS"


def _de_area(result: Dict) -> Optional[Table]:
    """de_area_report.js population(): population-weighted shares across the counties."""
    census = result.get("historical_census_data") or {}
    periods = []
    for key in ("census2010", "census2020", "acs"):
        total, sums, sample = 0.0, {}, None
        for geo in census.values():
            p = ((geo or {}).get("time_periods") or {}).get(key)
            d = (p or {}).get("demographics") or {}
            tp = _num(d.get("total_population"))
            if not tp:
                continue
            sample = sample or p
            total += tp
            for g, _ in POP_GROUPS:
                sums[g] = sums.get(g, 0.0) + (_num(d.get(g)) or 0.0) * tp / 100
        if total:
            periods.append((_period_label(key, sample), total, {g: sums.get(g, 0.0) / total * 100 for g, _ in POP_GROUPS}))
    if not periods:
        return None
    latest = periods[-1][2]
    groups = [(g, label) for g, label in POP_GROUPS if latest[g] >= 1]
    rows = [["Population"] + [fmt_int(p[1]) for p in periods]]
    rows += [[label] + [fmt_pct(p[2][g]) for p in periods] for g, label in groups]
    return Table("Table 1: Adult population by race and ethnicity", ["Group"] + [p[0] for p in periods], rows,
                 {0}, "Source: US Census Bureau, 2010 and 2020 Censuses and ACS 5-year estimates.")


_AREA_PURPOSES = (("purchase", "Home Purchase", "home purchase"), ("refinance", "Refinance", "refinance"),
                  ("equity", "Home Equity", "home equity"))


def _de_area_chosen(md: Dict) -> List[str]:
    """de_units.js chosenPurposes on the Area Report's filters.loanPurpose."""
    raw = (md.get("filters") or {}).get("loanPurpose")
    picked = []
    for p in ([raw] if isinstance(raw, str) else list(raw or [])):
        k = _PURPOSE_FROM_PANEL.get(p, p)
        if k not in picked:
            picked.append(k)
    keys = [k for k, _, _ in _AREA_PURPOSES if k in picked]
    return keys or [k for k, _, _ in _AREA_PURPOSES]


def _de_area_lending(result: Dict) -> Optional[Table]:
    """Section 1, Table 2 as de_area_report.js draws it (deCountChartTitle and barChart on
    loan_purpose_over_time): its title, the chosen purposes that have any loans, and the
    count for each year, in the page's number format (whole numbers with commas)."""
    rd, md = result.get("report_data") or {}, result.get("metadata") or {}
    data = [r for r in (rd.get("loan_purpose_over_time") or []) if isinstance(r, dict) and _num(r.get("year")) is not None]
    if not data:
        return None
    from justdata.shared.sharing.sources import de_is_applications
    unit = "Applications" if de_is_applications(result) else "Originations"
    chosen = _de_area_chosen(md)
    data.sort(key=lambda r: _num(r.get("year")))
    years = [str(int(_num(r.get("year")))) for r in data]
    purposes = [(key, label) for key, label, _ in _AREA_PURPOSES
                if key in chosen and any(_num(r.get(label)) for r in data)]
    if not purposes:
        return None
    rows = [[label] + [fmt_int(_num(r.get(label)) or 0) for r in data] for _, label in purposes]
    one = dict((k, words) for k, _, words in _AREA_PURPOSES)[chosen[0]] if len(chosen) == 1 else None
    heading = f"Table 2: {unit}" + (f" for {one}" if one else " by loan purpose")
    return Table(heading, ["Loan purpose"] + years, rows, set(),
                 f"Source: HMDA, {_year_span(years)}. Home equity is HMDA loan purposes 2 and 4.")


def first_table(app: str, payload: Dict) -> Optional[Table]:
    """The table the preview shows. payload: the DataExplorer result, or a Sight app's
    /report-data answer. The Area Report uses its Table 2 (lending by loan purpose) and
    falls back to Table 1 (population) when a stored report has no lending table."""
    if app == "dataexplorer":
        if (payload.get("metadata") or {}).get("lender"):
            return _de_lender(payload)
        table = _de_area_lending(payload)
        return table if table and table.rows else _de_area(payload)
    return {"lendsight": _lendsight, "bizsight": _bizsight, "branchsight": _branchsight}[app](payload)


# ---- drawing ------------------------------------------------------------------

def _tokens() -> Dict[str, str]:
    raw = dict(re.findall(r"--([a-zA-Z0-9-]+)\s*:\s*([^;]+);", TOKENS_CSS.read_text(encoding="utf-8")))

    def hexof(name, seen=()):
        v = raw.get(name, "").split("/*")[0].strip()
        m = re.fullmatch(r"var\(--([a-zA-Z0-9-]+)\)", v)
        if m and name not in seen:
            return hexof(m.group(1), seen + (name,))
        return v if re.fullmatch(r"#[0-9A-Fa-f]{6}", v) else None

    fallback = {"color-bg-dark": "#034EA0", "color-fg-on-dark": "#FFFFFF", "color-fg": "#000000",
                "color-fg-muted": "#555555", "color-divider": "#DDDDDD", "color-bg-muted": "#F5F5F5",
                "ncrc-cyan": "#2FADE3", "color-bg-brand-soft": "#E6EEF7"}
    return {k: hexof(k) or v for k, v in fallback.items()}


def _font(px, bold=False):
    from PIL import ImageFont
    return ImageFont.truetype(str(FONT_DIR / ("georgiab.ttf" if bold else "georgia.ttf")), px)


def _fit(draw, text, font, width) -> str:
    """Text cut with an ellipsis to fit width; the font size never changes."""
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def render_png(report_title: str, table: Table, subtitle: Optional[str] = None) -> bytes:
    from PIL import Image, ImageDraw
    c = _tokens()
    img = Image.new("RGB", (W, H), c["color-bg-muted"])
    d = ImageDraw.Draw(img)
    title_f, brand_f = _font(TITLE_PX, True), _font(FOOT_PX, True)
    head_f, cell_f, cell_b, foot_f = _font(HEADING_PX, True), _font(CELL_PX), _font(CELL_PX, True), _font(FOOT_PX)

    # Header band: report title, the share's sentence under it when it fits on one line at
    # its size (never smaller, never cut), and the JustData by NCRC mark
    sub_f = _font(SUBTITLE_PX)
    subtitle = (subtitle or "").strip()
    if subtitle and d.textlength(subtitle, font=sub_f) > W - 2 * PAD:
        subtitle = ""
    band = BAND_SUBTITLE_H if subtitle else BAND_H
    d.rectangle([0, 0, W, band], fill=c["color-bg-dark"])
    d.rectangle([0, band, W, band + 6], fill=c["ncrc-cyan"])
    brand = "JustData by NCRC"
    brand_w = d.textlength(brand, font=brand_f)
    d.text((W - PAD - brand_w, 22), brand, font=brand_f, fill=c["color-fg-on-dark"])
    d.text((PAD, 50), _fit(d, report_title, title_f, W - 2 * PAD), font=title_f, fill=c["color-fg-on-dark"])
    if subtitle:
        d.text((PAD, 50 + TITLE_PX + 14), subtitle, font=sub_f, fill=c["color-fg-on-dark"])

    # Table heading
    y = band + 6 + 22
    d.text((PAD, y), _fit(d, table.heading, head_f, W - 2 * PAD), font=head_f, fill=c["color-fg"])
    y += HEADING_PX + 18

    # Columns: first column sized to its text within limits; numbers share the rest.
    inner = W - 2 * PAD
    # With few number columns the first column may take the room they do not need.
    first_max = max(FIRST_COL_MAX, inner - (len(table.columns) - 1) * 150)
    first_w = max(FIRST_COL_MIN, min(first_max, int(max(
        [d.textlength(str(r[0]), font=cell_b) for r in table.rows] + [d.textlength(table.columns[0], font=cell_b)]) + 24)))
    cols = list(range(1, len(table.columns)))
    step = max(table.group_size, 1)
    dropped = False
    while len(cols) > step and (inner - first_w) / len(cols) < MIN_NUM_COL:
        del cols[:step]                # the earliest column (or year group) goes first
        dropped = True
    num_w = (inner - first_w) / max(len(cols), 1)

    def draw_row(cells, top, font, fill=None, bold_first=False):
        if fill:
            d.rectangle([PAD, top, W - PAD, top + ROW_H], fill=fill)
        ty = top + (ROW_H - CELL_PX) // 2 - 2
        d.text((PAD + 10, ty), _fit(d, cells[0], cell_b if bold_first else font, first_w - 20),
               font=cell_b if bold_first else font, fill=c["color-fg"])
        for j, ci in enumerate(cols):
            text = _fit(d, cells[ci] if ci < len(cells) else "", font, num_w - 14)
            right = PAD + first_w + num_w * (j + 1) - 10
            d.text((right - d.textlength(text, font=font), ty), text, font=font, fill=c["color-fg"])

    # Column labels: one line, or two when a label is wider than its column (never smaller text).
    def lines(text, width):
        if d.textlength(text, font=cell_b) <= width:
            return [text]
        words, first = text.split(), ""
        for i, w in enumerate(words):
            trial = (first + " " + w).strip()
            if first and d.textlength(trial, font=cell_b) > width:
                return [first, _fit(d, " ".join(words[i:]), cell_b, width)]
            first = trial
        return [_fit(d, text, cell_b, width)]

    labels = [lines(table.columns[0], first_w - 20)] + [
        lines(table.columns[ci] if ci < len(table.columns) else "", num_w - 14) for ci in cols]
    grouped = bool(table.group_labels)
    if grouped:                        # the year over its columns, then the column names
        labels = [[""] + ls for ls in labels]
    two = grouped or any(len(ls) > 1 for ls in labels)
    head_h = HEAD_ROW_H + (CELL_PX + 4 if two else 0)
    footer_top = H - 52
    d.rectangle([PAD, y, W - PAD, y + head_h], fill=c["color-bg-brand-soft"])
    if grouped:
        for j in range(0, len(cols), step):
            g = (cols[j] - 1) // step
            text = table.group_labels[g] if g < len(table.group_labels) else ""
            left = PAD + first_w + num_w * j
            width = num_w * min(step, len(cols) - j)
            d.text((left + (width - d.textlength(text, font=cell_b)) / 2, y + 10), text, font=cell_b, fill=c["color-fg"])
            d.line([left + 8, y + 10 + CELL_PX + 4, left + width - 8, y + 10 + CELL_PX + 4], fill=c["color-divider"], width=1)
    for j, ls in enumerate(labels):
        for k, text in enumerate(ls):
            ty = y + 10 + k * (CELL_PX + 4)
            if j == 0:
                d.text((PAD + 10, ty), text, font=cell_b, fill=c["color-fg"])
            else:
                right = PAD + first_w + num_w * j - 10
                d.text((right - d.textlength(text, font=cell_b), ty), text, font=cell_b, fill=c["color-fg"])
    y += head_h
    # The source line, with the legend for any * or † drawn. When it does not fit beside
    # "See the full report", the legend takes its own line above the footer (one row fewer).
    room = W - 2 * PAD - 260
    legend_line = footer_top - (FOOT_PX + 10)
    fits = max(0, (footer_top - 10 - y) // ROW_H)
    shown = table.rows[:fits]
    legend = mark_legend(table, shown, cols)
    two_lines = bool(legend) and d.textlength(f"{table.source} {legend}", font=foot_f) > room
    if two_lines:
        fits = max(0, (legend_line - 10 - y) // ROW_H)
        shown = table.rows[:fits]
        legend = mark_legend(table, shown, cols)
        two_lines = bool(legend) and d.textlength(f"{table.source} {legend}", font=foot_f) > room
    for i, row in enumerate(shown):
        bold = i in table.total_rows
        draw_row(row, y, cell_b if bold else cell_f, fill="#FFFFFF" if i % 2 == 0 else None, bold_first=True)
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=c["color-divider"], width=1)
        y += ROW_H

    # Footer: source on the left; "See the full report" when rows or columns were left out
    if two_lines:
        d.text((PAD, legend_line + 14), _fit(d, legend, foot_f, W - 2 * PAD), font=foot_f, fill=c["color-fg-muted"])
        source = table.source
    else:
        source = f"{table.source} {legend}".strip()
    d.text((PAD, footer_top + 14), _fit(d, source, foot_f, room), font=foot_f, fill=c["color-fg-muted"])
    if len(shown) < len(table.rows) or dropped:
        more = "See the full report"
        d.text((W - PAD - d.textlength(more, font=cell_b), footer_top + 12), more, font=cell_b, fill=c["color-bg-dark"])

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def build_preview(app: str, payload: Dict, report_title: str, subtitle: Optional[str] = None) -> Optional[bytes]:
    """The PNG, or None (the share then uses the logo). Never raises."""
    try:
        table = first_table(app, payload or {})
        if not table or not table.rows:
            logger.warning("Share preview: no first table for %s; using the logo", app)
            return None
        return render_png(report_title, table, subtitle)
    except Exception as e:  # noqa: BLE001 - a preview never fails a share
        logger.warning("Share preview for %s could not be drawn (%s: %s); using the logo", app, type(e).__name__, e)
        return None
