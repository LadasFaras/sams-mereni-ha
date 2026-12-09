"""Nastavení přes UI: e-mail + heslo, výběr bytu (prostoru)."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from .api import SamsApi, SamsAuthError, SamsError
from .const import CONF_SPACE_ID, CONF_SPACE_NAME, DOMAIN

USER_SCHEMA = vol.Schema({vol.Required(CONF_EMAIL): str, vol.Required(CONF_PASSWORD): str})


class SamsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._creds: dict[str, str] = {}
        self._spaces: list[tuple[str, str]] = []
        self._reauth_entry = None

    async def _try_login(self, email: str, password: str) -> str | None:
        """Vrátí kód chyby nebo None."""
        api = SamsApi(self.hass, email, password)
        try:
            await api.login()
            self._spaces = await api.list_spaces()
        except SamsAuthError:
            return "invalid_auth"
        except SamsError:
            return "cannot_connect"
        return None if self._spaces else "no_spaces"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            err = await self._try_login(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            if err is None:
                self._creds = user_input
                if len(self._spaces) == 1:
                    return await self._create(*self._spaces[0])
                return await self.async_step_space()
            errors["base"] = err
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_space(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        names = dict(self._spaces)
        if user_input is not None:
            sid = user_input[CONF_SPACE_ID]
            return await self._create(sid, names[sid])
        schema = vol.Schema({vol.Required(CONF_SPACE_ID): vol.In(names)})
        return self.async_show_form(step_id="space", data_schema=schema)

    async def _create(self, space_id: str, space_name: str) -> ConfigFlowResult:
        await self.async_set_unique_id(space_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"SAMS {space_name}",
            data={**self._creds, CONF_SPACE_ID: space_id, CONF_SPACE_NAME: space_name},
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        self._reauth_entry = self._get_reauth_entry()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._reauth_entry
        if user_input is not None:
            email = entry.data[CONF_EMAIL]
            err = await self._try_login(email, user_input[CONF_PASSWORD])
            if err is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            errors["base"] = err
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            errors=errors,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
        )
