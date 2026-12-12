"""Audit a worksheet for column layout problems (copied from the Codex test deck audit script
excel_layout_audit.py so a regression fails a test).

Flags per sheet:
- ALPHA: the header row is in alphabetical order (digits first), which is how a stored report
  loses its column order. Table sheets should have the label column first.
- LABEL_RIGHT: a row has a number to the left of its first text cell (metric or lender name sits
  to the right of the data).
- YEAR_FORMAT: a column named Year (or four-digit year cells) has a number format that shows
  thousands separators or decimals (2,021.00).
- LEAD_BLANK: empty columns before the first used column.
"""
from openpyxl.utils import get_column_letter


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def audit_sheet(ws):
    out = []
    rows = list(ws.iter_rows(values_only=False))
    if not rows:
        return out
    vals = [[c.value for c in r] for r in rows]
    used = [i for r in vals for i, v in enumerate(r, 1) if v not in (None, "")]
    if not used:
        return out
    if min(used) > 1:
        out.append(f"LEAD_BLANK: {min(used) - 1} empty leading column(s)")
    # first row that looks like a header: at least 3 non-empty text cells
    for ri, r in enumerate(vals[:12], 1):
        cells = [v for v in r if v not in (None, "")]
        if len(cells) >= 3 and all(isinstance(v, (str, int)) for v in cells) and sum(isinstance(v, str) for v in cells) >= 2:
            names = [str(v) for v in cells]
            key = [n.lower() for n in names]
            if key == sorted(key) and len(set(key)) == len(key) and len(names) >= 4:
                out.append(f"ALPHA: header row {ri} is alphabetical: {names[:10]}")
            break
    # A sheet keyed by Year (HHI by Year) starts with a number on purpose.
    year_key = str(vals[0][0]).strip().lower() == 'year' if vals and vals[0] and vals[0][0] is not None else False
    label_right = 0
    example = None
    for ri, r in enumerate(vals, 1):
        cells = [(i, v) for i, v in enumerate(r, 1) if v not in (None, "")]
        if len(cells) < 3:
            continue
        ft = next((i for i, v in cells if isinstance(v, str)), None)
        fn = next((i for i, v in cells if _is_num(v)), None)
        if ft and fn and fn < ft and ri > 1 and not year_key:
            label_right += 1
            example = example or (ri, [(get_column_letter(i), str(v)[:14]) for i, v in cells][:6])
    if label_right >= 2:
        out.append(f"LABEL_RIGHT: {label_right} rows have a number left of the label, e.g. row {example[0]} {example[1]}")
    # year formatting
    hdr = vals[0] if vals else []
    for ci, h in enumerate(hdr, 1):
        if isinstance(h, str) and h.strip().lower() == "year":
            fmts = {ws.cell(row=ri, column=ci).number_format for ri in range(2, min(ws.max_row, 12) + 1)
                    if _is_num(ws.cell(row=ri, column=ci).value)}
            bad = [f for f in fmts if f not in ("General", "0")]
            if bad:
                out.append(f"YEAR_FORMAT: column {get_column_letter(ci)} year cells use {bad}")
    return out
