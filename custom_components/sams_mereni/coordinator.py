"""Stahování dat ze SAMS a import statistik."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SamsApi, SamsAuthError, SamsError
from .calc import parse_age, parse_water, parse_water_hourly, water_summary
from .const import CONF_SPACE_ID, DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

HISTORY_DAYS = 400  # roční spotřeba + minulý měsíc; web nejspíš drží data od připojení bytu


def _stat_meta(stat_id, name, unit, unit_class, has_mean, has_sum):
    """Metadata externích statistik; pole se přizpůsobí verzi HA (mean_type / has_mean / unit_class)."""
    from homeassistant.components.recorder.models import StatisticMetaData

    ann = getattr(StatisticMetaData, "__annotations__", {})
    meta = {
        "has_sum": has_sum,
        "name": name,
        "source": DOMAIN,
        "statistic_id": stat_id,
        "unit_of_measurement": unit,
    }
    if "has_mean" in ann:
        meta["has_mean"] = has_mean
    if "mean_type" in ann:
        from homeassistant.components.recorder.models import StatisticMeanType

        meta["mean_type"] = StatisticMeanType.ARITHMETIC if has_mean else StatisticMeanType.NONE
    if "unit_class" in ann:
        meta["unit_class"] = unit_class
    return meta


class SamsCoordinator(DataUpdateCoordinator):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: SamsApi) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, update_interval=SCAN_INTERVAL)
        self._api = api
        self._space = entry.data[CONF_SPACE_ID]
        self._devices: dict | None = None
        self._backfilled: set[str] = set()

    async def _async_update_data(self):
        try:
            return await self._fetch()
        except SamsAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SamsError as err:
            raise UpdateFailed(str(err)) from err

    async def _reading_time(self, dev_id: str) -> datetime | None:
        """Čas posledního odečtu zařízení z textu „odečet před N minutami“ (přesnost ~1 minuta)."""
        try:
            age = parse_age(await self._api.last_reading_text(dev_id))
        except SamsAuthError:
            raise
        except SamsError:
            return None
        return dt_util.now() - age if age is not None else None

    async def _fetch(self):
        if not self._devices or not (self._devices["water"] and self._devices["env"]):
            self._devices = await self._api.space_devices(self._space)
            for kind, label in (("water", "vodoměry"), ("env", "teplotní senzory")):
                if not self._devices[kind]:
                    _LOGGER.warning("SAMS: na stránce Zařízení nebyly nalezeny žádné %s", label)

        out = {}
        stats = []  # (statistic_id, název, typ, data)
        today = dt_util.now().date()

        # ---- teploty ----
        temp_times = []
        for dev_id, dev_name, room in self._devices["env"]:
            hourly = await self._api.metric_series(dev_id, "env:temperature", 7)
            pts = [(dt_util.parse_datetime(p["t"]), float(p["v"])) for p in hourly if p.get("v") is not None]
            pts = [(t, v) for t, v in pts if t is not None]
            if not pts:
                _LOGGER.warning("Senzor %s: web nevrátil za posledních 7 dní žádné teploty", dev_name)
                continue
            if dev_id not in self._backfilled:
                # starší historie přichází jen po dnech (půlnoční bod = denní průměr); hodinové body mají přednost
                daily = await self._api.metric_series(dev_id, "env:temperature", HISTORY_DAYS)
                first = min(t for t, _ in pts)
                older = [
                    (dt_util.parse_datetime(p["t"]), float(p["v"]))
                    for p in daily
                    if p.get("v") is not None and dt_util.parse_datetime(p["t"]) is not None
                ]
                pts = [(t, v) for t, v in older if t < first] + pts
                self._backfilled.add(dev_id)
            pts.sort()
            label = f"{dev_name} ({room})" if room else dev_name
            key = f"temp_{dev_name}"
            stats.append((key, f"Teplota {label}", "temp", pts))
            last_t, last_v = pts[-1]
            temp_times.append(last_t)
            out[key] = {"name": f"Teplota {label}", "value": last_v, "time": last_t, "kind": "temp"}

        # ---- voda ----
        now = dt_util.now()
        for dev_id, dev_name, kind in self._devices["water"]:
            # granularity=day je nutná: bez ní web delší období agreguje po týdnech/měsících (label 2026-W48)
            raw = await self._api.metric_series(dev_id, "water:total_volume", HISTORY_DAYS, "day")
            points = parse_water(raw)
            if not points:
                _LOGGER.warning("Vodoměr %s: web nevrátil použitelné denní řádky (%d bodů)", dev_name, len(raw))
                continue
            key = "water_hot" if kind == "hot" else "water_cold"
            label = "Teplá voda" if kind == "hot" else "Studená voda"
            # přesný čas posledního odečtu (web ho dává jen jako "před N minutami")
            read_at = await self._reading_time(dev_id) or now
            out.update(water_summary(points, today, key, label, read_at))

            # hodinové stavy: web je dává jen pro days=1 (posledních ~24 h) a jen pro hodiny s odečtem;
            # delší období vrací denní řádky
            hourly = parse_water_hourly(await self._api.metric_series(dev_id, "water:total_volume", 1, "hour"))
            hour_now = now.replace(minute=0, second=0, microsecond=0, tzinfo=None)
            hourly = [(t, lr) for t, lr in hourly if t < hour_now]  # rozpracovanou hodinu neimportujeme
            data = []
            # uzavřené dny po dnech: stav na konci dne D patří do poslední hodiny dne D (23:00)
            for day, _fr, lr, _v in points:
                if day >= today:
                    continue
                start = dt_util.as_utc(dt_util.start_of_local_day(day) + timedelta(hours=23))
                data.append({"start": start, "state": lr, "sum": lr})
            # dnešek (a poslední hodiny včerejška) z hodinových řádků; stejné hodiny přepíšou denní hodnotu
            tz = dt_util.get_default_time_zone()
            by_start = {d["start"]: d for d in data}
            for t, lr in hourly:
                start = dt_util.as_utc(t.replace(tzinfo=tz))
                by_start[start] = {"start": start, "state": lr, "sum": lr}
            data = [by_start[k] for k in sorted(by_start)]
            stats.append((key, label, "water", data))
            # totéž v litrech (karta statistics-graph jednotky nepřevádí): sams_mereni:water_cold_l / water_hot_l
            data_l = [{"start": d["start"], "state": d["state"] * 1000, "sum": d["sum"] * 1000} for d in data]
            stats.append((f"{key}_l", f"{label} (l)", "water_l", data_l))

        # ---- časy posledního odečtu ----
        times = [await self._reading_time(d) for d, _, _ in self._devices["env"]]
        times = [t for t in times if t]
        t = max(times) if times else (max(temp_times) if temp_times else None)
        if t:
            out["last_temp"] = {"name": "Poslední odečet teplot", "value": t, "time": t, "kind": "timestamp"}
        water_times = [out[k]["time"] for k in ("water_cold", "water_hot") if k in out]
        if water_times:
            t = max(water_times)
            out["last_water"] = {"name": "Poslední odečet vody", "value": t, "time": t, "kind": "timestamp"}

        try:
            self._import_statistics(stats)
        except Exception:  # import historie nesmí shodit senzory
            _LOGGER.exception("Import statistik ze SAMS selhal")
        return out

    def _import_statistics(self, stats):
        """Importuje hodinové teploty a denní stavy vody jako externí statistiky (idempotentně).

        Statistické ID: sams_mereni:temp_<číslo>, sams_mereni:water_cold, sams_mereni:water_hot.
        """
        from homeassistant.components.recorder.statistics import async_add_external_statistics

        for key, name, kind, points in stats:
            if not points:
                continue
            if kind == "temp":
                data = [
                    {"start": dt_util.as_utc(t.replace(minute=0, second=0, microsecond=0)), "mean": v, "min": v, "max": v}
                    for t, v in points
                ]
                meta = _stat_meta(f"{DOMAIN}:{key}", name, "°C", "temperature", True, False)
            elif kind == "water_l":
                data = points
                meta = _stat_meta(f"{DOMAIN}:{key}", name, "L", "volume", False, True)
            else:
                data = points
                meta = _stat_meta(f"{DOMAIN}:{key}", name, "m³", "volume", False, True)
            async_add_external_statistics(self.hass, meta, data)
