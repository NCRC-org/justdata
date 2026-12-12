"""How JustData shows "no data" (Jad, 2026-11-17).

- No data, or a share whose denominator is zero, is None in the data and an
  em dash on screen, in the PDF and in Excel.
- A missing year is a gap: None in tables, never 0, and a gap in charts.
- No percent change when the base is zero or missing.

L5: Decisions/JustData no-data display and export time zone -- 2026-11-17.
"""

import re
from typing import Optional

NO_DATA = '—'


def is_missing(value) -> bool:
    """True for None and NaN (pandas stores a None share as NaN)."""
    if value is None:
        return True
    try:
        return value != value   # NaN is the only value not equal to itself
    except Exception:
        return False


def share(part, total) -> Optional[float]:
    """part / total * 100, or None when the total is zero or missing."""
    try:
        total = float(total)
        part = float(part)
    except (TypeError, ValueError):
        return None
    if total == 0:
        return None
    return part / total * 100


def pct_change(current, base) -> Optional[float]:
    """Percent change from base to current, or None when either is missing or
    the base is zero."""
    try:
        base = float(base)
        current = float(current)
    except (TypeError, ValueError):
        return None
    if base == 0:
        return None
    return (current - base) / base * 100


def dash_missing(df):
    """A copy of a DataFrame with every missing cell shown as the em dash, for
    report sheets in Excel (not raw data sheets)."""
    return df.astype(object).where(df.notna(), NO_DATA)


# ---- Text cells, for tables built as preformatted strings (LendSight) -------

def fmt_share(value, digits: int = 1) -> str:
    """"12.3%", or the em dash for no data."""
    return NO_DATA if is_missing(value) else f"{value:.{digits}f}%"


def fmt_pp_change(first, last, digits: int = 1) -> str:
    """Change in a share, in percentage points: "+1.2pp", "-1.2pp", "0.0pp",
    or the em dash when either end has no data."""
    if is_missing(first) or is_missing(last):
        return NO_DATA
    change = last - first
    zero = f"{0:.{digits}f}"
    text = f"{change:.{digits}f}"
    if text in (zero, f"-{zero}"):
        return f"{zero}pp"
    return f"+{text}pp" if change > 0 else f"{text}pp"


def fmt_pct_change(first, last, digits: int = 1) -> str:
    """Percent change in a count: "+12.3%", or the em dash when either end is
    missing or the base is zero."""
    change = pct_change(last, first)
    if change is None:
        return NO_DATA
    text = f"{change:.{digits}f}"
    zero = f"{0:.{digits}f}"
    if text in (zero, f"-{zero}"):
        return f"{zero}%"
    return f"+{text}%" if change > 0 else f"{text}%"


# ---- Excel: preformatted text back to numbers ---------------------------------

_PLAIN_NUMBER = re.compile(r'^-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$')
# A share or change as shown on the page: "47.3%", "+1.2%", "-0.4pp".
_SUFFIXED_NUMBER = re.compile(r'^([+-]?)((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?)(%|pp)$')


def _suffix_format(sign: str, decimals: int, suffix: str) -> str:
    """The Excel number format that shows a number the way the page showed the
    text: "0.0\"%\"" for 47.3, "+0.0\"pp\";-0.0\"pp\";0.0\"pp\"" for +1.2pp."""
    base = '0' + ('.' + '0' * decimals if decimals else '')
    unit = '"%s"' % suffix
    if sign == '+':
        return f'+{base}{unit};-{base}{unit};{base}{unit}'
    return f'{base}{unit}'


def text_numbers_to_numbers(df):
    """A copy of a table of preformatted text cells ("1,234", "12.3", "47.3%",
    "+1.2pp") with each number turned into a real number for Excel: a whole
    number becomes an int, a decimal or a percent a float ("47.3%" is 47.3).
    The em dash, N/A and any other text stay as they are.

    The percent sign and the "+" or "pp" are not lost: the number formats that
    give the same look are returned in out.attrs['number_formats'] as
    {(row position, column name): format}, for apply_text_number_formats() to
    write after the sheet's own formatting. Cells with a comma ("14,754") get
    "#,##0". Plain numbers get no special format."""
    out = df.astype(object).copy()
    formats = {}
    for col in out.columns:
        values = []
        for i, v in enumerate(out[col]):
            if isinstance(v, str):
                s = v.strip()
                m = _SUFFIXED_NUMBER.match(s)
                if m:
                    sign, number, decimals, suffix = m.groups()
                    n = float(number.replace(',', ''))
                    v = -n if sign == '-' else n
                    formats[(i, col)] = _suffix_format('+' if sign == '+' else '', len(decimals or ''), suffix)
                elif _PLAIN_NUMBER.match(s):
                    plain = s.replace(',', '')
                    v = float(plain) if '.' in plain else int(plain)
                    if ',' in s:
                        formats[(i, col)] = '#,##0' if '.' not in plain else '#,##0.' + '0' * len(plain.split('.')[1])
            values.append(v)
        out[col] = values
    out.attrs['number_formats'] = formats
    return out


def apply_text_number_formats(worksheet, df) -> None:
    """Write the number formats text_numbers_to_numbers() returned onto a sheet
    written from that table with index=False (the header is row 1)."""
    positions = {c: j for j, c in enumerate(df.columns, start=1)}
    for (i, col), fmt in (df.attrs.get('number_formats') or {}).items():
        worksheet.cell(row=i + 2, column=positions[col]).number_format = fmt
