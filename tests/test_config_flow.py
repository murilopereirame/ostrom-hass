"""Config flow tests."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.ostrom.const import DOMAIN

from .conftest import AUTH_URL, CONTRACT_DYNAMIC, CONTRACT_FAIR, FakeOstrom

USER_INPUT = {
    "client_id": "id",
    "client_secret": "secret",
    "environment": "sandbox",
    "initial_import_days": 30,
}


async def _start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_single_contract(
    recorder_mock, hass: HomeAssistant, fake_ostrom: FakeOstrom
) -> None:
    """One contract creates the entry directly."""
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.ostrom.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["contract_id"] == "1"
    assert result["result"].unique_id == "sandbox_1"


async def test_multiple_contracts(
    recorder_mock, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Several contracts ask which one to use."""
    FakeOstrom([CONTRACT_DYNAMIC, CONTRACT_FAIR]).register(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "contract"
    with patch("custom_components.ostrom.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"contract_id": "2"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["contract_id"] == "2"


async def test_invalid_auth(
    recorder_mock, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Rejected credentials show an error."""
    aioclient_mock.post(AUTH_URL, status=401, json={"error": "invalid_client"})
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
