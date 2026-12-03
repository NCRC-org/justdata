"""The one place that says which ACS 5-year release JustData uses.

ACS5_LATEST_YEAR is the end year of the latest ACS 5-year estimates the Census
API serves: 2024 means the 2020 to 2024 estimates, released 2026-01-29. The
2021 to 2025 estimates are planned for December 2026; once the Census Bureau
publishes them, change this to 2025.

Every census helper reads this instead of hard-coding a year. Before 2026-12-03
the apps used three different releases (2018 to 2022, 2019 to 2023 and 2020 to
2024) depending on which file did the fetching.
"""

ACS5_LATEST_YEAR = 2024


def acs5_attempt_years(fallbacks: int = 1):
    """Years to try in order: the latest release, then earlier ones if the API
    does not answer for it (for example right after a new release goes live)."""
    return [ACS5_LATEST_YEAR - i for i in range(fallbacks + 1)]


def acs5_period_label(end_year: int = ACS5_LATEST_YEAR) -> str:
    """'2020 to 2024' for end_year 2024."""
    return f"{end_year - 4} to {end_year}"
