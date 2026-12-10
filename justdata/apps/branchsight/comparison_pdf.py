# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""BranchSight PDF, Section 2: County, Metro, State and National Comparison
(Jay, 2026-12-10). The title, code's lead-in, the table the three Sight apps
share (shared/pdf/area_comparison_table.py), the caption with the metro note
and the narrative, on the portrait page. Nothing is shrunk to fit.
"""

from typing import Any, Callable, Dict, List
from xml.sax.saxutils import escape

from reportlab.platypus import Paragraph, Spacer

from justdata.apps.branchsight.comparison import wording
from justdata.shared.pdf.area_comparison_table import build_area_comparison_table
from justdata.shared.utils.no_data import NO_DATA


def comparison_cell(metric: str, col: str, val) -> str:
    """An area cell: branch counts as whole numbers, shares as percents."""
    try:
        v = float(val)
    except (TypeError, ValueError):
        return NO_DATA
    return f'{v:.1f}%' if '%' in metric else f'{int(round(v)):,}'


def comparison_story(comp: Dict[str, Any], h1: Callable, intro_style, caption: Callable,
                     narrative: List, on_one_page: Callable, h2: Callable = None) -> List:
    """Section 2's flowables, or the narrative alone when there is no table."""
    rows = (comp or {}).get('rows') or []
    metro = comp.get('metro') if rows and any(str(k).startswith('Metro (') for k in rows[0]) else None
    words = wording(bool((comp or {}).get('dc')), metro)
    table, has = build_area_comparison_table(rows, comparison_cell, words['metro_label'],
                                             trend=(comp or {}).get('trend'))
    if not has:
        return list(narrative)
    return [Spacer(1, 24)] + on_one_page([
        h1(words['title']),
        h2(f"Table 1: Geographic Comparison - Branches ({comp.get('year')})") if h2 else Spacer(1, 0),
        Paragraph(escape(comp.get('intro') or ''), intro_style),
        table, caption(escape(comp.get('caption') or '')),
    ] + list(narrative), table)
