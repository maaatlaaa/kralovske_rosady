"""Pomocné funkce sdílené mezi testy."""

from fastapi.testclient import TestClient

from rosady.engine import TAH, VOLBA, VYHODNOCENI
from rosady.server import vytvor_aplikaci


def nahodny_krok(hra, rng):
    """Udělá v rozehrané hře jeden náhodný platný krok přes veřejné API enginu.

    Podle fáze vyloží kartu, rozhodne volbu, nebo za všechny potvrdí
    vyhodnocení kola.
    """
    if hra.faze == TAH:
        otevrene = [s for s in range(hra.pocet) if not hra.uzavrene[s]]
        hra.vyloz(hra.na_tahu, rng.randrange(3), rng.choice(otevrene))
    elif hra.faze == VOLBA:
        hrac = hra.volba["hrac"]
        if hra.volba["typ"] == "prevlek":
            hra.prevlek(hrac, rng.choice([None, 0, 1, 2]))
        else:
            jine = [s for s in range(hra.pocet) if s != hra.volba["sloupec"]]
            hra.zradce(hrac, rng.choice(jine + [None]))
    elif hra.faze == VYHODNOCENI:
        for hrac in range(hra.pocet):
            hra.pokracovat(hrac)


def klient(slozka):
    """Nová aplikace nad daty ve složce `slozka` a testovací klient k ní."""
    return TestClient(vytvor_aplikaci(data_dir=slozka / "data",
                                      obrazky_dir=slozka / "obrazky",
                                      priprav_obrazky=False))


def aplikace_bez_obrazku():
    """Továrna pro skutečný uvicorn v testu; složky bere z proměnných prostředí.

    Příprava obrázků trvá desítky sekund a s logováním nesouvisí.
    """
    return vytvor_aplikaci(priprav_obrazky=False)


def zaloz_hru(c, jmena):
    """Založí místnost, připojí ostatní hráče a vrátí kód a tokeny."""
    odpoved = c.post("/api/mistnosti", json={"jmeno": jmena[0]}).json()
    kod, tokeny = odpoved["kod"], [odpoved["token"]]
    for jmeno in jmena[1:]:
        tokeny.append(c.post(f"/api/mistnosti/{kod}/pripojit",
                             json={"jmeno": jmeno}).json()["token"])
    return kod, tokeny


def posledni_stav(ws):
    """Přečte další zprávu ze spojení, musí to být stav, a vrátí ho."""
    zprava = ws.receive_json()
    assert zprava["typ"] == "stav", zprava
    return zprava["stav"]
