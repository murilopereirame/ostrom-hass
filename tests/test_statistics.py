"""Statistics import tests."""

from __future__ import annotations

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.statistics import (
    list_statistic_ids,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.ostrom.const import DOMAIN

from .conftest import CONTRACT_FAIR, FakeOstrom

CONS = "ostrom:contract_1_energy_consumption"
COST = "ostrom:contract_1_energy_cost"


def _entry(contract_id: str = "1", days: int = 3) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"sandbox_{contract_id}",
        data={
            "client_id": "id",
            "client_secret": "secret",
            "environment": "sandbox",
            "initial_import_days": days,
            "contract_id": contract_id,
        },
    )


async def _all(hass: HomeAssistant, stat_id: str):
    start = dt_util.utcnow() - timedelta(days=30)
    rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        None,
        {stat_id},
        "hour",
        None,
        {"sum", "state"},
    )
    return rows.get(stat_id, [])


@pytest.mark.freeze_time("2026-12-20 07:30:00+00:00")
async def test_initial_import_and_reimport(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    fake_ostrom: FakeOstrom,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """First setup backfills, later updates continue the running sum."""
    entry = _entry(days=3)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    rows = await _all(hass, CONS)
    # 3 days of complete hours, current (07:00) hour excluded
    assert len(rows) == 72
    assert dt_util.utc_from_timestamp(rows[-1]["start"]).hour == 6
    assert rows[-1]["sum"] == pytest.approx(72 * 0.5)

    cost = await _all(hass, COST)
    assert len(cost) == 72
    assert cost[0]["state"] == pytest.approx(0.5 * 0.30)
    assert cost[-1]["sum"] == pytest.approx(72 * 0.5 * 0.30)

    ids = await hass.async_add_executor_job(list_statistic_ids, hass)
    meta = {i["statistic_id"]: i for i in ids}
    assert meta[CONS]["statistics_unit_of_measurement"] == "kWh"
    assert meta[COST]["statistics_unit_of_measurement"] == "EUR"

    # Two hours later the meter revises the last day: 1 kWh per hour.
    fake_ostrom.kwh = 1.0
    freezer.tick(timedelta(hours=2))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    rows = await _all(hass, CONS)
    assert len(rows) == 74
    # 48h re-import window plus 2 new hours written at 1 kWh, rest stays 0.5
    revised = [r for r in rows if r["state"] == 1.0]
    assert len(revised) == 50
    assert rows[-1]["sum"] == pytest.approx(24 * 0.5 + 50 * 1.0)
    # sums stay monotonic and consistent
    for prev, cur in zip(rows, rows[1:]):
        assert cur["sum"] == pytest.approx(prev["sum"] + cur["state"])

    state = hass.states.get("sensor.ostrom_1_current_price")
    assert state is not None
    assert float(state.state) == pytest.approx(0.30)
    assert len(state.attributes["prices"]) == 48


@pytest.mark.freeze_time("2026-12-20 07:30:00+00:00")
async def test_meter_delay_and_fixed_tariff(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Late data is picked up; fixed tariffs get no cost or price sensors."""
    fake = FakeOstrom([CONTRACT_FAIR])
    fake.data_until = dt_util.parse_datetime("2026-12-19 00:00:00+00:00")
    fake.register(aioclient_mock)

    entry = _entry("2", days=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    stat = "ostrom:contract_2_energy_consumption"
    rows = await _all(hass, stat)
    assert dt_util.utc_from_timestamp(rows[-1]["start"]) == fake.data_until
    first_count = len(rows)

    fake.data_until = None
    freezer.tick(timedelta(hours=1))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    rows = await _all(hass, stat)
    assert dt_util.utc_from_timestamp(rows[-1]["start"]).hour == 7
    assert len(rows) == first_count + 31
    assert rows[-1]["sum"] == pytest.approx(len(rows) * 0.5)

    assert await _all(hass, "ostrom:contract_2_energy_cost") == []
    assert hass.states.get("sensor.ostrom_2_current_price") is None
    assert hass.states.get("sensor.ostrom_2_latest_smart_meter_reading") is not None
