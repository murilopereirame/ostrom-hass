"""Config flow for Ostrom."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import OstromApiClient, OstromAuthError, OstromContract, OstromError
from .const import (
    CONF_CONTRACT_ID,
    CONF_ENVIRONMENT,
    CONF_INITIAL_IMPORT_DAYS,
    DEFAULT_INITIAL_IMPORT_DAYS,
    DOMAIN,
    ENV_PRODUCTION,
    ENVIRONMENTS,
    MAX_INITIAL_IMPORT_DAYS,
)

_LOGGER = logging.getLogger(__name__)

PORTAL_URL = "https://developer.ostrom-api.io/"

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_CLIENT_ID): str,
        vol.Required(CONF_CLIENT_SECRET): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        vol.Required(CONF_ENVIRONMENT, default=ENV_PRODUCTION): SelectSelector(
            SelectSelectorConfig(
                options=ENVIRONMENTS,
                translation_key=CONF_ENVIRONMENT,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Required(
            CONF_INITIAL_IMPORT_DAYS, default=DEFAULT_INITIAL_IMPORT_DAYS
        ): NumberSelector(
            NumberSelectorConfig(
                min=1,
                max=MAX_INITIAL_IMPORT_DAYS,
                step=1,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement="days",
            )
        ),
    }
)


class OstromConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Ostrom."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}
        self._contracts: list[OstromContract] = []

    async def _async_fetch_contracts(
        self, data: Mapping[str, Any]
    ) -> tuple[list[OstromContract], dict[str, str]]:
        client = OstromApiClient(
            async_get_clientsession(self.hass),
            data[CONF_CLIENT_ID].strip(),
            data[CONF_CLIENT_SECRET].strip(),
            data.get(CONF_ENVIRONMENT, ENV_PRODUCTION),
        )
        try:
            contracts = await client.async_get_contracts()
        except OstromAuthError:
            return [], {"base": "invalid_auth"}
        except OstromError:
            return [], {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error")
            return [], {"base": "unknown"}
        if not contracts:
            return [], {"base": "no_contracts"}
        return contracts, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for API client credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            contracts, errors = await self._async_fetch_contracts(user_input)
            if not errors:
                self._data = {
                    CONF_CLIENT_ID: user_input[CONF_CLIENT_ID].strip(),
                    CONF_CLIENT_SECRET: user_input[CONF_CLIENT_SECRET].strip(),
                    CONF_ENVIRONMENT: user_input[CONF_ENVIRONMENT],
                    CONF_INITIAL_IMPORT_DAYS: int(user_input[CONF_INITIAL_IMPORT_DAYS]),
                }
                self._contracts = contracts
                if len(contracts) == 1:
                    return await self._async_create(contracts[0])
                return await self.async_step_contract()

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"portal_url": PORTAL_URL},
        )

    async def async_step_contract(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the contract when the account has several."""
        if user_input is not None:
            contract = next(
                c for c in self._contracts if c.id == user_input[CONF_CONTRACT_ID]
            )
            return await self._async_create(contract)

        return self.async_show_form(
            step_id="contract",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONTRACT_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(
                                    value=c.id, label=f"{c.title} – {c.status}"
                                )
                                for c in self._contracts
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def _async_create(self, contract: OstromContract) -> ConfigFlowResult:
        await self.async_set_unique_id(f"{self._data[CONF_ENVIRONMENT]}_{contract.id}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"Ostrom {contract.title}",
            data={**self._data, CONF_CONTRACT_ID: contract.id},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle rejected credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data = {**entry.data, **user_input}
            contracts, errors = await self._async_fetch_contracts(data)
            if not errors and not any(
                c.id == str(entry.data[CONF_CONTRACT_ID]) for c in contracts
            ):
                errors = {"base": "contract_missing"}
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_CLIENT_ID: user_input[CONF_CLIENT_ID].strip(),
                        CONF_CLIENT_SECRET: user_input[CONF_CLIENT_SECRET].strip(),
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CLIENT_ID, default=entry.data[CONF_CLIENT_ID]
                    ): str,
                    vol.Required(CONF_CLIENT_SECRET): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )
