"""Minimal async client for the Ostrom API."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp

from .const import ENV_PRODUCTION, ENV_SANDBOX

_LOGGER = logging.getLogger(__name__)

API_URLS = {
    ENV_PRODUCTION: "https://production.ostrom-api.io",
    ENV_SANDBOX: "https://sandbox.ostrom-api.io",
}
AUTH_URLS = {
    ENV_PRODUCTION: "https://auth.production.ostrom-api.io/oauth2/token",
    ENV_SANDBOX: "https://auth.sandbox.ostrom-api.io/oauth2/token",
}
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60)


class OstromError(Exception):
    """Base error for the Ostrom API."""


class OstromAuthError(OstromError):
    """Credentials were rejected."""


class OstromConnectionError(OstromError):
    """The API could not be reached or returned an unexpected answer."""


@dataclass(frozen=True, slots=True)
class OstromContract:
    """A supply contract."""

    id: str
    type: str
    product_code: str
    status: str
    zip_code: str | None
    city: str | None
    street: str | None
    house_number: str | None
    start_date: str | None = None

    @property
    def title(self) -> str:
        """Human readable label."""
        place = " ".join(p for p in (self.street, self.house_number) if p)
        if self.city:
            place = f"{place}, {self.city}" if place else self.city
        return f"{self.product_code} #{self.id}" + (f" ({place})" if place else "")

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> OstromContract:
        """Build from the API representation."""
        address = data.get("address") or {}
        return cls(
            id=str(data["id"]),
            type=str(data.get("type", "")),
            product_code=str(data.get("productCode", "")),
            status=str(data.get("status", "")),
            zip_code=address.get("zip"),
            city=address.get("city"),
            street=address.get("street"),
            house_number=address.get("houseNumber"),
            start_date=data.get("startDate"),
        )


@dataclass(frozen=True, slots=True)
class ConsumptionReading:
    """Energy consumed during one hour starting at ``start``."""

    start: datetime
    kwh: float


@dataclass(frozen=True, slots=True)
class SpotPrice:
    """Prices valid for one hour starting at ``start``."""

    start: datetime
    gross_kwh_price: float
    """Day-ahead spot price incl. VAT in ct/kWh."""
    gross_kwh_taxes_and_levies: float
    """Taxes, levies and variable grid fees incl. VAT in ct/kWh."""
    gross_monthly_base_fee: float
    gross_monthly_grid_fees: float

    @property
    def total_eur_per_kwh(self) -> float:
        """All-in variable price in EUR/kWh."""
        return (self.gross_kwh_price + self.gross_kwh_taxes_and_levies) / 100


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _parse_date(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


class OstromApiClient:
    """Talks to the Ostrom API with client credentials."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        client_id: str,
        client_secret: str,
        environment: str = ENV_PRODUCTION,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._client_id = client_id
        self._client_secret = client_secret
        self._api_url = API_URLS[environment]
        self._auth_url = AUTH_URLS[environment]
        self._token: str | None = None
        self._token_expires = 0.0
        self._token_lock = asyncio.Lock()

    async def _async_get_token(self, force: bool = False) -> str:
        async with self._token_lock:
            if not force and self._token and time.monotonic() < self._token_expires:
                return self._token
            try:
                async with self._session.post(
                    self._auth_url,
                    data={"grant_type": "client_credentials"},
                    auth=aiohttp.BasicAuth(self._client_id, self._client_secret),
                    headers={"accept": "application/json"},
                    timeout=REQUEST_TIMEOUT,
                ) as resp:
                    if resp.status in (400, 401, 403):
                        raise OstromAuthError(
                            f"Authentication failed ({resp.status}): {await resp.text()}"
                        )
                    if not 200 <= resp.status < 300:
                        raise OstromConnectionError(
                            f"Token request failed ({resp.status})"
                        )
                    payload = await resp.json()
            except (aiohttp.ClientError, TimeoutError) as err:
                raise OstromConnectionError(f"Token request failed: {err}") from err
            token = payload.get("access_token")
            if not token:
                raise OstromAuthError("No access token in response")
            self._token = token
            # Refresh a minute early.
            self._token_expires = (
                time.monotonic() + int(payload.get("expires_in", 3600)) - 60
            )
            return token

    async def _async_get(self, path: str, params: dict[str, str] | None = None) -> Any:
        for attempt in range(2):
            token = await self._async_get_token(force=attempt > 0)
            try:
                async with self._session.get(
                    f"{self._api_url}{path}",
                    params=params,
                    headers={
                        "accept": "application/json",
                        "authorization": f"Bearer {token}",
                    },
                    timeout=REQUEST_TIMEOUT,
                ) as resp:
                    if resp.status == 401 and attempt == 0:
                        continue
                    if resp.status in (401, 403):
                        raise OstromAuthError(f"Access denied ({resp.status})")
                    if resp.status == 429:
                        raise OstromConnectionError("Ostrom API rate limit reached")
                    if not 200 <= resp.status < 300:
                        raise OstromConnectionError(
                            f"GET {path} failed ({resp.status}): {await resp.text()}"
                        )
                    return await resp.json()
            except (aiohttp.ClientError, TimeoutError) as err:
                raise OstromConnectionError(f"GET {path} failed: {err}") from err
        raise OstromAuthError("Access denied")

    async def async_get_contracts(self) -> list[OstromContract]:
        """Return the contracts of the API client's user."""
        payload = await self._async_get("/contracts")
        return [OstromContract.from_api(item) for item in payload.get("data", [])]

    async def async_get_consumption(
        self, contract_id: str, start: datetime, end: datetime
    ) -> list[ConsumptionReading]:
        """Return hourly readings with ``start <= reading.start < end``."""
        payload = await self._async_get(
            f"/contracts/{contract_id}/energy-consumption",
            {"startDate": _iso(start), "endDate": _iso(end), "resolution": "HOUR"},
        )
        readings: dict[datetime, ConsumptionReading] = {}
        for item in payload.get("data", []):
            if item.get("kWh") is None or not item.get("date"):
                continue
            when = _parse_date(item["date"])
            if start <= when < end:
                readings[when] = ConsumptionReading(when, float(item["kWh"]))
        return [readings[key] for key in sorted(readings)]

    async def async_get_spot_prices(
        self, start: datetime, end: datetime, zip_code: str | None
    ) -> list[SpotPrice]:
        """Return hourly prices with ``start <= price.start < end``."""
        params = {"startDate": _iso(start), "endDate": _iso(end), "resolution": "HOUR"}
        if zip_code:
            params["zip"] = zip_code
        payload = await self._async_get("/spot-prices", params)
        prices: dict[datetime, SpotPrice] = {}
        for item in payload.get("data", []):
            if not item.get("date"):
                continue
            when = _parse_date(item["date"])
            if not start <= when < end:
                continue
            prices[when] = SpotPrice(
                start=when,
                gross_kwh_price=float(item.get("grossKwhPrice") or 0),
                gross_kwh_taxes_and_levies=float(item.get("grossKwhTaxAndLevies") or 0),
                gross_monthly_base_fee=float(
                    item.get("grossMonthlyOstromBaseFee") or 0
                ),
                gross_monthly_grid_fees=float(item.get("grossMonthlyGridFees") or 0),
            )
        return [prices[key] for key in sorted(prices)]


def hour_floor(value: datetime) -> datetime:
    """Round down to the full hour in UTC."""
    return value.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def chunked(start: datetime, end: datetime, size: timedelta):
    """Yield (chunk_start, chunk_end) windows covering [start, end)."""
    cursor = start
    while cursor < end:
        nxt = min(cursor + size, end)
        yield cursor, nxt
        cursor = nxt
