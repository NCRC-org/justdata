"""
Daily HubSpot → BigQuery sync for CRM cache (companies, contacts).

Read-only on the HubSpot side: it never creates or changes a HubSpot record. A step that added
JustData users to HubSpot was removed 2026-12-17 (Jay): a person is in HubSpot before they can
become a user, so it had nothing to do, and it would bypass staff review of access requests.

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
            self._truncate_and_insert(
                bq,
                f"{self.project_id}.hubspot.companies",
                company_rows,
                "companies",
            )
            self._companies_synced = len(company_rows)

            logger.info("Phase 1b: Pulling contacts from HubSpot...")
            contacts = self._fetch_all_contacts(client, headers)
            logger.info("  Fetched %s contacts from HubSpot", len(contacts))
            contact_rows = [self._contact_to_bq_row(c, synced) for c in contacts]
            self._truncate_and_insert(
                bq,
                f"{self.project_id}.hubspot.contacts",
                contact_rows,
                "contacts",
            )
            self._contacts_synced = len(contact_rows)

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

    def _truncate_and_insert(
        self,
        bq: Any,
        table_id: str,
        rows: List[Dict[str, Any]],
        label: str,
    ) -> None:
        logger.info("  Truncating %s...", table_id)
        bq.query(f"TRUNCATE TABLE `{table_id}`").result()
        if not rows:
            logger.info("  No rows to insert for %s", label)
            return
        batch_size = 5000
        for i in range(0, len(rows), batch_size):
            chunk = rows[i : i + batch_size]
            errors = bq.insert_rows_json(table_id, chunk)
            if errors:
                raise RuntimeError(f"BigQuery insert failed: {errors}")
            logger.info(
                "  Inserted %s batch %s (%s rows)",
                label,
                (i // batch_size) + 1,
                len(chunk),
            )
        logger.info("  Wrote %s %s to BigQuery", len(rows), label)
