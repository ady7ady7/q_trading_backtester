"""Rozwiazywanie sciezek do danych rynkowych.

Duze pliki (ticki, surowe tapes) zyja w jednym wspolnym magazynie poza repo,
zeby nie dublowac ich w kazdym projekcie. Male pliki pomocnicze (news_days.csv)
i zbiory, ktorych w magazynie nie ma, zostaja lokalnie w data/.

Uzycie w kodzie pozostaje bez zmian - DataLoader i TickDataLoader same wolaja
resolve(), wiec 'data/NQ_trades_raw.csv' nadal dziala i wskazuje na magazyn.

Sciezke magazynu mozna nadpisac zmienna srodowiskowa:
    set MARKET_DATA_DIR=D:\\gdzies\\indziej
"""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()  # pozwala ustawic MARKET_DATA_DIR w .env (plik jest gitignorowany)
except ImportError:
    pass

# Magazyn danych rynkowych. Ustaw MARKET_DATA_DIR na katalog, w ktorym trzymasz
# wspolne pliki (ticki, surowe tapes) - np. w .env albo w srodowisku:
#
#     set MARKET_DATA_DIR=C:\sciezka\do\market_data        (Windows)
#     export MARKET_DATA_DIR=/sciezka/do/market_data        (Linux/macOS)
#
# Bez tej zmiennej uzywany jest lokalny katalog data/ - wtedy wszystkie pliki
# musza lezec w repo, tak jak przed wydzieleniem magazynu.
_PROJECT_ROOT = Path(__file__).resolve().parent

_env_store = os.environ.get("MARKET_DATA_DIR")
MARKET_DATA_DIR = Path(_env_store) if _env_store else _PROJECT_ROOT / "data"

# Mapowanie: nazwa pliku uzywana w kodzie -> sciezka wzgledem MARKET_DATA_DIR.
#
# Sufiksy _eobi / _cfd rozdzielaja dwa zrodla danych:
#   _eobi  dane gieldowe Databento (realny wolumen, kolumny candle_open/bid_volume/...)
#   _cfd   serie CFD Dukascopy (timestamp,open,high,low,close,volume)
#
# UWAGA: goly "NQ_M5_OHLC.csv" CELOWO nie jest mapowany na magazyn. Historycznie
# backtester uzywal pod ta nazwa serii Dukascopy (2015-10..2026-09), a w magazynie
# lezy zupelnie inny zbior EOBI (2025-09..2026-05). Plik lokalny nazywa sie teraz
# NQ_M5_OHLC_cfd.csv - stara nazwa rozwiazuje sie do niego przez _LOCAL_RENAMED.
_IN_STORE = {
    # Klucz = nazwa uzywana w kodzie (stara, bez sufiksu) ORAZ nowa z sufiksem,
    # zeby istniejacy kod dzialal bez przepisywania wszystkich wywolan.
    "NQ_trades_raw.csv":          "converted/NQ/NQ_trades_raw_eobi.csv",
    "NQ_trades_raw_eobi.csv":     "converted/NQ/NQ_trades_raw_eobi.csv",
    "NQ_M1_OHLC.csv":             "converted/NQ/NQ_M1_OHLC_eobi.csv",
    "NQ_M1_OHLC_eobi.csv":        "converted/NQ/NQ_M1_OHLC_eobi.csv",
    "NQ_M1_OHLCV.csv":            "converted/NQ/NQ_M1_OHLCV_eobi.csv",
    "NQ_M1_OHLCV_eobi.csv":       "converted/NQ/NQ_M1_OHLCV_eobi.csv",
    "NQ_M5_OHLCV.csv":            "converted/NQ/NQ_M5_OHLCV_eobi.csv",
    "NQ_M5_OHLCV_eobi.csv":       "converted/NQ/NQ_M5_OHLCV_eobi.csv",
    "NQ_M5_OHLC_eobi.csv":        "converted/NQ/NQ_M5_OHLC_eobi.csv",
    "NQ_RTH_VolumeProfile.csv":   "converted/NQ/NQ_RTH_VolumeProfile_eobi.csv",
    "NQ_RTH_VolumeProfile_eobi.csv": "converted/NQ/NQ_RTH_VolumeProfile_eobi.csv",
    "NQ_RTH_ValueArea_eobi.csv":  "converted/NQ/NQ_RTH_ValueArea_eobi.csv",
    "FDAX_trades_raw.csv":        "converted/FDAX/FDAX_trades_raw_eobi.csv",
    "FDAX_trades_raw_eobi.csv":   "converted/FDAX/FDAX_trades_raw_eobi.csv",
    "FDAX_M1_OHLC.csv":           "converted/FDAX/FDAX_M1_OHLC_eobi.csv",
    "FDAX_M1_OHLC_eobi.csv":      "converted/FDAX/FDAX_M1_OHLC_eobi.csv",
    "FDAX_M1_OHLCV.csv":          "converted/FDAX/FDAX_M1_OHLCV_eobi.csv",
    "FDAX_M1_OHLCV_eobi.csv":     "converted/FDAX/FDAX_M1_OHLCV_eobi.csv",
    "FDAX_M5_OHLC.csv":           "converted/FDAX/FDAX_M5_OHLC_eobi.csv",
    "FDAX_M5_OHLC_eobi.csv":      "converted/FDAX/FDAX_M5_OHLC_eobi.csv",
    "FDAX_M5_OHLCV.csv":          "converted/FDAX/FDAX_M5_OHLCV_eobi.csv",
    "FDAX_M5_OHLCV_eobi.csv":     "converted/FDAX/FDAX_M5_OHLCV_eobi.csv",
    "nq_trades_data.dbn.zst":     "dbn_raw_files/nq_trades_data_eobi.dbn.zst",
    "nq_trades_data_eobi.dbn.zst": "dbn_raw_files/nq_trades_data_eobi.dbn.zst",
}


