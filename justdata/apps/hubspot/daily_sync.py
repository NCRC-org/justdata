"""
Daily HubSpot → BigQuery sync for CRM cache (companies, contacts).

Read-only on the HubSpot side: it never creates or changes a HubSpot record. A step that added
JustData users to HubSpot was removed 2026-12-17 (Jay): a person is in HubSpot before they can
become a user, so it had nothing to do, and it would bypass staff review of access requests.

Each table is replaced in one step (a single load job with WRITE_TRUNCATE), so readers
never see it empty or half filled. A copy with no rows, or under 80% of the rows now in
the table, is refused: the old table stays and the job exits with an error.

Cloud Run Job entrypoint: HubSpotDailySync().run()
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from justdata.shared.utils.bigquery_client import get_bigquery_client

from justdata.apps.hubspot.address_geocode import CompanyAddressGeocoder

logger = logging.getLogger(__name__)

HUBSPOT_API = "https://api.hubapi.com"

COMPANY_PROPERTIES = [
    "name",
    "domain",
    "membership_status",
    "current_membership_status",
    "address",
    "address2",
    "city",
    "state",
    "zip",
    "country",
    "industry",
    "phone",
]

CONTACT_PROPERTIES = [
    "email",
    "firstname",
    "lastname",
    "company",
    "membership_status",
    "jobtitle",
    "phone",
]

# A new copy smaller than this share of the current table is treated as a failed pull.
MIN_ROW_FRACTION = 0.8

# Explicit schemas, same names, types and modes as scripts/migration/28_create_hubspot_tables.sql
# and 29_hubspot_companies_address_geo.sql. Never autodetect: a load must not change them.
COMPANIES_SCHEMA = [
    # Column order is the live table's (migration 29 added the last five after the rest).
    ("hubspot_company_id", "STRING", "REQUIRED"),
    ("name", "STRING", "NULLABLE"),
    ("domain", "STRING", "NULLABLE"),
    ("membership_status", "STRING", "NULLABLE"),
    ("current_membership_status", "STRING", "NULLABLE"),
    ("city", "STRING", "NULLABLE"),
    ("state", "STRING", "NULLABLE"),
    ("country", "STRING", "NULLABLE"),
    ("industry", "STRING", "NULLABLE"),
    ("phone", "STRING", "NULLABLE"),
    ("synced_at", "TIMESTAMP", "REQUIRED"),
    ("street_address", "STRING", "NULLABLE"),
    ("street_address_2", "STRING", "NULLABLE"),
    ("postal_code", "STRING", "NULLABLE"),
    ("latitude", "FLOAT", "NULLABLE"),
    ("longitude", "FLOAT", "NULLABLE"),
]
CONTACTS_SCHEMA = [
    ("hubspot_contact_id", "STRING", "REQUIRED"),
    ("email", "STRING", "NULLABLE"),
    ("firstname", "STRING", "NULLABLE"),
    ("lastname", "STRING", "NULLABLE"),
    ("company_name", "STRING", "NULLABLE"),
    ("hubspot_company_id", "STRING", "NULLABLE"),
    ("membership_status", "STRING", "NULLABLE"),
    ("jobtitle", "STRING", "NULLABLE"),
    ("phone", "STRING", "NULLABLE"),
    ("synced_at", "TIMESTAMP", "REQUIRED"),
]


class SyncRefused(RuntimeError):
    """The new copy looks wrong, so the existing table was left untouched."""


def _configure_logging() -> None:
    if not logging.root.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(levelname)s - %(message)s",
        )
    logging.getLogger("httpx").setLevel(logging.INFO)


def _sync_ts() -> str:
    """UTC timestamp string for BigQuery TIMESTAMP JSON inserts."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _extract_company_id_from_contact(obj: Dict[str, Any]) -> Optional[str]:
    ass = obj.get("associations") or {}
    companies = ass.get("companies")
    if not companies:
        return None
    if isinstance(companies, dict):
        results = companies.get("results") or []
        if results and isinstance(results[0], dict):
            cid = results[0].get("id")
            return str(cid) if cid is not None else None
    return None


