"""
Limity serveru a čištění jmen (SPECIFIKACE §4.2 a §6, oddíl Limity).

Neviditelné a řídicí znaky jsou v testech zapsané escape sekvencemi
(`\\u…`, `\\x…`, `\\t`, `\\n`), aby byly v kódu vidět.
"""

import json
import logging
import time

import pytest
from fastapi import WebSocketDisconnect

from rosady.mistnosti import MAX_STARI_MISTNOSTI
from rosady.server import MAX_BAJTU_ZPRAVY
from rosady.uloziste import MAX_MISTNOSTI
from tests.pomocne import klient, posledni_stav, zaloz_hru


def soubory_mistnosti(slozka):
    return set((slozka / "data" / "mistnosti").iterdir())


def jmena_v_mistnosti(c, kod):
    return [h["jmeno"] for h in c.app.state.uloziste.mistnosti[kod].hraci]


# ------------------------------------------------------------- čištění jmen

@pytest.mark.parametrize("jmeno", [
    "\u200b",
    "\ufeff\u00ad\u2060",
    "\x00\x07\x7f\x9f",
    "\u202e\u200e\u200d",
    "\u200b \u200b",
    " \u200b\t\x00 ",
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
    ("Ja\u200bna", "Jana"),
    ("\u202eJana\ufeff", "Jana"),
    ("Jana\tNová", "Jana Nová"),
    ("Jana\nNová", "Jana Nová"),
    ("\u200b Jana \u200b", "Jana"),
    ("Jana \u200b Nová", "Jana Nová"),
    ("a" * 19 + "\u200b", "a" * 19),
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
                     json={"jmeno": "Ja\u200bna"})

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


# ------------------------------------------------------------ počet místností

PLNY_SERVER = {"detail": "Na serveru je moc rozehraných her, zkus to později."}


def zapln_server(c):
    """Založí tolik místností, kolik server dovolí; vrátí jejich kódy a tokeny."""
    return [zaloz_hru(c, [f"Hráč {i}"]) for i in range(MAX_MISTNOSTI)]


def zestarni(c, kod, stari):
    """Posune čas poslední změny místnosti na `stari` sekund zpět."""
    mistnost = c.app.state.uloziste.mistnosti[kod]
    mistnost.zmeneno = time.time() - stari


def zaloz(c):
    return c.post("/api/mistnosti", json={"jmeno": "Další"})


def test_limity_maji_hodnoty_ze_specifikace():
    assert (MAX_BAJTU_ZPRAVY, MAX_MISTNOSTI) == (4096, 50)


def test_mistnost_nad_limit_se_nezalozi(slozka):
    c = klient(slozka)
    hry = zapln_server(c)
    mistnosti = c.app.state.uloziste.mistnosti
    assert len(mistnosti) == MAX_MISTNOSTI
    kody_pred = set(mistnosti)
    soubory_pred = soubory_mistnosti(slozka)

    odpoved = zaloz(c)

    assert odpoved.status_code == 503
    assert odpoved.json() == PLNY_SERVER
    assert set(mistnosti) == kody_pred, "v paměti přibyla místnost"
    assert soubory_mistnosti(slozka) == soubory_pred, "přibyl soubor"
    # limit se týká jen zakládání, do hotové místnosti se dá připojit
    kod = hry[0][0]
    assert c.post(f"/api/mistnosti/{kod}/pripojit",
                  json={"jmeno": "Host"}).status_code == 200


def test_neplatne_jmeno_ma_na_plnem_serveru_prednost(slozka):
    c = klient(slozka)
    zapln_server(c)

    odpoved = c.post("/api/mistnosti", json={"jmeno": "\u200b"})

    assert odpoved.status_code == 400
    assert odpoved.json() == {"detail": "Zadej jméno."}


def test_limit_plati_i_po_restartu(slozka):
    zapln_server(klient(slozka))

    assert zaloz(klient(slozka)).status_code == 503


def test_stara_mistnost_uvolni_misto(slozka, caplog):
    c = klient(slozka)
    hry = zapln_server(c)
    mistnosti = c.app.state.uloziste.mistnosti
    stara, token = hry[7]
    # minuta rezervy, ať test nezávisí na rychlosti
    zestarni(c, stara, MAX_STARI_MISTNOSTI + 60)
    ostatni = set(mistnosti) - {stara}
    caplog.clear()

    odpoved = zaloz(c)

    assert odpoved.status_code == 200
    nova = odpoved.json()["kod"]
    assert set(mistnosti) == ostatni | {nova}
    assert {s.stem for s in soubory_mistnosti(slozka)} == set(mistnosti)
    assert [z.getMessage() for z in caplog.records if z.name == "rosady"] == [
        f"místnost {stara}: smazána po 14 dnech beze změny",
        f"místnost {nova}: založena",
    ]
    assert all(z.levelno == logging.INFO for z in caplog.records
               if z.name == "rosady")
    # nový kód se mohl náhodou shodovat se smazaným, token ale neplatí nikdy
    with c.websocket_connect(f"/ws/{stara}?token={token[0]}") as ws:
        assert ws.receive_json()["typ"] == "neplatne"
    assert zaloz(c).status_code == 503


def test_mistnost_mladsi_14_dni_misto_neuvolni(slozka):
    c = klient(slozka)
    hry = zapln_server(c)
    for kod, _ in hry:
        zestarni(c, kod, MAX_STARI_MISTNOSTI - 60)

    assert zaloz(c).status_code == 503
    assert set(c.app.state.uloziste.mistnosti) == {kod for kod, _ in hry}


def test_stara_kopie_souboru_pri_startu_nesmaze_platnou_mistnost(slozka):
    c = klient(slozka)
    kod, _ = zaloz_hru(c, ["A"])
    platny = slozka / "data" / "mistnosti" / f"{kod}.json"
    data = json.loads(platny.read_text("utf-8"))
    data["zmeneno"] = time.time() - MAX_STARI_MISTNOSTI - 60
    kopie = platny.with_name(f"{kod}-kopie.json")
    kopie.write_text(json.dumps(data, ensure_ascii=False), "utf-8")

    c2 = klient(slozka)

    assert set(c2.app.state.uloziste.mistnosti) == {kod}
    assert soubory_mistnosti(slozka) == {platny}


def test_opustena_mistnost_uvolni_misto(slozka):
    c = klient(slozka)
    kod, tokeny = zapln_server(c)[0]
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "opustit"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()

    assert zaloz(c).status_code == 200


@pytest.mark.parametrize("akce", ["start", "opustit"])
def test_akce_ve_smazane_mistnosti_ji_neobnovi(slozka, akce):
    c = klient(slozka)
    stara, tokeny = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{stara}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        zestarni(c, stara, MAX_STARI_MISTNOSTI + 60)
        nova = zaloz(c).json()["kod"]

        ws.send_json({"akce": akce})

        assert ws.receive_json() == {
            "typ": "neplatne",
            "zprava": "Do této hry nepatříš nebo už neexistuje."}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert set(c.app.state.uloziste.mistnosti) == {nova}
    assert {s.stem for s in soubory_mistnosti(slozka)} == {nova}
