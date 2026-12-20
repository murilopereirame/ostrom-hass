"""The Ostrom integration."""

from __future__ import annotations

from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import OstromApiClient, OstromAuthError, OstromError
from .const import CONF_CONTRACT_ID, CONF_ENVIRONMENT, ENV_PRODUCTION
from .coordinator import OstromConfigEntry, OstromCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: OstromConfigEntry) -> bool:
    """Set up Ostrom from a config entry."""
    client = OstromApiClient(
        async_get_clientsession(hass),
        entry.data[CONF_CLIENT_ID],
        entry.data[CONF_CLIENT_SECRET],
        entry.data.get(CONF_ENVIRONMENT, ENV_PRODUCTION),
    )
    try:
        contracts = await client.async_get_contracts()
    except OstromAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except OstromError as err:
        raise ConfigEntryNotReady(str(err)) from err

    contract = next(
        (c for c in contracts if c.id == str(entry.data[CONF_CONTRACT_ID])), None
    )
    if contract is None:
        raise ConfigEntryNotReady(
            f"Contract {entry.data[CONF_CONTRACT_ID]} not found for these credentials"
        )

    coordinator = OstromCoordinator(hass, entry, client, contract)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OstromConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
