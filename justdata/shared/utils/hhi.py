"""HHI concentration bands, in one place.

The published Methods: below 1,500 is low, 1,500 to 2,500 inclusive is moderate,
above 2,500 is high. Classify on the unrounded index and round only for display.
"""
from typing import Optional

HHI_MODERATE_FLOOR = 1500
HHI_HIGH_ABOVE = 2500

LOW_LABEL = 'Low concentration (competitive market)'
SOURCE_SENTENCE = 'These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.'
MODERATE_LABEL = 'Moderate concentration'
HIGH_LABEL = 'High concentration'


def hhi_level(value) -> Optional[str]:
    """'low', 'moderate' or 'high' for an HHI (0 to 10,000), or None if there is no value."""
    if value is None:
        return None
    v = float(value)
    if v != v:
        return None
    if v < HHI_MODERATE_FLOOR:
        return 'low'
    if v <= HHI_HIGH_ABOVE:
        return 'moderate'
    return 'high'


def hhi_concentration_label(value) -> Optional[str]:
    """The label the reports and Excel files show for an HHI value."""
    level = hhi_level(value)
    return {'low': LOW_LABEL, 'moderate': MODERATE_LABEL, 'high': HIGH_LABEL}.get(level)
