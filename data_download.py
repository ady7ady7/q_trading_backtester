import os
from pathlib import Path

import databento as db
from dotenv import load_dotenv

from data_paths import MARKET_DATA_DIR

load_dotenv()

# Dane z Databento to EOBI (order book giełdowy, realny wolumen) - stad sufiks
# _eobi w nazwie pliku, zeby nie pomylic ich z seriami CFD (_cfd) z Dukascopy.
#
# Zapisujemy od razu do wspolnego magazynu, nie do katalogu projektu - inaczej
# plik wielkosci kilkuset MB ladowal w repo i trzeba go bylo przenosic recznie.
OUTPUT_DIR = MARKET_DATA_DIR / "dbn_raw_files"
OUTPUT_FILE = OUTPUT_DIR / "nq_trades_data_eobi.dbn.zst"

client = db.Historical(os.environ["DATABENTO_API_KEY"])

# To zapytanie TYLKO wycenia, nie pobiera i nie zabiera kredytów
cost = client.metadata.get_cost(
    dataset="GLBX.MDP3",
    symbols="NQ.c.0",
    schema="trades",
    stype_in="continuous",
    start="2025-09-15",
    end="2026-05-04"
)

print(f"Szacowany koszt: {cost} USD")




# Konfiguracja zapytania
dataset = "GLBX.MDP3"
symbol = "NQ.c.0"
start_date = "2025-09-15"  # Zmień na swój zakres
end_date = "2026-05-04"    # Zrób mniejszy krok na próbę

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

if OUTPUT_FILE.exists():
    raise SystemExit(
        f"Plik juz istnieje: {OUTPUT_FILE}\n"
        "Usun go recznie albo zmien OUTPUT_FILE, zeby nie nadpisac pobranych danych."
    )

print(f"Pobieranie danych do: {OUTPUT_FILE}")

# Metoda pobierania bezpośrednio do pliku
client.timeseries.get_range(
    dataset=dataset,
    symbols=symbol,
    schema="trades",
    stype_in="continuous", # Kluczowe dla NQ.c.0
    start=start_date,
    end=end_date,
    path=str(OUTPUT_FILE),  # Zapisze skompresowany plik prosto do magazynu
)

print(f"Gotowe! Zapisano: {OUTPUT_FILE}")
