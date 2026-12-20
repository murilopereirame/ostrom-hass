"""Constants for the Ostrom integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "ostrom"

CONF_ENVIRONMENT: Final = "environment"
CONF_CONTRACT_ID: Final = "contract_id"
CONF_INITIAL_IMPORT_DAYS: Final = "initial_import_days"

ENV_PRODUCTION: Final = "production"
ENV_SANDBOX: Final = "sandbox"
ENVIRONMENTS: Final = [ENV_PRODUCTION, ENV_SANDBOX]

DEFAULT_INITIAL_IMPORT_DAYS: Final = 365
MAX_INITIAL_IMPORT_DAYS: Final = 3 * 365

UPDATE_INTERVAL: Final = timedelta(hours=1)

# Smart meter data can arrive late, so every update re-imports this window.
REIMPORT_WINDOW: Final = timedelta(hours=48)
# Size of a single request against the consumption / price endpoints.
FETCH_CHUNK: Final = timedelta(days=30)

# Products billed on the hourly day-ahead spot price.
DYNAMIC_PRODUCT_CODES: Final = {"SIMPLY_DYNAMIC"}