class HubSpotDailySync:
    def __init__(self) -> None:
        _configure_logging()
        self.token = (os.environ.get("HUBSPOT_ACCESS_TOKEN") or "").strip()
        self.project_id = os.environ.get("JUSTDATA_PROJECT_ID", "justdata-ncrc")
        self.errors: List[str] = []
        self._companies_synced = 0
        self._contacts_synced = 0

    def run(self) -> None:
        started = time.perf_counter()
        t0 = datetime.now(timezone.utc).isoformat()
        logger.info("=" * 60)
        logger.info("HubSpot Daily Sync - Starting")
        logger.info("Time: %s", t0)
        logger.info("=" * 60)

        if not self.token:
            raise RuntimeError("HUBSPOT_ACCESS_TOKEN is not set")

        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

        with httpx.Client(timeout=httpx.Timeout(120.0)) as client:
            logger.info("Phase 1a: Pulling companies from HubSpot...")
            companies = self._fetch_all_companies(client, headers)
            logger.info("  Fetched %s companies from HubSpot", len(companies))

            # Use Application Default Credentials (Cloud Run runtime SA: hubspot-sync@...).
            # Do not use app_name="hubspot" here — that would force HUBSPOT_CREDENTIALS_JSON.
            bq = get_bigquery_client(project_id=self.project_id)
            synced = _sync_ts()
            geo = CompanyAddressGeocoder(client)
            logger.info(
                "  Geocoding addresses (Census + Nominatim fallback; cached per run)..."
            )
            company_rows = []
            for i, c in enumerate(companies):
                company_rows.append(self._company_to_bq_row(c, synced, geo))
                if (i + 1) % 2000 == 0:
                    logger.info("  Geocoded %s / %s companies...", i + 1, len(companies))
            self._companies_synced = self._replace_table_guarded(
                bq, f"{self.project_id}.hubspot.companies", company_rows, "companies", COMPANIES_SCHEMA
            )

            logger.info("Phase 1b: Pulling contacts from HubSpot...")
            contacts = self._fetch_all_contacts(client, headers)
            logger.info("  Fetched %s contacts from HubSpot", len(contacts))
            contact_rows = [self._contact_to_bq_row(c, synced) for c in contacts]
            self._contacts_synced = self._replace_table_guarded(
                bq, f"{self.project_id}.hubspot.contacts", contact_rows, "contacts", CONTACTS_SCHEMA
            )

        elapsed = time.perf_counter() - started
        logger.info("=" * 60)
        logger.info("HubSpot Daily Sync - Complete")
        logger.info("Duration: %.1fs", elapsed)
        logger.info("Companies synced: %s", self._companies_synced)
        logger.info("Contacts synced: %s", self._contacts_synced)
        if self.errors:
            logger.warning("Errors: %s", len(self.errors))
            for e in self.errors:
                logger.warning("  - %s", e)
        else:
            logger.info("Errors: 0")
        logger.info("=" * 60)
        if self.errors:
            raise RuntimeError("HubSpot sync failed: " + "; ".join(self.errors))

    def _fetch_all_companies(
        self, client: httpx.Client, headers: Dict[str, str]
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        after: Optional[str] = None
        page = 0
        url = f"{HUBSPOT_API}/crm/v3/objects/companies"
        props = ",".join(COMPANY_PROPERTIES)
        while True:
            params: Dict[str, Any] = {
                "limit": 100,
                "properties": props,
            }
            if after:
                params["after"] = after
            data = self._hubspot_get(client, url, headers, params)
            batch = data.get("results") or []
            out.extend(batch)
            page += 1
            if page % 20 == 0:
                logger.info(
                    "  Companies: fetched %s so far (page %s)...", len(out), page
                )
            paging = data.get("paging") or {}
            next_page = paging.get("next") or {}
            after = next_page.get("after")
            if not after:
                break
        return out

    def _fetch_all_contacts(
        self, client: httpx.Client, headers: Dict[str, str]
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        after: Optional[str] = None
        page = 0
        url = f"{HUBSPOT_API}/crm/v3/objects/contacts"
        props = ",".join(CONTACT_PROPERTIES)
        while True:
            params: Dict[str, Any] = {
                "limit": 100,
                "properties": props,
                "associations": "companies",
            }
            if after:
                params["after"] = after
            data = self._hubspot_get(client, url, headers, params)
            batch = data.get("results") or []
            out.extend(batch)
            page += 1
            if page % 50 == 0:
                logger.info(
                    "  Contacts: fetched %s so far (page %s)...", len(out), page
                )
            paging = data.get("paging") or {}
            next_page = paging.get("next") or {}
            after = next_page.get("after")
            if not after:
                break
        return out

    def _hubspot_get(
        self,
        client: httpx.Client,
        url: str,
        headers: Dict[str, str],
        params: Dict[str, Any],
    ) -> Dict[str, Any]:
        last: Optional[httpx.Response] = None
        for attempt in range(3):
            r = client.get(url, headers=headers, params=params)
            last = r
            if r.status_code == 429:
                wait = 2**attempt
                logger.warning("HubSpot rate limit (429), retrying in %ss...", wait)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()
        if last is not None:
            last.raise_for_status()
        raise RuntimeError("HubSpot GET failed after retries")

    def _company_to_bq_row(
        self,
        obj: Dict[str, Any],
        synced: str,
        geocoder: CompanyAddressGeocoder,
    ) -> Dict[str, Any]:
        props = obj.get("properties") or {}
        lat, lng = geocoder.geocode(props)
        return {
            "hubspot_company_id": str(obj.get("id", "")),
            "name": props.get("name"),
            "domain": props.get("domain"),
            "membership_status": props.get("membership_status"),
            "current_membership_status": props.get("current_membership_status"),
            "street_address": props.get("address"),
            "street_address_2": props.get("address2"),
            "city": props.get("city"),
            "state": props.get("state"),
            "postal_code": props.get("zip"),
            "country": props.get("country"),
            "industry": props.get("industry"),
            "phone": props.get("phone"),
            "latitude": lat,
            "longitude": lng,
            "synced_at": synced,
        }

    def _contact_to_bq_row(
        self, obj: Dict[str, Any], synced: str
    ) -> Dict[str, Any]:
        props = obj.get("properties") or {}
        company_id = _extract_company_id_from_contact(obj)
        return {
            "hubspot_contact_id": str(obj.get("id", "")),
            "email": props.get("email"),
            "firstname": props.get("firstname"),
            "lastname": props.get("lastname"),
            "company_name": props.get("company"),
            "hubspot_company_id": company_id,
            "membership_status": props.get("membership_status"),
            "jobtitle": props.get("jobtitle"),
            "phone": props.get("phone"),
            "synced_at": synced,
        }

    def _replace_table_guarded(
        self, bq: Any, table_id: str, rows: List[Dict[str, Any]], label: str, schema: list
    ) -> int:
        """Replace one table. On refusal or failure keep the old table, record the error, return 0."""
        try:
            self._replace_table(bq, table_id, rows, label, schema)
            return len(rows)
        except Exception as exc:
            kind = "refused" if isinstance(exc, SyncRefused) else "failed"
            logger.error("  %s replace %s, old table kept: %s", label, kind, exc)
            self.errors.append(f"{label} {kind}: {exc}")
            return 0

    def _replace_table(
        self,
        bq: Any,
        table_id: str,
        rows: List[Dict[str, Any]],
        label: str,
        schema: list,
    ) -> None:
        """Swap in the new rows with one load job (WRITE_TRUNCATE): all or nothing."""
        from google.cloud import bigquery

        new_count = len(rows)
        if new_count == 0:
            raise SyncRefused(f"new {label} copy has 0 rows")
        current = list(bq.query(f"SELECT COUNT(*) AS n FROM `{table_id}`").result())
        current_count = int(current[0]["n"]) if current else 0
        if current_count and new_count < MIN_ROW_FRACTION * current_count:
            raise SyncRefused(
                f"new {label} copy has {new_count} rows, under {int(MIN_ROW_FRACTION * 100)}% of the {current_count} now in the table"
            )
        job_config = bigquery.LoadJobConfig(
            schema=[bigquery.SchemaField(n, t, mode=m) for n, t, m in schema],
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            create_disposition=bigquery.CreateDisposition.CREATE_NEVER,
            autodetect=False,
        )
        bq.load_table_from_json(rows, table_id, job_config=job_config).result()
        logger.info("  Replaced %s with %s rows (was %s)", table_id, new_count, current_count)
