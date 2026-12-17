"""
Configuration for MergerMeter application.
"""

import os
import tempfile
from pathlib import Path

# Base directory for this application
BASE_DIR = Path(__file__).parent
# Base directory for justdata package (2 levels up from config.py: mergermeter -> apps -> root)
JUSTDATA_BASE = BASE_DIR.parent.parent

# Template and static directories
TEMPLATES_DIR = str(BASE_DIR / 'templates')
# Use shared static folder (same as BranchSight and LendSight)
STATIC_DIR = str(JUSTDATA_BASE / 'shared' / 'web' / 'static')

# Output directory - use temp directory for Cloud Run compatibility
# Cloud Run containers have read-only filesystems except for /tmp
OUTPUT_DIR = Path(tempfile.gettempdir()) / 'mergermeter_output'

# The workbook bucket (gs://justdata-mergermeter-output, set outside this repo)
# deletes objects 7 days after creation. A MergerMeter cache entry expires an
# hour before its workbook can go, so a hit never points at a deleted file
# (spec 05, 2026-10-22). tests/apps/test_mergermeter_cache.py checks the
# bucket's rule against this value when run with the network marker.
WORKBOOK_RETENTION_DAYS = 7

# Excel template file path (for matching original merger report format)
# Support multiple path options for flexibility across different environments
# 1. Check environment variable first (for CI/CD, Docker, etc.)
MERGER_REPORT_BASE_ENV = os.getenv('MERGER_REPORT_BASE')
if MERGER_REPORT_BASE_ENV:
    MERGER_REPORT_BASE = Path(MERGER_REPORT_BASE_ENV)
else:
    # 2. Try relative path from workspace root (for GitHub/main branch)
    # Look for 1_Merger_Report relative to the workspace root
    workspace_root = JUSTDATA_BASE.parent if JUSTDATA_BASE.name == '#JustData_Repo' else JUSTDATA_BASE.parent.parent
    relative_merger_path = workspace_root / '1_Merger_Report'
    
    # 3. Fallback to absolute path (for local development)
    absolute_merger_path = Path(r'C:\DREAM\1_Merger_Report')
    
    # Use whichever exists, preferring relative path
    if relative_merger_path.exists():
        MERGER_REPORT_BASE = relative_merger_path
    elif absolute_merger_path.exists():
        MERGER_REPORT_BASE = absolute_merger_path
    else:
        MERGER_REPORT_BASE = None

# Template files - NO LONGER USED (we use simplified format only)
# Kept for backwards compatibility but not used
TEMPLATE_FILE = None
CLEAN_TEMPLATE_FILE = None

# Create output directory if it doesn't exist
OUTPUT_DIR.mkdir(exist_ok=True)

# BigQuery Project ID - Use justdata-ncrc for MergerMeter since all tables are there
# Note: We use JUSTDATA_PROJECT_ID (not GCP_PROJECT_ID) because MergerMeter queries
# target justdata-ncrc tables and credentials need jobs.create permission on that project
PROJECT_ID = os.getenv('JUSTDATA_PROJECT_ID', 'justdata-ncrc')
# New optimized project with summary tables
SUMMARY_PROJECT_ID = os.getenv('JUSTDATA_PROJECT_ID', 'justdata-ncrc')
# Enable summary tables for default filters (hybrid routing)
USE_SUMMARY_TABLES = os.getenv('USE_SUMMARY_TABLES', 'false').lower() == 'true'

# Default CRA small business years: the latest two loaded (Jay, 2026-12-17). The page,
# the API-key endpoint and the fallbacks in a run all read this.
from justdata.apps.bizsight.config import BizSightConfig  # noqa: E402
SB_DEFAULT_YEARS = (BizSightConfig.SB_LATEST_YEAR - 1, BizSightConfig.SB_LATEST_YEAR)
