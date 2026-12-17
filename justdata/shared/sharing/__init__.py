"""Admin share links: a public, read-only copy of one finished report.

store.py    Firestore records (report_shares_<env>) and the stored snapshot chunks.
sources.py  Per-app reading of the finished report (DataExplorer job store, Sight snapshots).
service.py  Create, reuse, revoke and resolve shares; share URLs; usage events.
blueprint.py  /api/share/* (admin only) and the public /s/<token> routes.
"""
