"""Court-sync constants (plan section 14): prices, frequency tiers, limits.

Constants only. Rates that an operator tunes live on Settings (ecourts_rate_per_*,
ecourts_plan); everything here changes with a release, not an env var.
"""

FAILURES_BEFORE_NOT_VERIFIED = 3
STALE_DAYS = {"daily": 3, "weekly": 14}  # last good check older than this -> stale (weekly: at the default cadence)
DEFAULT_CHECK_EVERY_DAYS = 7  # how often a case with nothing coming up is checked (an admin can change it)
DEFAULT_DAILY_WINDOW_DAYS = 7  # a hearing or order deadline this close puts a case on the daily check


def stale_days(check_every_days: int) -> dict[str, int]:
    """A case is stale after two missed checks, never sooner than the built-in numbers."""
    return {"daily": STALE_DAYS["daily"], "weekly": max(STALE_DAYS["weekly"], 2 * check_every_days)}
FINAL_CHECK_DAYS = (7, 30)  # one last look this many days after a case closes
REFRESH_WAIT_MINUTES = 30  # how long a requested refresh may stay pending
DISCOVERY_LOOKBACK_DAYS = 30  # the daily run only; a person's search has no date floor
DISCOVERY_PAGE_SIZE = 200  # the vendor's maximum
DISCOVERY_PAGE_SAFETY = 500  # pages per name; only a runaway loop reaches it
PAGES_PER_NAME_GUESS = 2  # for the cost estimate shown before a search
DEFAULT_THRESHOLDS = {"auto_min": 0.85, "review_min": 0.50}
REFRESH_NOW_PER_HOUR = 5  # "Refresh now" presses per case per hour
BULK_MAX = 50  # CNRs per bulk refresh
TICK_BUDGET_SECONDS = 600

# order = the order PDF + text call (vendor list price 1.75 base; PAYG x3, as the other rows).
# INR ex-GST per call, by ecourts_plan. Failed calls are not billed; zero-result searches are.
PRICES = {
    "payg": {"search": 0.60, "case": 1.50, "refresh": 0.15, "order": 5.25},
    "enterprise": {"search": 0.20, "case": 0.50, "refresh": 0.05, "order": 1.75},
}
# bulk_refresh bills "refresh" per CNR; bulk_refresh_status is free.
BILLED_AS = {"bulk_refresh": "refresh"}

DEFAULT_MONTHLY_ALERT_PCTS = [80, 100]

OFFICIAL_PORTALS = {
    "SC": "https://www.sci.gov.in/case-status-case-no/",
    "HC": "https://hcservices.ecourts.gov.in/ecourtindiaHC/",
    "DC": "https://services.ecourts.gov.in/ecourtindia_v6/",
    "NCLT": "https://nclt.gov.in/",
    "NCLAT": "https://nclat.nic.in/",
    "CONSUMER": "https://e-jagriti.gov.in/",
}