# Pliki lokalne, ktore dostaly sufiks - stara nazwa nadal dziala.
_LOCAL_RENAMED = {
    "NQ_M5_OHLC.csv": "NQ_M5_OHLC_cfd.csv",
    "NQ_session_ticks.csv": "NQ_session_ticks_eobi.csv",
    "lightcmdusd_m5_2018-12-18_to_2026-09-05.csv": "lightcmdusd_m5_2018-12-18_to_2026-09-05_cfd.csv",
    "usa500idxusd_m5_2018-12-18_to_2026-09-05.csv": "usa500idxusd_m5_2018-12-18_to_2026-09-05_cfd.csv",
    "ustbondtrusd_m5_2018-12-18_to_2026-09-05.csv": "ustbondtrusd_m5_2018-12-18_to_2026-09-05_cfd.csv",
    "xauusd_m5_2018-12-18_to_2026-09-05.csv": "xauusd_m5_2018-12-18_to_2026-09-05_cfd.csv",
}


def resolve(file_path) -> str:
    """Zwraca faktyczna sciezke do pliku danych.

    Kolejnosc:
      1. sciezka absolutna albo plik istnieje lokalnie -> bez zmian
      2. nazwa jest w mapowaniu i plik lezy w magazynie -> sciezka do magazynu
      3. w przeciwnym razie -> bez zmian (pandas zglosi czytelny blad)
    """
    p = Path(file_path)

    if p.is_absolute():
        return str(p)

    # Lokalny plik wygrywa - pozwala trzymac wlasna wersje obok magazynu.
    local = _PROJECT_ROOT / p
    if local.exists():
        return str(local)

    # Plik lokalny dostal sufiks _eobi/_cfd - stara nazwa nadal dziala.
    renamed = _LOCAL_RENAMED.get(p.name)
    if renamed:
        local_renamed = local.with_name(renamed)
        if local_renamed.exists():
            return str(local_renamed)

    rel = _IN_STORE.get(p.name)
    if rel:
        candidate = MARKET_DATA_DIR / rel
        if candidate.exists():
            return str(candidate)

    return str(file_path)


def store_status() -> str:
    """Krotki raport - czy magazyn jest widoczny i ktorych plikow brakuje."""
    lines = [f"MARKET_DATA_DIR = {MARKET_DATA_DIR}"]
    if not MARKET_DATA_DIR.exists():
        lines.append("  !! magazyn NIEDOSTEPNY (zly dysk / zla sciezka?)")
        return "\n".join(lines)
    missing = [n for n, r in _IN_STORE.items() if not (MARKET_DATA_DIR / r).exists()]
    lines.append(f"  plikow zmapowanych: {len(_IN_STORE)}, brakuje: {len(missing)}")
    for n in missing:
        lines.append(f"    BRAK: {n}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(store_status())
    print()
    for name in ("NQ_trades_raw.csv", "data/NQ_trades_raw.csv", "data/NQ_M5_OHLC.csv",
                 "data/news_days.csv", "nq_trades_data.dbn.zst"):
        print(f"  {name:28s} -> {resolve(name)}")
