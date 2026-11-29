"""Pomocné funkce sdílené mezi testy."""

from rosady.engine import TAH, VOLBA, VYHODNOCENI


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
