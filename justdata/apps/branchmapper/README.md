# BranchMapper

Interactive map of bank branch networks with census-tract overlays and
multi-sheet Excel export. Lets staff draw polygons or pick counties/MSAs
and inspect FDIC SOD data overlaid on demographic geography.

## Blueprint

- URL prefix: `/branchmapper`
- File: `blueprint.py` (`branchmapper_bp`)
- Routes cover the map page, county/state lookup APIs, and bounds-based
  branch queries.

## Data sources

- FDIC Summary of Deposits: BigQuery `justdata-ncrc.branchsight.sod` (latest
  year) and `branchsight.sod_legacy` (earlier years), same dataset as
  BranchSight. The year shown comes from `justdata/shared/core/sod_years.py`
  (`SOD_LATEST_YEAR`).
- FDIC BankFind history (`https://api.fdic.gov/banks/history`) for the Recent
  Changes mode. The FDIC updates it weekly. `/api/oscr-status` returns when the
  FDIC last refreshed it and the newest processed change (cached one hour);
  the sidebar Data Sources box shows both dates.
- Census tract overlays: ACS 5-year estimates for 2018 to 2022 (median family
  income `B19113`, non-Hispanic White population `B03002`) from the Census API,
  with TIGERweb boundaries, baked into a Mapbox tileset
  (`jedlebi.census-tracts`, ~60k features) by
  `scripts/generate_census_tileset.py`. The ACS year is set in
  `census_tract_utils.py` and the tileset script, and `ACS_PERIOD` in
  `pdf_methods.py`. Change all three together.
- Mapbox for the base map and location search.
- Reuses `justdata.apps.branchsight.data_utils.expand_state_to_counties`.

## Reports

No web report. The export is a bundle with a multi-sheet `.xlsx` (Notes, Bank
Branches, Changes) generated client-side via SheetJS, respecting the drawn
polygon filter, plus a methods PDF from `/export/methods-pdf`
(`pdf_methods.py`). Keep the methods PDF text in step with the sidebar Data
Sources box.

## Known limitations

- Recent Changes date filter: the range filters on the FDIC processed date
  (`PROCDATE`), while popups and the export show the effective date
  (`EFFDATE`). The two can be weeks apart. "Since Last SOD" starts on June 30
  and can include changes that took effect earlier and are already in the SOD
  data. Switching to the effective date was considered on 2026-12-02 and
  deferred because it has its own problems. Left as is and documented in the
  methods PDF.
- The income overlay compares each tract with the state median family income,
  not the FFIEC area median used for CRA designations. A tract can be shaded
  differently from its CRA classification.
- Branch marker LMI and minority flags (`br_lmi`, `br_minority`) are columns in
  the SOD table. How they are computed upstream is not documented in this repo.

## Templates

`templates/`:
- `branch_mapper_template.html` (main page)
- `partials/` — `_branchmapper_head.html`, `_branchmapper_scripts.html`,
  `_branchmapper_scripts_footer.html`, `_filters.html`, `_map_container.html`

## Notes

- Census tract utilities in `census_tract_utils.py`.
- FDIC OSCR event parsing in `data_utils.parse_fdic_events`.
- `pdf_methods.py` builds the methods PDF included in the export bundle.
