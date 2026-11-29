"""
Limity serveru a čištění jmen (SPECIFIKACE §4.2 a §6, oddíl Limity).

Neviditelné znaky jsou v testech zapsané jako `\\u…`, aby byly v kódu vidět.
"""

import pytest

from tests.pomocne import klient, zaloz_hru


def soubory_mistnosti(slozka):
    return set((slozka / "data" / "mistnosti").iterdir())


def jmena_v_mistnosti(c, kod):
    return [h["jmeno"] for h in c.app.state.uloziste.mistnosti[kod].hraci]


# ------------------------------------------------------------- čištění jmen

@pytest.mark.parametrize("jmeno", [
    "​",
    "﻿­⁠",
    "\x00\x07\x7f\x9f",
    "‮‎‍",
    "​ ​",
    " ​\t\x00 ",
], ids=["nulova_sirka", "formatovaci", "ridici", "smer_textu",
        "mezera_mezi_neviditelnymi", "smes_s_mezerami"])
def test_jmeno_jen_z_neviditelnych_znaku_se_odmitne(slozka, jmeno):
    c = klient(slozka)
    kod, _ = zaloz_hru(c, ["A"])
    mistnosti = c.app.state.uloziste.mistnosti
    soubory_pred = soubory_mistnosti(slozka)

    for cesta in ("/api/mistnosti", f"/api/mistnosti/{kod}/pripojit"):
        odpoved = c.post(cesta, json={"jmeno": jmeno})
        assert odpoved.status_code == 400, cesta
        assert odpoved.json() == {"detail": "Zadej jméno."}, cesta
    assert set(mistnosti) == {kod}, "v paměti přibyla místnost"
    assert soubory_mistnosti(slozka) == soubory_pred, "přibyl soubor"
    assert jmena_v_mistnosti(c, kod) == ["A"]


@pytest.mark.parametrize("zadane, ulozene", [
    ("Ja\x00na", "Jana"),
    ("Ja\x07\x7fna", "Jana"),
    ("Ja​na", "Jana"),
    ("‮Jana﻿", "Jana"),
    ("Jana\tNová", "Jana Nová"),
    ("Jana\nNová", "Jana Nová"),
    ("​ Jana ​", "Jana"),
    ("Jana ​ Nová", "Jana Nová"),
    ("a" * 19 + "​", "a" * 19),
], ids=["nulovy_znak", "ridici_uprostred", "nulova_sirka", "na_krajich",
        "tabulator_oddeluje", "novy_radek_oddeluje", "mezery_na_krajich",
        "dvojita_mezera", "dvacet_znaku"])
def test_z_jmena_se_smazou_neviditelne_znaky(slozka, zadane, ulozene):
    c = klient(slozka)

    zalozeni = c.post("/api/mistnosti", json={"jmeno": zadane})
    assert zalozeni.status_code == 200
    kod = zalozeni.json()["kod"]
    assert jmena_v_mistnosti(c, kod) == [ulozene]

    jina, _ = zaloz_hru(c, ["B"])
    assert c.post(f"/api/mistnosti/{jina}/pripojit",
                  json={"jmeno": zadane}).status_code == 200
    assert jmena_v_mistnosti(c, jina) == ["B", ulozene]


def test_neviditelny_znak_neobejde_kontrolu_stejneho_jmena(slozka):
    c = klient(slozka)
    kod, _ = zaloz_hru(c, ["Jana"])

    odpoved = c.post(f"/api/mistnosti/{kod}/pripojit",
                     json={"jmeno": "Ja​na"})

    assert odpoved.status_code == 409
    assert jmena_v_mistnosti(c, kod) == ["Jana"]
