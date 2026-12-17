#!/usr/bin/env python3
"""
HUD Low-Mod Summary Data processor for LendSight.
Processes HUD Excel files and provides county-level income distributions.
"""

import pandas as pd
from pathlib import Path
from typing import Dict, List, Optional, Any
import logging

logger = logging.getLogger(__name__)

# Data directory for HUD files
HUD_DATA_DIR = Path(__file__).parent.parent.parent / 'data' / 'hud'
HUD_DATA_DIR.mkdir(parents=True, exist_ok=True)

# HUD file path
HUD_FILE = HUD_DATA_DIR / 'ACS-2020-Low-Mod-Local-Gov-All.xlsx'

# Log file status at import time for debugging
if HUD_FILE.exists():
    logger.info(f"[HUD] HUD file found at startup: {HUD_FILE}")
else:
    logger.warning(f"[HUD WARNING] HUD file NOT found at startup: {HUD_FILE}")
    logger.warning(f"[HUD WARNING] Population Share columns will be missing in income tables")

# Cache for processed data
_hud_cache: Optional[Dict[str, Dict[str, float]]] = None


def _ct_region_totals(df: pd.DataFrame, cols: List[str]) -> pd.DataFrame:
    """HUD low-mod totals for Connecticut planning regions, from town rows."""
    from justdata.shared.utils.ct_geography import town_region
    ct = df[df['geoid5'].str.startswith('09')].copy()
    if ct.empty:
        return pd.DataFrame(columns=['geoid5'] + cols)
    ct['geoid5'] = ct['Geoname'].astype(str).str.split(',').str[0].map(town_region)
    return ct.dropna(subset=['geoid5']).groupby('geoid5')[cols].sum().reset_index()


def load_hud_data() -> Dict[str, Dict[str, float]]:
    """
    Load and process HUD Low-Mod Excel file.

    Returns:
        Dictionary mapping GEOID5 to income distribution percentages:
        {
            'geoid5': {
                'low_income_pct': float,
                'moderate_income_pct': float,
                'middle_income_pct': float,
                'upper_income_pct': float,
                'low_mod_income_pct': float,  # Low + Moderate combined
                'total_persons': int
            }
        }
    """
    global _hud_cache

    if _hud_cache is not None:
        logger.info(f"[HUD] Returning cached data ({len(_hud_cache)} counties)")
        return _hud_cache

    logger.info(f"[HUD] Looking for HUD file at: {HUD_FILE}")
    logger.info(f"[HUD] HUD_DATA_DIR: {HUD_DATA_DIR}")
    logger.info(f"[HUD] HUD_DATA_DIR exists: {HUD_DATA_DIR.exists()}")

    if not HUD_FILE.exists():
        logger.error(f"[HUD CRITICAL] HUD file not found at {HUD_FILE}")
        logger.error(f"[HUD CRITICAL] This will cause Population Share columns to be missing in income tables")
        # List contents of parent directory to help debug
        if HUD_DATA_DIR.exists():
            try:
                contents = list(HUD_DATA_DIR.iterdir())
                logger.error(f"[HUD CRITICAL] Contents of {HUD_DATA_DIR}: {contents}")
            except Exception as e:
                logger.error(f"[HUD CRITICAL] Could not list directory contents: {e}")
        return {}

    print(f"[INFO] Loading HUD file: {HUD_FILE}")
    logger.info(f"Loading HUD file: {HUD_FILE}")
    df = pd.read_excel(HUD_FILE)
    print(f"[INFO] HUD file loaded, {len(df)} rows")
    
    # Create GEOID5 from STATE and COUNTY FIPS codes
    df['geoid5'] = df['STATE'].astype(str).str.zfill(2) + df['COUNTY'].astype(str).str.zfill(3)
    
    # Aggregate by county (sum sub-county areas)
    county_cols = ['Total Persons', 'Low Income', 'Moderate Income', 'Middle Income', 'Upper Income']
    county_totals = df.groupby('geoid5')[county_cols].sum().reset_index()
    # The file is by Connecticut old county; its rows are towns, and every town
    # lies in one planning region, so the regions are sums of their towns.
    county_totals = pd.concat([county_totals, _ct_region_totals(df, county_cols)], ignore_index=True)
    
    # Calculate percentages for each county
    _hud_cache = {}
    for _, row in county_totals.iterrows():
        geoid5 = str(row['geoid5']).zfill(5)
        total_persons = row['Total Persons']
        
        if total_persons > 0:
            _hud_cache[geoid5] = {
                'low_income_pct': (row['Low Income'] / total_persons) * 100,
                'moderate_income_pct': (row['Moderate Income'] / total_persons) * 100,
                # The file's "Middle Income" column is persons from 50% to 120% of AMFI,
                # so it already contains the moderate band: in every row, Low + Middle +
                # Upper equals Total Persons. Middle income (80% to 120%) is Middle minus
                # Moderate. Before this fix the four shares added to about 117% (Atlanta
                # metro, 2026-12-03).
                'middle_income_pct': (max(row['Middle Income'] - row['Moderate Income'], 0) / total_persons) * 100,
                'upper_income_pct': (row['Upper Income'] / total_persons) * 100,
                'low_mod_income_pct': ((row['Low Income'] + row['Moderate Income']) / total_persons) * 100,
                'total_persons': int(total_persons)
            }
        else:
            _hud_cache[geoid5] = {
                'low_income_pct': 0.0,
                'moderate_income_pct': 0.0,
                'middle_income_pct': 0.0,
                'upper_income_pct': 0.0,
                'low_mod_income_pct': 0.0,
                'total_persons': 0
            }
    
    print(f"[INFO] Loaded HUD data for {len(_hud_cache)} counties")
    print(f"[DEBUG] Sample HUD geoids: {list(_hud_cache.keys())[:10]}")
    logger.info(f"Loaded HUD data for {len(_hud_cache)} counties")
    return _hud_cache


