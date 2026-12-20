# Ostrom Consumption (Unofficial) for Home Assistant

> **Disclaimer:** This is an independent, unofficial community project. It is not
> affiliated with, endorsed by, sponsored by or otherwise associated with Ostrom GmbH.
> Ostrom™ is a trademark of Ostrom GmbH, Berlin; all other trademarks are the
> property of their respective owners. The name is used only to describe which
> service this integration connects to. Data comes from the public
> [Ostrom API](https://docs.ostrom-api.io/) and is provided without any warranty;
> check your official Ostrom bill for authoritative figures.

Custom integration that imports hourly smart meter consumption from
[Ostrom](https://www.ostrom.de/) into Home Assistant's long-term statistics, so it
shows up in the **Energy** dashboard. For the dynamic tariff (`SIMPLY_DYNAMIC`) it
also imports the hourly cost and exposes the current price.

## What you get

| Item | Type | Notes |
| --- | --- | --- |
| `ostrom:contract_<id>_energy_consumption` | statistic (kWh) | Hourly grid consumption from the smart meter. Pick it in the Energy dashboard as *Grid consumption*. |
| `ostrom:contract_<id>_energy_cost` | statistic (EUR) | Dynamic tariff only. Hourly kWh × (spot price + taxes/levies/grid fees, incl. VAT). Pick it as *Use an entity tracking the total costs*. |
| Current price | sensor (EUR/kWh) | Dynamic tariff only. All-in variable price for the current hour; attribute `prices` lists today and tomorrow. |
| Current spot price | sensor (EUR/kWh) | Dynamic tariff only, disabled by default. Spot price incl. VAT without taxes and fees. |
| Lowest / highest / average price today | sensors (EUR/kWh) | Dynamic tariff only. |
| Latest smart meter reading / Latest hourly consumption | diagnostic sensors | Shows how far the imported data reaches. |

The cost statistic covers the per-kWh part of the bill. Monthly fixed fees (Ostrom
base fee and grid metering fees) are not included.

Smart meter data reaches Ostrom with a delay. The integration polls every hour and
re-imports the last 48 hours each time, so late or corrected readings are picked up
and the running totals stay consistent.

## Installation

### HACS
1. HACS → Integrations → ⋮ → *Custom repositories* → add this repository as an *Integration*.
2. Install **Ostrom Consumption (Unofficial)** and restart Home Assistant.

### Manual
Copy `custom_components/ostrom` into your Home Assistant `config/custom_components/`
folder and restart.

Requires Home Assistant 2025.10 or newer.

## Setup

1. Log in to the [Ostrom Developer Portal](https://developer.ostrom-api.io/) with
   the Ostrom app account and create an API client. Note the client ID and secret.
2. In Home Assistant go to *Settings → Devices & services → Add integration → Ostrom Consumption (Unofficial)*.
3. Enter the client ID and secret, choose **Production**, and choose how many days of
   history to import on first setup (default 365).
4. If the account has several contracts, pick one. Add the integration again for
   each further contract.
5. Open *Settings → Dashboards → Energy*, add a grid consumption source and pick
   `Ostrom <id> energy consumption`. For the dynamic tariff, choose
   *Use an entity tracking the total costs* and pick `Ostrom <id> energy cost`.
   For a fixed tariff, enter the price per kWh instead.

The first import of a year of hourly data runs in the background and takes a few
seconds. The Energy dashboard can take up to an hour to show it.

## Sandbox

Choosing **Sandbox** in the setup uses `sandbox.ostrom-api.io`, which returns random
test data (two contracts: one dynamic, one fixed). Useful to try the integration
without a real account.

## Legal

This project is not associated with Ostrom GmbH. Ostrom™ is a trademark of
Ostrom GmbH (see the [Ostrom legal notice](https://www.ostrom.de/en/imprint)).
For questions about your contract, tariff or bill, contact Ostrom directly. Do not
contact Ostrom about issues with this integration; use this repository's
[issue tracker](https://github.com/murilopereirame/ostrom-hass/issues) instead.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```
