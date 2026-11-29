"""
Limity serveru a čištění jmen (SPECIFIKACE §4.2 a §6, oddíl Limity).

Neviditelné znaky jsou v testech zapsané jako `\\u…`, aby byly v kódu vidět.
"""

import json

import pytest

from rosady.server import MAX_BAJTU_ZPRAVY
from tests.pomocne import klient, posledni_stav, zaloz_hru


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


# ------------------------------------------------------ velikost zprávy WS

TAH = {"akce": "vyloz", "karta": 0, "sloupec": 1}


def tah_o_velikosti(bajtu, vypln="x"):
    """Platný tah doplněný nepoužitým polem na přesný počet bajtů v UTF-8."""
    prazdny = json.dumps({**TAH, "vypln": ""}, ensure_ascii=False)
    chybi = bajtu - len(prazdny.encode("utf-8"))
    pocet, zbytek = divmod(chybi, len(vypln.encode("utf-8")))
    text = json.dumps({**TAH, "vypln": vypln * pocet + "x" * zbytek},
                      ensure_ascii=False)
    assert len(text.encode("utf-8")) == bajtu
    return text


def spust_hru(ws):
    posledni_stav(ws)
    ws.send_json({"akce": "start"})
    return posledni_stav(ws)


@pytest.mark.parametrize("zprava", [
    tah_o_velikosti(MAX_BAJTU_ZPRAVY + 1),
    # méně znaků než limit, ale víc bajtů
    tah_o_velikosti(MAX_BAJTU_ZPRAVY + 1, vypln="č"),
    tah_o_velikosti(1_000_000),
    b"x" * (MAX_BAJTU_ZPRAVY + 1),
], ids=["o_bajt_delsi", "diakritika", "megabajt", "binarni"])
def test_dlouha_zprava_se_odmitne_a_dalsi_tah_projde(slozka, zprava):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        spust_hru(ws)
        pred = c.app.state.uloziste.mistnosti[kod].do_slovniku()

        if isinstance(zprava, bytes):
            ws.send_bytes(zprava)
        else:
            ws.send_text(zprava)

        assert ws.receive_json() == {"typ": "chyba",
                                     "zprava": "Neplatná akce."}
        assert c.app.state.uloziste.mistnosti[kod].do_slovniku() == pred
        # spojení zůstalo a platný tah projde
        ws.send_json(TAH)
        stav = posledni_stav(ws)
        assert stav["hra"]["sloupce"][1][0]["hrac"] == 0


@pytest.mark.parametrize("vypln", ["x", "č"], ids=["ascii", "diakritika"])
def test_zprava_dlouha_presne_jako_limit_projde(slozka, vypln):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        spust_hru(ws)
        ws.send_text(tah_o_velikosti(MAX_BAJTU_ZPRAVY, vypln))
        stav = posledni_stav(ws)
        assert stav["hra"]["sloupce"][1][0]["hrac"] == 0
