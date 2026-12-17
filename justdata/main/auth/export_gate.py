"""Which report downloads a role may take (FEATURE_PERMISSIONS in auth).

One check for the three Sight apps' /download routes, so a format the role's
`export_formats` doesn't list is refused on the server, not only hidden on
the page. Before this, BranchSight checked app access alone and served CSV
and JSON to any role that could open it, testers included.

A ZIP bundles the Excel workbook and the PDF, so it needs both.
"""
from typing import Optional

# Request spellings -> the names export_formats uses.
_ALIASES = {'xlsx': 'excel', 'pptx': 'powerpoint'}
_BUNDLES = {'zip': ('excel', 'pdf')}
# Every format any role lists. Anything else is not an export at all, and the
# route answers it with its own "invalid format" 400.
KNOWN_FORMATS = {'excel', 'pdf', 'powerpoint', 'csv', 'json'}

NOT_ALLOWED = 'Export functionality is not available for your account type.'


def formats_needed(format_type: str) -> tuple:
    """The export_formats entries a requested download needs."""
    fmt = (format_type or '').strip().lower()
    fmt = _ALIASES.get(fmt, fmt)
    return _BUNDLES.get(fmt, (fmt,))


def export_refusal(permissions: dict, format_type: str) -> Optional[str]:
    """None if the role may take this download, else the message for a 403."""
    if not permissions.get('can_export', False):
        return NOT_ALLOWED
    allowed = permissions.get('export_formats', [])
    needed = formats_needed(format_type)
    if not set(needed) <= KNOWN_FORMATS or all(f in allowed for f in needed):
        return None
    return f'Export format "{format_type}" is not available for your account type.'
