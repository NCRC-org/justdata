"""Download file names, one pattern for every Sight app and format (Jay,
2026-12-10): {App}_{Place}_{download stamp}.{ext}, for example
BranchSight_Montgomery_County_MD_20261210_094640_ET.pdf.

- App: BizSight, BranchSight, LendSight, capitalized the same everywhere.
- Place: the county as people read it, state abbreviated, words joined with
  underscores ("Montgomery_County_MD"); DC is "Washington_DC". Accents and
  punctuation are dropped from file names only ("Dona_Ana_County_NM").
- Several counties: "3_Counties_MD" (or "3_Counties" across states).
- The download time in ET, labeled (report_time.download_stamp); the report's
  own run time is inside the file.
"""

import re
import unicodedata
from typing import Iterable, Optional, Union

from justdata.shared.utils.geo_data import place_with_state_abbr
from justdata.shared.utils.report_time import download_stamp

APPS = {'bizsight': 'BizSight', 'branchsight': 'BranchSight', 'lendsight': 'LendSight'}


def _ascii_words(text: str) -> str:
    plain = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode('ascii')
    words = re.findall(r'[A-Za-z0-9]+', plain.replace("'", ''))
    return '_'.join(words)


def place_slug(places: Union[str, Iterable[str], None]) -> str:
    """The place part of a file name."""
    if isinstance(places, str):
        places = [places]
    places = [p for p in (places or []) if p]
    if not places:
        return 'Report'
    labels = [place_with_state_abbr(p) for p in places]
    if len(labels) == 1:
        return _ascii_words(labels[0]) or 'Report'
    states = {lab.rpartition(',')[2].strip() for lab in labels if ',' in lab}
    tail = f'_{_ascii_words(states.pop())}' if len(states) == 1 else ''
    return f'{len(labels)}_Counties{tail}'


def export_filename(app: str, places: Union[str, Iterable[str], None], ext: str,
                    stamp: Optional[str] = None) -> str:
    """The download name for one of an app's files."""
    name = APPS.get(str(app).lower(), str(app))
    return f'{name}_{place_slug(places)}_{stamp or download_stamp()}.{ext.lstrip(".")}'
