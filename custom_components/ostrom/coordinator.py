"""Coordinator that imports Ostrom smart meter data into long-term statistics."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from .api import (
    ConsumptionReading,
    OstromApiClient,
    OstromAuthError,
    OstromContract,
    OstromError,
    SpotPrice,
    chunked,
    hour_floor,
)
from .const import (
    CONF_INITIAL_IMPORT_DAYS,
    DEFAULT_INITIAL_IMPORT_DAYS,
    DOMAIN,
    DYNAMIC_PRODUCT_CODES,
    FETCH_CHUNK,
    REIMPORT_WINDOW,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)

type OstromConfigEntry = ConfigEntry[OstromCoordinator]


@dataclass
class OstromData:
    """Data exposed to entities."""

    prices: list[SpotPrice] = field(default_factory=list)
    last_reading: ConsumptionReading | None = None

    def price_at(self, when: datetime) -> SpotPrice | None:
        """Return the price valid at ``when``."""
        start = hour_floor(when)
        for price in self.prices:
            if price.start == start:
                return price
        return None


def statistic_id(contract_id: str, kind: str) -> str:
    """Build the external statistic id for a contract."""
    safe = "".join(c if c.isalnum() else "_" for c in contract_id).lower()
    return f"{DOMAIN}:contract_{safe}_energy_{kind}"


class OstromCoordinator(DataUpdateCoordinator[OstromData]):
    """Fetch prices and import hourly consumption (and cost) statistics."""

    config_entry: OstromConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: OstromConfigEntry,
        client: OstromApiClient,
        contract: OstromContract,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{contract.id}",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.contract = contract
        self.consumption_statistic_id = statistic_id(contract.id, "consumption")
        self.cost_statistic_id = statistic_id(contract.id, "cost")

    @property
    def is_dynamic(self) -> bool:
        """Return True when the contract is billed on the hourly spot price."""
        return self.contract.product_code in DYNAMIC_PRODUCT_CODES

    async def _async_update_data(self) -> OstromData:
        try:
            prices: list[SpotPrice] = []
            if self.is_dynamic:
                today = hour_floor(dt_util.start_of_local_day())
                prices = await self.client.async_get_spot_prices(
                    today, today + timedelta(days=2), self.contract.zip_code
                )
            last_reading = await self._async_import_statistics()
        except OstromAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except OstromError as err:
            raise UpdateFailed(str(err)) from err

        if last_reading is None and self.data is not None:
            last_reading = self.data.last_reading
        return OstromData(prices=prices, last_reading=last_reading)

    async def _async_resume_point(
        self, stat_id: str, initial_start: datetime
    ) -> tuple[datetime, float]:
        """Return (first hour to (re)write, running sum just before that hour)."""
        recorder = get_instance(self.hass)
        last = await recorder.async_add_executor_job(
            get_last_statistics, self.hass, 1, stat_id, True, {"sum"}
        )
        if not last or not last.get(stat_id):
            return initial_start, 0.0

        last_start = dt_util.utc_from_timestamp(last[stat_id][0]["start"])
        lookback = last_start + HOUR - REIMPORT_WINDOW
        rows = await recorder.async_add_executor_job(
            statistics_during_period,
            self.hass,
            lookback,
            None,
            {stat_id},
            "hour",
            None,
            {"sum", "state"},
        )
        first = (rows.get(stat_id) or [None])[0]
        if first is None:
            # Should not happen, the last statistic is inside the window.
            return last_start + HOUR, float(last[stat_id][0].get("sum") or 0)
        start = dt_util.utc_from_timestamp(first["start"])
        base = float(first.get("sum") or 0) - float(first.get("state") or 0)
        return start, base

    async def _async_import_statistics(self) -> ConsumptionReading | None:
        """Import hourly statistics; return the newest reading seen."""
        end = hour_floor(dt_util.utcnow())  # current hour is not complete yet
        days = int(
            self.config_entry.data.get(
                CONF_INITIAL_IMPORT_DAYS, DEFAULT_INITIAL_IMPORT_DAYS
            )
        )
        initial_start = hour_floor(end - timedelta(days=days))
        if self.contract_start and self.contract_start > initial_start:
            initial_start = self.contract_start

        cons_start, cons_sum = await self._async_resume_point(
            self.consumption_statistic_id, initial_start
        )
        cost_start, cost_sum = cons_start, 0.0
        if self.is_dynamic:
            cost_start, cost_sum = await self._async_resume_point(
                self.cost_statistic_id, initial_start
            )

        fetch_start = min(cons_start, cost_start)
        if fetch_start >= end:
            return None

        readings: list[ConsumptionReading] = []
        for chunk_start, chunk_end in chunked(fetch_start, end, FETCH_CHUNK):
            readings.extend(
                await self.client.async_get_consumption(
                    self.contract.id, chunk_start, chunk_end
                )
            )
        if not readings:
            _LOGGER.debug("No new consumption data for contract %s", self.contract.id)
            return None

        consumption_stats: list[StatisticData] = []
        for reading in readings:
            if reading.start < cons_start:
                continue
            cons_sum += reading.kwh
            consumption_stats.append(
                StatisticData(start=reading.start, state=reading.kwh, sum=cons_sum)
            )

        name = f"Ostrom {self.contract.id}"
        if consumption_stats:
            _LOGGER.debug(
                "Importing %s consumption statistics for %s from %s",
                len(consumption_stats),
                self.consumption_statistic_id,
                consumption_stats[0]["start"],
            )
            async_add_external_statistics(
                self.hass,
                StatisticMetaData(
                    mean_type=StatisticMeanType.NONE,
                    has_sum=True,
                    name=f"{name} energy consumption",
                    source=DOMAIN,
                    statistic_id=self.consumption_statistic_id,
                    unit_class=EnergyConverter.UNIT_CLASS,
                    unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                ),
                consumption_stats,
            )

        if self.is_dynamic:
            await self._async_import_cost(readings, cost_start, cost_sum, end, name)

        return readings[-1]

    async def _async_import_cost(
        self,
        readings: list[ConsumptionReading],
        cost_start: datetime,
        cost_sum: float,
        end: datetime,
        name: str,
    ) -> None:
        """Import hourly cost statistics computed from spot prices."""
        relevant = [r for r in readings if r.start >= cost_start]
        if not relevant:
            return
        prices: dict[datetime, SpotPrice] = {}
        for chunk_start, chunk_end in chunked(relevant[0].start, end, FETCH_CHUNK):
            for price in await self.client.async_get_spot_prices(
                chunk_start, chunk_end, self.contract.zip_code
            ):
                prices[price.start] = price

        cost_stats: list[StatisticData] = []
        for reading in relevant:
            price = prices.get(reading.start)
            if price is None:
                # Keep the series gap free; retry from here on the next update.
                _LOGGER.debug(
                    "No price for %s yet, stopping cost import", reading.start
                )
                break
            cost = reading.kwh * price.total_eur_per_kwh
            cost_sum += cost
            cost_stats.append(
                StatisticData(start=reading.start, state=cost, sum=cost_sum)
            )
        if not cost_stats:
            return
        async_add_external_statistics(
            self.hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=f"{name} energy cost",
                source=DOMAIN,
                statistic_id=self.cost_statistic_id,
                unit_class=None,
                unit_of_measurement="EUR",
            ),
            cost_stats,
        )

    @property
    def contract_start(self) -> datetime | None:
        """Start of the contract, if known."""
        if not self.contract.start_date:
            return None
        try:
            day = datetime.fromisoformat(self.contract.start_date)
        except ValueError:
            return None
        if day.tzinfo is None:
            day = day.replace(tzinfo=UTC)
        return hour_floor(day)
