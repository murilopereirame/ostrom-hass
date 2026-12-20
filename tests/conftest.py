"""Fixtures for Ostrom tests."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

AUTH_URL = "https://auth.sandbox.ostrom-api.io/oauth2/token"
API = "https://sandbox.ostrom-api.io"

CONTRACT_DYNAMIC = {
    "id": 1,
    "status": "ACTIVE",
    "productCode": "SIMPLY_DYNAMIC",
    "type": "ENERGY",
    "startDate": "2023-11-01",
    "address": {
        "zip": "22083",
        "city": "Hamburg",
        "street": "Mozartstr.",
        "houseNumber": "35",
    },
}
CONTRACT_FAIR = {
    "id": 2,
    "status": "OPEN",
    "productCode": "SIMPLY_FAIR",
    "type": "ENERGY",
    "startDate": "2023-12-15",
    "address": {"zip": "10179", "city": "Berlin"},
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Enable custom integrations (recorder first, it must start before hass)."""
    return


def _hours(start: datetime, end: datetime):
    cur = start
    while cur <= end:  # the sandbox treats endDate as inclusive
        yield cur
        cur += timedelta(hours=1)


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


class FakeOstrom:
    """Deterministic stand-in for the Ostrom API."""

    def __init__(self, contracts):
        self.contracts = contracts
        self.kwh = 0.5
        self.price_ct = 10.0
        self.taxes_ct = 20.0
        self.data_until: datetime | None = None  # simulate meter delay

    def register(self, mock: AiohttpClientMocker) -> None:
        mock.clear_requests()
        mock.post(
            AUTH_URL,
            json={"access_token": "tok", "token_type": "Bearer", "expires_in": 3599},
            status=201,
        )
        mock.get(f"{API}/contracts", json={"data": self.contracts})
        mock.get(
            re.compile(rf"{API}/contracts/\d+/energy-consumption.*"),
            side_effect=self._consumption,
        )
        mock.get(re.compile(rf"{API}/spot-prices.*"), side_effect=self._prices)

    async def _consumption(self, method, url, data):
        from pytest_homeassistant_custom_component.test_util.aiohttp import (
            AiohttpClientMockResponse,
        )

        start, end = _parse(url.query["startDate"]), _parse(url.query["endDate"])
        if self.data_until is not None:
            end = min(end, self.data_until)
        rows = [
            {"date": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "kWh": self.kwh}
            for h in _hours(start, end)
        ]
        return AiohttpClientMockResponse(method, url, json={"data": rows})

    async def _prices(self, method, url, data):
        from pytest_homeassistant_custom_component.test_util.aiohttp import (
            AiohttpClientMockResponse,
        )

        start, end = _parse(url.query["startDate"]), _parse(url.query["endDate"])
        rows = [
            {
                "date": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "grossKwhPrice": self.price_ct,
                "grossKwhTaxAndLevies": self.taxes_ct,
                "grossMonthlyOstromBaseFee": 6,
                "grossMonthlyGridFees": 7.14,
            }
            for h in _hours(start, end - timedelta(hours=1))
        ]
        return AiohttpClientMockResponse(method, url, json={"data": rows})


@pytest.fixture
def fake_ostrom(aioclient_mock: AiohttpClientMocker) -> FakeOstrom:
    """Fake API with a single dynamic contract."""
    fake = FakeOstrom([CONTRACT_DYNAMIC])
    fake.register(aioclient_mock)
    return fake
