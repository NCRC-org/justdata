"""How many reports a person has run, for a renewal request. One BigQuery count by address, with a time limit;
None means "could not be counted" and is shown to staff as Unknown."""
import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Optional

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 8
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="grant-usage")

QUERY = """
SELECT COUNT(DISTINCT job_id) AS n
FROM `{usage}`
WHERE LOWER(user_email) = LOWER(@email) AND error_message IS NULL AND job_id IS NOT NULL
"""


def _count(email: str) -> int:
    from google.cloud import bigquery
    from justdata.shared.utils import analysis_cache
    from justdata.shared.utils.bigquery_client import get_bigquery_client

    client = get_bigquery_client(analysis_cache.PROJECT_ID, app_name="cache")
    job = client.query(QUERY.format(usage=analysis_cache.USAGE_TABLE), job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("email", "STRING", email)]))
    return int(next(iter(job.result()))["n"])


def reports_run(email: str) -> Optional[int]:
    future = _pool.submit(_count, email)
    try:
        return future.result(timeout=TIMEOUT_SECONDS)
    except FutureTimeout:
        logger.warning("access grants: report count timed out")
    except Exception as e:   # noqa: BLE001
        logger.warning("access grants: report count failed (%s)", type(e).__name__)
    return None
