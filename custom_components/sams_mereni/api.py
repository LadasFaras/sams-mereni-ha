"""Klient webu https://sams.enerooo.cloud (Django, přihlášení přes session cookie)."""
from __future__ import annotations

import html as html_lib
import logging
import re

import aiohttp
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .calc import parse_devices
from .const import BASE_URL

_LOGGER = logging.getLogger(__name__)

UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


class SamsError(Exception):
    """Obecná chyba komunikace."""


class SamsAuthError(SamsError):
    """Chybné přihlášení."""


class SamsApi:
    def __init__(self, hass, email: str, password: str) -> None:
        # vlastní session = vlastní cookie jar
        self._s = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
        self._email = email
        self._password = password

    async def login(self) -> None:
        url = f"{BASE_URL}/accounts/login/"
        try:
            async with self._s.get(url) as r:
                page = await r.text()
            tokens = re.findall(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
            if not tokens:
                raise SamsError("Na přihlašovací stránce nebyl nalezen CSRF token")
            data = {
                "csrfmiddlewaretoken": tokens[-1],  # poslední = formulář přihlášení
                "login": self._email,
                "password": self._password,
                "next": "/",
            }
            async with self._s.post(url, data=data, headers={"Referer": url}) as r:
                final = str(r.url)
        except aiohttp.ClientError as err:
            raise SamsError(f"Web SAMS je nedostupný: {err}") from err
        if "/accounts/login" in final:
            raise SamsAuthError("Přihlášení selhalo (e-mail nebo heslo)")

    async def _request(self, path: str, params: dict | None = None, want_json: bool = True):
        """GET s jedním opakováním po opětovném přihlášení (session po čase vyprší)."""
        url = f"{BASE_URL}{path}"
        for attempt in (0, 1):
            try:
                async with self._s.get(url, params=params, allow_redirects=False) as r:
                    if r.status == 200 and (not want_json or "json" in r.headers.get("Content-Type", "")):
                        return await (r.json(content_type=None) if want_json else r.text())
                    status = r.status
            except aiohttp.ClientError as err:
                raise SamsError(f"Web SAMS je nedostupný: {err}") from err
            if attempt == 0 and status in (301, 302, 303, 307, 401, 403, 200):
                await self.login()
                continue
            raise SamsError(f"Nelze načíst {path} (HTTP {status})")
        raise SamsError(f"Nelze načíst {path}")

    async def list_spaces(self) -> list[tuple[str, str]]:
        """Prostory (byty) dostupné uživateli: [(uuid, název)]."""
        page = await self._request("/spark/spaces/", want_json=False)
        ids = []
        for m in re.finditer(rf"/spark/spaces/({UUID})/", page):
            if m.group(1) not in ids:
                ids.append(m.group(1))
        spaces = []
        for sid in ids:
            name = sid
            try:
                dash = await self._request(f"/spark/spaces/{sid}/dashboard/", want_json=False)
                t = re.search(r"<title>\s*(.*?)\s*</title>", dash, re.S)
                if t:
                    name = html_lib.unescape(t.group(1)).split(" - Přehled")[0].split(" | ")[0].strip() or sid
            except SamsError:
                pass
            spaces.append((sid, name))
        return spaces

    async def space_devices(self, space_id: str) -> dict:
        """Zařízení bytu ze stránky Zařízení: {'water': [(id, číslo, 'cold'|'hot')], 'env': [(id, číslo, místnost)]}.

        Dashboard (`chart-data`) od 12/2026 vrací `envPerDevice` prázdné, i když senzory data mají.
        """
        page = await self._request("/spark/devices/", {"space": space_id}, want_json=False)
        return parse_devices(page)

    async def metric_series(
        self, device_id: str, target: str, days: int, granularity: str | None = None
    ) -> list[dict]:
        params = {"target": target, "days": days, "mode": "datetime"}
        if granularity:
            params["granularity"] = granularity
        j = await self._request(f"/spark/devices/{device_id}/dashboard/api/metric-series/", params)
        return j.get("points") or []

    async def last_reading_text(self, device_id: str) -> str | None:
        """Text 'odečet před N minutami' ze stránky zařízení (jediné místo, kde web dává čas odečtu)."""
        page = await self._request(f"/spark/devices/{device_id}/", want_json=False)
        m = re.search(r"odečet\s+před\s+([^<\n]+?)\s*(?:<|\n)", page)
        return m.group(1).strip() if m else None
