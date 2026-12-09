"""Čistá logika bez závislosti na Home Assistantu (testovatelná samostatně)."""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta


def state_at(rows, day):
    """Stav vodoměru na začátku dne `day` a příznak, zda jde o odhad.

    `rows` = [(datum, stav)] seřazené vzestupně, kde stav platí na ZAČÁTKU daného dne.
    Dny bez odečtu (výpadek sběrače) se dopočítají lineární interpolací mezi sousedními odečty,
    aby se spotřeba z výpadku rozdělila po dnech. Před začátkem dat se bere první známý stav.
    """
    if day < rows[0][0]:
        return rows[0][1], (rows[0][0] - day).days > 3
    if day >= rows[-1][0]:
        return rows[-1][1], False
    for (d0, s0), (d1, s1) in zip(rows, rows[1:]):
        if d0 <= day <= d1:
            if day == d0:
                return s0, False
            if day == d1:
                return s1, False
            gap = (d1 - d0).days
            return s0 + (s1 - s0) * (day - d0).days / gap, gap > 1
    return rows[-1][1], False


def parse_devices(page: str) -> dict:
    """Tabulka ze stránky Zařízení -> {'water': [(id, číslo, 'cold'|'hot')], 'env': [(id, číslo, místnost)]}."""
    water, env = [], []
    for row in re.findall(r"<tr[\s>].*?</tr>", page, re.S):
        link = re.search(r'href="/spark/devices/([0-9a-fA-F-]{36})/"[^>]*>(.*?)</a>', row, re.S)
        if not link:
            continue
        dev_id = link.group(1)
        name = html.unescape(re.sub(r"<[^>]+>", "", link.group(2))).strip()
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", row)).split())
        if "Senzor prostředí" in text:
            cell = re.search(r'data-column="location"[^>]*>(.*?)</td>', row, re.S)
            room = html.unescape(re.sub(r"<[^>]+>", "", cell.group(1))).strip() if cell else ""
            env.append((dev_id, name, "" if room == "-" else room))
        elif "Teplá voda" in text:
            water.append((dev_id, name, "hot"))
        elif "Studená voda" in text:
            water.append((dev_id, name, "cold"))
    return {"water": water, "env": env}


def parse_water(raw_points):
    """Řádky `metric-series` (label, fr, lr, value) -> seřazený seznam (datum, fr, lr, m3)."""
    out = []
    for p in raw_points or []:
        try:
            out.append(
                (date.fromisoformat(p["label"][:10]), float(p["fr"]), float(p["lr"]), float(p["value"]))
            )
        except (KeyError, TypeError, ValueError):
            continue
    out.sort(key=lambda r: r[0])
    return out


def parse_water_hourly(raw_points):
    """Hodinové řádky (label 'YYYY-MM-DD HH:00', fr, lr) -> [(datetime bez tz, lr)]; jen hodiny s odečtem."""
    out = []
    for p in raw_points or []:
        if p.get("lr") is None:
            continue
        try:
            out.append((datetime.strptime(p["label"], "%Y-%m-%d %H:%M"), float(p["lr"])))
        except (KeyError, TypeError, ValueError):
            continue
    out.sort()
    return out


_UNITS = (
    ("sekund", 1),
    ("minut", 60),
    ("hodin", 3600),
    ("den", 86400),
    ("dn", 86400),
    ("dní", 86400),
    ("týd", 7 * 86400),
)


def parse_age(text: str) -> timedelta | None:
    """'odečet před 51 minutami' / '1 hodinou, 5 minutami' -> timedelta (None, když se nepodaří přečíst).

    Web píše stáří jako zaokrouhlený relativní text; 'méně než minutou' bereme jako 0.
    """
    text = (text or "").lower()
    if "méně než" in text or "právě" in text:
        return timedelta(0)
    total = 0
    found = False
    for num, word in re.findall(r"(\d+)\s+([a-zěščřžýáíéúůďťň]+)", text):
        for stem, secs in _UNITS:
            if word.startswith(stem):
                total += int(num) * secs
                found = True
                break
    return timedelta(seconds=total) if found else None


def water_summary(points, today: date, key: str, label: str, time: datetime):
    """Z denních řádků spočítá hodnoty senzorů pro jeden vodoměr (hlavní + odvozená období).

    Řádek s datem D: lr = stav na KONCI dne D, value = spotřeba za den D. Řádek dneška je rozpracovaný
    (stav aktuální, spotřeba zatím částečná).
    """
    out = {}
    if not points:
        return out
    labels = [p[0] for p in points]
    last_state = points[-1][2]
    # stav na začátku dne D+1 = lr řádku D
    rows = [(lab + timedelta(days=1), lr) for lab, _fr, lr, _v in points]

    closed = [i for i, lab in enumerate(labels) if lab < today]
    idx = closed[-1] if closed else len(labels) - 1
    daily_day = labels[idx]
    pending = daily_day < today - timedelta(days=1)  # včerejší odečet ještě nedorazil
    suspect = points[idx][3] == 0  # nulová spotřeba bývá chybějící odečet

    history = [
        {
            "date": labels[i].isoformat(),
            "m3": points[i][3],
            "gap_days": (labels[i] - labels[i - 1]).days if i > 0 else 1,
        }
        for i in closed[-10:]
    ]

    month_start = today.replace(day=1)
    prev_start = (month_start - timedelta(days=1)).replace(day=1)
    out[key] = {
        "name": label,
        "value": last_state,
        "time": time,
        "kind": "water",
        "daily": points[idx][3],
        "daily_date": daily_day.isoformat(),
        "pending": pending,
        "suspect": suspect,
        "history": history,
    }
    today_s, today_e = state_at(rows, today)
    week_s, week_e = state_at(rows, today - timedelta(days=7))
    month_s, month_e = state_at(rows, month_start)
    prev_s, prev_e = state_at(rows, prev_start)
    year_s, year_e = state_at(rows, today.replace(month=1, day=1))
    for suffix, text, value, estimated in (
        ("dnes", "dnes", last_state - today_s, today_e),  # zatím naměřená spotřeba dnešního dne
        ("7_dni", "7 dní", last_state - week_s, week_e),
        ("tento_mesic", "tento měsíc", last_state - month_s, month_e),
        ("minuly_mesic", "minulý měsíc", month_s - prev_s, month_e or prev_e),
        ("tento_rok", "tento rok", last_state - year_s, year_e),
    ):
        out[f"{key}_{suffix}"] = {
            "name": f"{label} {text}",
            "value": round(value, 3),
            "time": time,
            "kind": "period",
            "estimated": estimated,
        }
    return out
