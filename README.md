# SAMS měření pro Home Assistant

Neoficiální integrace zákaznické zóny [sams.enerooo.cloud](https://sams.enerooo.cloud): teploty z bytových senzorů
a spotřeba studené a teplé vody. Není nijak spojená s provozovatelem webu.

## Instalace přes HACS

1. HACS → ⋮ → **Vlastní repozitáře** → `https://github.com/LadasFaras/sams-mereni-ha`, typ **Integrace**.
2. Stáhnout **SAMS měření** a restartovat Home Assistant.
3. Nastavení → Zařízení a služby → Přidat integraci → **SAMS měření** (e-mail a heslo do zóny).

## Co vytvoří

- teploty ze senzorů prostředí a čas posledního odečtu,
- stav vodoměrů a spotřebu: dnes, 7 dní, tento a minulý měsíc, tento rok,
- externí statistiky `sams_mereni:temp_<číslo>`, `sams_mereni:water_cold(_l)`, `sams_mereni:water_hot(_l)`.

Data se stahují každých 30 minut. Web nemá veřejné API, takže po jeho změně může být potřeba aktualizace.