def get_hud_data_for_counties(geoids: List[str]) -> Dict[str, Dict[str, float]]:
    """
    Get HUD income distribution data for a list of counties.

    Args:
        geoids: List of 5-digit GEOID5 codes

    Returns:
        Dictionary mapping GEOID5 to income distribution data
    """
    print(f"[DEBUG] get_hud_data_for_counties called with {len(geoids)} geoids: {geoids}")
    hud_data = load_hud_data()
    result = {}
    found_count = 0
    not_found_count = 0

    for geoid in geoids:
        geoid5 = str(geoid).zfill(5)
        if geoid5 in hud_data:
            result[geoid5] = hud_data[geoid5]
            found_count += 1
            print(f"  [OK] Found HUD data for {geoid5}: total_persons={hud_data[geoid5].get('total_persons', 0):,}")
        else:
            # Return zeros if county not found
            result[geoid5] = {
                'low_income_pct': 0.0,
                'moderate_income_pct': 0.0,
                'middle_income_pct': 0.0,
                'upper_income_pct': 0.0,
                'low_mod_income_pct': 0.0,
                'total_persons': 0
            }
            not_found_count += 1
            print(f"  [WARNING] No HUD data for {geoid5}, using zeros")

    print(f"[DEBUG] HUD lookup complete: {found_count} found, {not_found_count} not found")
    return result


def load_hud_tract_data() -> pd.DataFrame:
    """
    Load HUD Low-Mod Excel file at tract level (not aggregated).
    
    Returns:
        DataFrame with tract-level data including:
        - geoid5: County GEOID5 code
        - tract_code: Census tract code (if available)
        - Total Persons: Population in tract
        - Low Income: Population in low income category
        - Moderate Income: Population in moderate income category
        - Middle Income: Population in middle income category
        - Upper Income: Population in upper income category
    """
    if not HUD_FILE.exists():
        logger.warning(f"HUD file not found at {HUD_FILE}")
        return pd.DataFrame()
    
    logger.info(f"Loading HUD tract-level data from: {HUD_FILE}")
    df = pd.read_excel(HUD_FILE)
    
    # Create GEOID5 from STATE and COUNTY FIPS codes
    df['geoid5'] = df['STATE'].astype(str).str.zfill(2) + df['COUNTY'].astype(str).str.zfill(3)
    
    return df


