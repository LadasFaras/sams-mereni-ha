"""Integrace SAMS měření (zákaznická zóna https://sams.enerooo.cloud)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .api import SamsApi, SamsAuthError, SamsError
from .coordinator import SamsCoordinator

PLATFORMS = [Platform.SENSOR]

type SamsConfigEntry = ConfigEntry[SamsCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: SamsConfigEntry) -> bool:
    api = SamsApi(hass, entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
    try:
        await api.login()
    except SamsAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except SamsError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = SamsCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SamsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
