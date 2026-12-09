import copy
import hashlib
import json
import logging
import random
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import WebSocketDisconnect

from rosady.engine import KONEC, POCET_KOL, Hra
from rosady import mistnosti as modul_mistnosti
from rosady.mistnosti import MAX_STARI_MISTNOSTI, ODPOJENI_ZAKLADATELE
from tests.pomocne import klient, nahodny_krok, posledni_stav, zaloz_hru


def posli(c, kod, token, zprava):
    """Připojí hráče, pošle jednu akci a vrátí první odpověď serveru na ni."""
    with c.websocket_connect(f"/ws/{kod}?token={token}") as ws:
        posledni_stav(ws)
        ws.send_json(zprava)
        return ws.receive_json()


def proved_akci(c, kod, token, zprava):
    """Pošle akci, která musí projít, a vrátí nový stav z pohledu hráče."""
    odpoved = posli(c, kod, token, zprava)
    assert odpoved["typ"] == "stav", (zprava, odpoved)
    return odpoved["stav"]


def snimek_mistnosti(c, slozka, kod):
    """Stav místnosti v paměti i na disku, k porovnání před akcí a po ní."""
    mistnost = c.app.state.uloziste.mistnosti[kod]
    soubor = slozka / "data" / "mistnosti" / f"{kod}.json"
    return copy.deepcopy(mistnost.do_slovniku()), soubor.read_bytes()


def odmitni(c, slozka, kod, token, zprava, text):
    """Pošle akci, která se musí odmítnout, a ověří, že se nic nezměnilo."""
    pred = snimek_mistnosti(c, slozka, kod)
    odpoved = posli(c, kod, token, zprava)
    assert odpoved == {"typ": "chyba", "zprava": text}, zprava
    assert snimek_mistnosti(c, slozka, kod) == pred, (
        f"odmítnutá akce změnila stav: {zprava}")


def spustena_hra(c, jmena):
    """Založí a spustí hru; všem dá do ruky karty, které po otočení nic nedělají."""
    kod, tokeny = zaloz_hru(c, jmena)
    proved_akci(c, kod, tokeny[0], {"akce": "start"})
    hra = c.app.state.uloziste.mistnosti[kod].hra
    for hrac in hra.hraci:
        hrac["ruka"] = ["Král"] * 3
    return kod, tokeny, hra


def test_lobby_a_start(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["Matouš", "Šárinka"])

    duplicitni = c.post(f"/api/mistnosti/{kod}/pripojit", json={"jmeno": "matouš"})
    assert duplicitni.status_code == 409
    assert c.post("/api/mistnosti/XXXX/pripojit",
                  json={"jmeno": "a"}).status_code == 404

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        stav = posledni_stav(ws)
        assert stav["ja"] == 1 and stav["hra"] is None
        ws.send_json({"akce": "start"})
        assert ws.receive_json()["typ"] == "chyba"

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "start"})
        stav = posledni_stav(ws)
        assert stav["hra"]["faze"] == "tah"
        assert len(stav["hra"]["ruka"]) == 3

    assert c.post(f"/api/mistnosti/{kod}/pripojit",
                  json={"jmeno": "Nikola"}).status_code == 409


@pytest.mark.parametrize("jmeno", ["   ", "\t\n"],
                         ids=["mezery", "tabulator_a_novy_radek"])
def test_zalozeni_s_neplatnym_jmenem_nevytvori_mistnost(slozka, jmeno):
    c = klient(slozka)
    zaloz_hru(c, ["A"])
    mistnosti = c.app.state.uloziste.mistnosti
    slozka_mistnosti = slozka / "data" / "mistnosti"
    kody_pred = set(mistnosti)
    soubory_pred = set(slozka_mistnosti.iterdir())

    odmitnuto = c.post("/api/mistnosti", json={"jmeno": jmeno})
    assert odmitnuto.status_code == 400
    assert odmitnuto.json() == {"detail": "Zadej jméno."}
    assert set(mistnosti) == kody_pred, "v paměti přibyla místnost"
    assert set(slozka_mistnosti.iterdir()) == soubory_pred, "přibyl soubor"

    # platne zalozeni po odmitnutem dal funguje
    prijato = c.post("/api/mistnosti", json={"jmeno": "  Nové   jméno "})
    assert prijato.status_code == 200
    kod = prijato.json()["kod"]
    assert set(mistnosti) == kody_pred | {kod}
    assert (slozka_mistnosti / f"{kod}.json").is_file()
    with c.websocket_connect(f"/ws/{kod}?token={prijato.json()['token']}") as ws:
        stav = posledni_stav(ws)
        assert stav["zakladatel"]
        assert [h["jmeno"] for h in stav["hraci"]] == ["Nové jméno"]


def test_cizi_token_neprojde(slozka):
    c = klient(slozka)
    kod, _ = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token=spatny") as ws:
        assert ws.receive_json()["typ"] == "neplatne"


@pytest.mark.parametrize("token", ["č", "🂡"], ids=["diakritika", "emoji"])
def test_token_mimo_ascii_dopadne_jako_cizi(slozka, token):
    c = klient(slozka)
    kod, _ = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token=spatny") as ws:
        odpoved_cizimu = ws.receive_json()
    with c.websocket_connect(f"/ws/{kod}?token={token}") as ws:
        odpoved = ws.receive_json()
        assert odpoved["typ"] == "neplatne"
        assert odpoved == odpoved_cizimu
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_tah_a_ulozeni_po_restartu(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "start"})
        posledni_stav(ws)
        ws.send_json({"akce": "vyloz", "karta": 0, "sloupec": 1})
        stav = posledni_stav(ws)
        assert stav["hra"]["sloupce"][1][0]["hrac"] == 0
        ws.send_json({"akce": "vyloz", "karta": 0, "sloupec": 1})
        assert ws.receive_json()["typ"] == "chyba"
        ws.send_json({"akce": "nesmysl"})
        assert ws.receive_json()["typ"] == "chyba"

    # novy server nad stejnymi daty
    c2 = klient(slozka)
    with c2.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        stav = posledni_stav(ws)
        assert stav["hra"]["na_tahu"] == 1
        pole = stav["hra"]["sloupce"][1][0]
        assert pole["hrac"] == 0 and pole["karta"] is None


@pytest.mark.parametrize("data", [
    "[]",
    '"x"',
    "5",
    "null",
    '{"akce": "vyloz", "karta": "a"}',
    '{"akce": "vyloz", "karta": Infinity, "sloupec": 0}',
    "[" * 100_000,
    # vnoření, které se ještě vejde do limitu délky zprávy
    "[" * 4096,
    "tohle neni json",
    "",
    b'{"akce": "start"}',
], ids=["pole", "retezec", "cislo", "null", "spatna_karta", "nekonecno",
        "hluboke_vnoreni", "vnoreni_do_limitu", "nevalidni_json",
        "prazdny_text", "binarni"])
def test_neplatna_zprava_neshodi_spojeni(slozka, data):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "start"})
        posledni_stav(ws)
        if isinstance(data, bytes):
            ws.send_bytes(data)
        else:
            ws.send_text(data)
        assert ws.receive_json() == {"typ": "chyba",
                                     "zprava": "Neplatná akce."}
        # spojeni funguje dal a platny tah projde
        ws.send_json({"akce": "vyloz", "karta": 0, "sloupec": 1})
        stav = posledni_stav(ws)
        assert stav["hra"]["sloupce"][1][0]["hrac"] == 0


def test_opusteni_lobby(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "opustit"})
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        stav = posledni_stav(ws)
        assert stav["ja"] == 0 and stav["zakladatel"]
        assert [h["jmeno"] for h in stav["hraci"]] == ["B"]
        ws.send_json({"akce": "opustit"})
    assert kod not in c.app.state.uloziste.mistnosti


# ------------------------------------------------ autorizace (SPECIFIKACE §4.3)

def test_start_od_nezakladatele_se_odmitne(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])

    odmitni(c, slozka, kod, tokeny[1], {"akce": "start"},
            "Hru může spustit jen ten, kdo ji založil.")
    assert c.app.state.uloziste.mistnosti[kod].hra is None

    stav = proved_akci(c, kod, tokeny[0], {"akce": "start"})
    assert stav["hra"]["faze"] == "tah"


def test_hrac_mimo_tah_nevylozi(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    tah = {"akce": "vyloz", "karta": 0, "sloupec": 0}

    odmitni(c, slozka, kod, tokeny[1], tah, "Nejsi na tahu.")
    # server pozná hráče jen podle tokenu, podstrčený index nic nezmění
    odmitni(c, slozka, kod, tokeny[1], {**tah, "hrac": 0}, "Nejsi na tahu.")

    assert proved_akci(c, kod, tokeny[0], tah)["hra"]["na_tahu"] == 1
    # ani zakladatel netáhne mimo pořadí nebo za jiného
    odmitni(c, slozka, kod, tokeny[0], tah, "Nejsi na tahu.")
    odmitni(c, slozka, kod, tokeny[0], {**tah, "hrac": 1}, "Nejsi na tahu.")

    assert proved_akci(c, kod, tokeny[1], tah)["hra"]["na_tahu"] == 0


@pytest.mark.parametrize("typ, nazev_karty, pole, hodnota", [
    ("prevlek", "Převlek", "karta", 0),
    ("zradce", "Zrádce", "sloupec", 1),
], ids=["prevlek", "zradce"])
def test_cizi_volbu_nikdo_jiny_nerozhodne(slozka, typ, nazev_karty, pole,
                                          hodnota):
    c = klient(slozka)
    # vlastníkem volby je hráč 1, cizí je tak i zakladatel
    kod, tokeny, hra = spustena_hra(c, ["A", "B", "C"])
    vlastnik = 1
    hra.hraci[vlastnik]["ruka"][0] = nazev_karty
    # hráč 1 vyloží kartu s volbou do sloupce 0, hráč 2 ji vyložením na ni otočí
    for hrac, sloupec in enumerate([2, 0, 0]):
        proved_akci(c, kod, tokeny[hrac],
                    {"akce": "vyloz", "karta": 0, "sloupec": sloupec})
    assert hra.faze == "volba"
    assert (hra.volba["typ"], hra.volba["hrac"]) == (typ, vlastnik)

    for cizi in (0, 2):
        for volba in (hodnota, None):  # rozhodnutí i „nic nedělat“
            zprava = {"akce": typ, pole: volba}
            odmitni(c, slozka, kod, tokeny[cizi], zprava,
                    "Teď nerozhoduješ ty.")
            odmitni(c, slozka, kod, tokeny[cizi],
                    {**zprava, "hrac": vlastnik}, "Teď nerozhoduješ ty.")

    stav = proved_akci(c, kod, tokeny[vlastnik], {"akce": typ, pole: hodnota})
    assert stav["hra"]["faze"] == "tah"
    assert stav["hra"]["volba"] is None


def test_pokracovat_za_vsechny_od_nezakladatele_se_odmitne(slozka):
    c = klient(slozka)
    kod, tokeny, hra = spustena_hra(c, ["A", "B", "C"])
    # každý sloupec potřebuje jednu kartu, takže kolo skončí po třech tazích
    hra.hlavicka = [{"kategorie": "Hudba", "hodnota": 1} for _ in range(3)]
    for hrac in range(3):
        proved_akci(c, kod, tokeny[hrac],
                    {"akce": "vyloz", "karta": 0, "sloupec": hrac})
    assert hra.faze == "vyhodnoceni"
    za_vsechny = {"akce": "pokracovat", "za_vsechny": True}
    odmitnuti = "Za všechny může pokračovat jen zakladatel."

    for cizi in (1, 2):
        odmitni(c, slozka, kod, tokeny[cizi], za_vsechny, odmitnuti)

    # za sebe nezakladatel pokračovat smí, za všechny ani potom ne
    stav = proved_akci(c, kod, tokeny[1], {"akce": "pokracovat"})
    assert stav["hra"]["potvrdili"] == [1]
    odmitni(c, slozka, kod, tokeny[1], za_vsechny, odmitnuti)

    stav = proved_akci(c, kod, tokeny[0], za_vsechny)
    assert (stav["hra"]["faze"], stav["hra"]["kolo"]) == ("tah", 1)


# ------------------------------------------------- escapování (SPECIFIKACE §5)

# jména s HTML, která se vejdou do limitu 20 znaků
JMENA_S_HTML = ["<script>a()</script>", '"><img onerror=1>']


# ------------------------------------- role zakladatele (SPECIFIKACE §4.3, KR-019)

def test_predani_role_ve_hre(slozka):
    c = klient(slozka)
    kod, tokeny, hra = spustena_hra(c, ["A", "B", "C"])

    stav = proved_akci(c, kod, tokeny[0], {"akce": "predat", "hrac": 2})

    assert stav["zakladatel_index"] == 2 and not stav["zakladatel"]
    assert stav["hra"]["zaznamy"][-1] == \
        "A předal(a) roli zakladatele hráči C."
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[2]}") as ws:
        stav = posledni_stav(ws)
    assert stav["zakladatel"] and stav["zakladatel_index"] == 2
    ulozeno = json.loads(soubor_mistnosti(slozka, kod).read_text("utf-8"))
    assert ulozeno["zakladatel"] == 2
    # oprávnění zakladatele má teď C, ne A; kolo skončí po třech tazích
    hra.hlavicka = [{"kategorie": "Hudba", "hodnota": 1} for _ in range(3)]
    for hrac in range(3):
        proved_akci(c, kod, tokeny[hrac],
                    {"akce": "vyloz", "karta": 0, "sloupec": hrac})
    assert hra.faze == "vyhodnoceni"
    odmitni(c, slozka, kod, tokeny[0],
            {"akce": "pokracovat", "za_vsechny": True},
            "Za všechny může pokračovat jen zakladatel.")
    stav = proved_akci(c, kod, tokeny[2],
                       {"akce": "pokracovat", "za_vsechny": True})
    assert (stav["hra"]["faze"], stav["hra"]["kolo"]) == ("tah", 1)


def test_predani_role_v_lobby_a_start(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])

    proved_akci(c, kod, tokeny[0], {"akce": "predat", "hrac": 1})

    odmitni(c, slozka, kod, tokeny[0], {"akce": "start"},
            "Hru může spustit jen ten, kdo ji založil.")
    stav = proved_akci(c, kod, tokeny[1], {"akce": "start"})
    # první kolo začíná zakladatel: B je teď první v pořadí
    assert [h["jmeno"] for h in stav["hra"]["hraci"]] == ["B", "A"]
    assert stav["ja"] == 0 and stav["zakladatel"]
    assert stav["hra"]["na_tahu"] == 0


@pytest.mark.parametrize("token, zprava, text", [
    (1, {"akce": "predat", "hrac": 2}, "Roli může předat jen zakladatel."),
    (1, {"akce": "predat", "hrac": 1}, "Roli může předat jen zakladatel."),
    (0, {"akce": "predat", "hrac": 0}, "Zakladatel už jsi ty."),
    (0, {"akce": "predat", "hrac": 7}, "Takový hráč ve hře není."),
], ids=["cizi_hraci", "sobe", "zakladatel_sobe", "neexistujici"])
def test_neplatne_predani_se_odmitne(slozka, token, zprava, text):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B", "C"])

    odmitni(c, slozka, kod, tokeny[token], zprava, text)


def test_predani_bez_hrace_je_neplatna_akce(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])

    odmitni(c, slozka, kod, tokeny[0], {"akce": "predat"}, "Neplatná akce.")


def test_prevzeti_po_limitu_odpojeni(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    mistnost = c.app.state.uloziste.mistnosti[kod]
    # čas se předá: zakladatel je bez spojení déle než limit
    mistnost.zakladatel_bez_spojeni_od = (
        time.time() - ODPOJENI_ZAKLADATELE - 5)

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        stav = posledni_stav(ws)
        assert stav["lze_prevzit"] and not stav["zakladatel"]
        ws.send_json({"akce": "prevzit"})
        stav = posledni_stav(ws)

    assert stav["zakladatel"] and stav["zakladatel_index"] == 1
    assert not stav["lze_prevzit"]
    assert stav["hra"]["zaznamy"][-1] == "B převzal(a) roli zakladatele."
    # původní zakladatel po návratu roli nemá a převzít ji hned zpátky nejde
    odmitni(c, slozka, kod, tokeny[0], {"akce": "prevzit"},
            "Zakladatel tu byl nedávno, roli zatím převzít nejde.")


def test_prevzeti_pred_limitem_se_odmitne(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    mistnost = c.app.state.uloziste.mistnosti[kod]
    mistnost.zakladatel_bez_spojeni_od = (
        time.time() - ODPOJENI_ZAKLADATELE + 60)

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        assert not posledni_stav(ws)["lze_prevzit"]
    odmitni(c, slozka, kod, tokeny[1], {"akce": "prevzit"},
            "Zakladatel tu byl nedávno, roli zatím převzít nejde.")


def test_pripojeny_zakladatel_roli_neda(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    mistnost = c.app.state.uloziste.mistnosti[kod]

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        mistnost.zakladatel_bez_spojeni_od = time.time() - 10_000
        with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws_b:
            posledni_stav(ws)
            assert not posledni_stav(ws_b)["lze_prevzit"]
            ws_b.send_json({"akce": "prevzit"})
            assert ws_b.receive_json() == {
                "typ": "chyba",
                "zprava": "Zakladatel tu byl nedávno, roli zatím převzít nejde."}
    assert mistnost.zakladatel == 0


def test_po_restartu_se_odpojeni_pocita_od_startu(slozka, monkeypatch):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    start = time.time()
    c2 = klient(slozka)
    mistnost = c2.app.state.uloziste.mistnosti[kod]

    assert mistnost.zakladatel_bez_spojeni_od >= start
    monkeypatch.setattr(time, "time",
                        lambda: start + ODPOJENI_ZAKLADATELE + 30)
    stav = proved_akci(c2, kod, tokeny[1], {"akce": "prevzit"})
    assert stav["zakladatel"]


def test_po_limitu_dostanou_hraci_stav_sami(slozka, monkeypatch):
    """Tlačítko Převzít se objeví i bez další akce: server pošle nový stav."""
    monkeypatch.setattr(modul_mistnosti, "ODPOJENI_ZAKLADATELE", 0)
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        posledni_stav(ws)
        # naplánované rozeslání přijde zhruba za sekundu
        assert posledni_stav(ws)["lze_prevzit"]


def test_stary_soubor_bez_zakladatele_se_nacte(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    soubor = soubor_mistnosti(slozka, kod)
    data = json.loads(soubor.read_text("utf-8"))
    del data["zakladatel"]
    soubor.write_text(json.dumps(data), "utf-8")

    c2 = klient(slozka)

    assert c2.app.state.uloziste.mistnosti[kod].zakladatel == 0
    with c2.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        stav = posledni_stav(ws)
    assert stav["zakladatel"] and stav["zakladatel_index"] == 0


def test_jmeno_s_html_projde_do_stavu_jako_text(slozka):
    # server neescapuje, escapuje klient (tests/test_web.py)
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, JMENA_S_HTML)

    for token in tokeny:
        with c.websocket_connect(f"/ws/{kod}?token={token}") as ws:
            stav = posledni_stav(ws)
        assert [h["jmeno"] for h in stav["hraci"]] == JMENA_S_HTML

    stav = proved_akci(c, kod, tokeny[0], {"akce": "start"})
    assert [h["jmeno"] for h in stav["hraci"]] == JMENA_S_HTML
    assert [h["jmeno"] for h in stav["hra"]["hraci"]] == JMENA_S_HTML

    # každý vyloží do jiného sloupce, aby se obě jména dostala do záznamů
    for hrac, token in enumerate(tokeny):
        stav = proved_akci(c, kod, token,
                           {"akce": "vyloz", "karta": 0, "sloupec": hrac})
    ocekavane_zaznamy = [
        f"Začíná 1. kolo, první hraje {JMENA_S_HTML[0]}.",
        f"{JMENA_S_HTML[0]} vyložil(a) kartu do sloupce 1.",
        f"{JMENA_S_HTML[1]} vyložil(a) kartu do sloupce 2.",
    ]
    for zaznam in ocekavane_zaznamy:
        assert zaznam in stav["hra"]["zaznamy"]

    soubor = slozka / "data" / "mistnosti" / f"{kod}.json"
    ulozeno = json.loads(soubor.read_text("utf-8"))
    assert [h["jmeno"] for h in ulozeno["hraci"]] == JMENA_S_HTML
    assert [h["jmeno"] for h in ulozeno["hra"]["hraci"]] == JMENA_S_HTML
    for zaznam in ocekavane_zaznamy:
        assert zaznam in ulozeno["hra"]["zaznamy"]


# původní jména ze zadání mají 25 a 23 znaků, limit je 20 (SPECIFIKACE §4.2)
@pytest.mark.parametrize("jmeno", [
    "<script>alert(1)</script>",
    '"><img src=x onerror=1>',
], ids=["script", "img"])
def test_prilis_dlouhe_jmeno_s_html_se_odmitne(slozka, jmeno):
    c = klient(slozka)
    kod, _ = zaloz_hru(c, ["A"])
    uloziste = c.app.state.uloziste
    pred = snimek_mistnosti(c, slozka, kod)
    slozka_mistnosti = slozka / "data" / "mistnosti"
    soubory_pred = set(slozka_mistnosti.iterdir())

    assert c.post("/api/mistnosti", json={"jmeno": jmeno}).status_code == 422
    assert c.post(f"/api/mistnosti/{kod}/pripojit",
                  json={"jmeno": jmeno}).status_code == 422
    assert set(uloziste.mistnosti) == {kod}
    assert set(slozka_mistnosti.iterdir()) == soubory_pred, "přibyl soubor"
    assert snimek_mistnosti(c, slozka, kod) == pred


# ------------------------------------------ Sál slávy (SPECIFIKACE §2, §3.3)

# ------------------------- odebrání hráče a ukončení hry (SPECIFIKACE §4.3, KR-018)

ODEBRAN = {"typ": "neplatne", "zprava": "Zakladatel tě ze hry odebral."}
UKONCENO = {"typ": "neplatne", "zprava": "Zakladatel hru ukončil."}
NEPLATNY_TOKEN = {"typ": "neplatne",
                  "zprava": "Do této hry nepatříš nebo už neexistuje."}


def dalsi_mimo_stav(ws):
    """Přeskočí rozeslané stavy a vrátí první jinou zprávu."""
    while True:
        zprava = ws.receive_json()
        if zprava["typ"] != "stav":
            return zprava


def stav_s_poctem_hracu(ws, pocet):
    """Čte stavy, dokud nepřijde stav s daným počtem hráčů."""
    while True:
        stav = posledni_stav(ws)
        if len(stav["hraci"]) == pocet:
            return stav


@contextmanager
def pripojeni(c, kod, *tokeny):
    """Otevře spojení hráčů jedno po druhém a počká na jejich první stav.

    Akce poslaná potom tak přijde až ve chvíli, kdy server zná všechna
    spojení. Klient musí být otevřený přes `with`, aby spojení sdílela jednu
    smyčku serveru jako ve skutečném provozu.
    """
    with ExitStack() as zasobnik:
        spojeni = []
        for token in tokeny:
            ws = zasobnik.enter_context(
                c.websocket_connect(f"/ws/{kod}?token={token}"))
            posledni_stav(ws)
            spojeni.append(ws)
        yield spojeni


def spojeni_je_zavrene(ws):
    with pytest.raises(WebSocketDisconnect):
        ws.receive_json()
    return True


def test_odebrani_hrace_v_lobby(slozka):
    # `with`: všechna spojení na jedné smyčce serveru (viz `pripojeni`)
    with klient(slozka) as c:
        kod, tokeny = zaloz_hru(c, ["A", "B", "C"])

        with pripojeni(c, kod, tokeny[1], tokeny[2], tokeny[0]) as (ws_b, ws_c,
                                                                   ws_a):
            ws_a.send_json({"akce": "odebrat", "hrac": 1})

            assert dalsi_mimo_stav(ws_b) == ODEBRAN
            assert spojeni_je_zavrene(ws_b)
            stav_a = posledni_stav(ws_a)
            stav_c = stav_s_poctem_hracu(ws_c, 2)

        assert [h["jmeno"] for h in stav_a["hraci"]] == ["A", "C"]
        assert stav_a["zakladatel"] and stav_a["hra"] is None
        assert stav_c["ja"] == 1 and not stav_c["zakladatel"]
        ulozeno = json.loads(soubor_mistnosti(slozka, kod).read_text("utf-8"))
        assert [h["jmeno"] for h in ulozeno["hraci"]] == ["A", "C"]
        # odebraný se se starým tokenem nevrátí
        with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
            assert ws.receive_json() == NEPLATNY_TOKEN


def test_odebrani_zavre_vsechna_spojeni_hrace(slozka):
    # `with`: všechna spojení na jedné smyčce serveru (viz `pripojeni`)
    with klient(slozka) as c:
        kod, tokeny = zaloz_hru(c, ["A", "B"])

        with pripojeni(c, kod, tokeny[1], tokeny[1]) as (telefon, pocitac):
            stav = proved_akci(c, kod, tokeny[0],
                               {"akce": "odebrat", "hrac": 1, "jmeno": "B"})
            for ws in (telefon, pocitac):
                assert dalsi_mimo_stav(ws) == ODEBRAN
                assert spojeni_je_zavrene(ws)

        assert [h["jmeno"] for h in stav["hraci"]] == ["A"]


@pytest.mark.parametrize("token, zprava, text", [
    (1, {"akce": "odebrat", "hrac": 2}, "Hráče může odebrat jen zakladatel."),
    (1, {"akce": "odebrat", "hrac": 0}, "Hráče může odebrat jen zakladatel."),
    (0, {"akce": "odebrat", "hrac": 0},
     "Sebe neodebereš, na to je tlačítko Opustit."),
    (0, {"akce": "odebrat", "hrac": 5}, "Takový hráč ve hře není."),
    (0, {"akce": "odebrat"}, "Neplatná akce."),
    (0, {"akce": "odebrat", "hrac": 1, "jmeno": "C"},
     "Seznam hráčů se mezitím změnil, zkus to znovu."),
    (0, {"akce": "odebrat", "hrac": 1, "jmeno": 1}, "Neplatná akce."),
], ids=["nezakladatel", "nezakladatel_zakladatele", "sebe", "neexistujici",
        "bez_hrace", "jine_jmeno", "jmeno_neni_text"])
def test_neplatne_odebrani_se_odmitne(slozka, token, zprava, text):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B", "C"])

    odmitni(c, slozka, kod, tokeny[token], zprava, text)


def test_odebrani_ve_hre_se_odmitne(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B", "C"])

    odmitni(c, slozka, kod, tokeny[0], {"akce": "odebrat", "hrac": 1},
            "Z rozehrané hry nejde nikoho odebrat.")


def test_ukonceni_rozehrane_hry(slozka):
    # `with`: všechna spojení na jedné smyčce serveru (viz `pripojeni`)
    with klient(slozka) as c:
        sal = slozka / "data" / "sal_slavy.json"
        sal.write_text(json.dumps([PLATNY_ZAZNAM]), "utf-8")
        sal_pred = sal.read_bytes()
        kod, tokeny, _ = spustena_hra(c, ["A", "B", "C"])
        proved_akci(c, kod, tokeny[0], {"akce": "vyloz", "karta": 0, "sloupec": 0})

        # C není připojený, A a B ano
        with pripojeni(c, kod, tokeny[1], tokeny[0]) as (ws_b, ws_a):
            ws_a.send_json({"akce": "ukoncit"})

            assert dalsi_mimo_stav(ws_a) == UKONCENO
            assert dalsi_mimo_stav(ws_b) == UKONCENO
            assert spojeni_je_zavrene(ws_a) and spojeni_je_zavrene(ws_b)

        assert kod not in c.app.state.uloziste.mistnosti
        assert not soubor_mistnosti(slozka, kod).exists()
        assert sal.read_bytes() == sal_pred
        assert c.get("/api/sal-slavy").json() == [PLATNY_ZAZNAM]
        # kdo nebyl připojený, dozví se to při dalším připojení
        with c.websocket_connect(f"/ws/{kod}?token={tokeny[2]}") as ws:
            assert ws.receive_json() == NEPLATNY_TOKEN
        # ani po restartu serveru se hra neobjeví
        assert kod not in klient(slozka).app.state.uloziste.mistnosti


def test_ukonceni_v_lobby(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])

    assert posli(c, kod, tokeny[0], {"akce": "ukoncit"}) == UKONCENO

    assert not soubor_mistnosti(slozka, kod).exists()
    assert c.get("/api/sal-slavy").json() == []
    assert c.post(f"/api/mistnosti/{kod}/pripojit",
                  json={"jmeno": "D"}).status_code == 404


def test_ukonceni_dohrane_hry_nezapise_nic_navic(slozka):
    c = klient(slozka)
    kod, tokeny = pred_poslednim_tahem(c, ["A", "B"])
    dohraj_pres_websocket(c, kod, tokeny)
    zaznamy = c.get("/api/sal-slavy").json()
    assert len(zaznamy) == 1

    assert posli(c, kod, tokeny[0], {"akce": "ukoncit"}) == UKONCENO

    assert not soubor_mistnosti(slozka, kod).exists()
    assert c.get("/api/sal-slavy").json() == zaznamy


@pytest.mark.parametrize("ve_hre", [False, True], ids=["lobby", "hra"])
def test_ukonceni_od_nezakladatele_se_odmitne(slozka, ve_hre):
    c = klient(slozka)
    if ve_hre:
        kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    else:
        kod, tokeny = zaloz_hru(c, ["A", "B"])

    odmitni(c, slozka, kod, tokeny[1], {"akce": "ukoncit"},
            "Hru může ukončit jen zakladatel.")
    assert soubor_mistnosti(slozka, kod).exists()


def test_po_predani_ukonci_hru_novy_zakladatel(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    proved_akci(c, kod, tokeny[0], {"akce": "predat", "hrac": 1})

    odmitni(c, slozka, kod, tokeny[0], {"akce": "ukoncit"},
            "Hru může ukončit jen zakladatel.")
    assert posli(c, kod, tokeny[1], {"akce": "ukoncit"}) == UKONCENO
    assert not soubor_mistnosti(slozka, kod).exists()


# --------------------------------------- návratový odkaz (SPECIFIKACE §4.5, KR-008)

ODKAZ_NEPLATI = "Odkaz neplatí. Požádej zakladatele o nový."
JINDE = {"typ": "neplatne",
         "zprava": "Do hry ses vrátil(a) z jiného zařízení, tady už nehraješ."}


def vydej_navrat(c, kod, token, hrac):
    """Zakladatel vydá návratový odkaz; vrátí klíč z odkazu a stav po akci."""
    with c.websocket_connect(f"/ws/{kod}?token={token}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "vydat_navrat", "hrac": hrac})
        zprava = ws.receive_json()
        stav = posledni_stav(ws)
    assert zprava["typ"] == "navrat" and zprava["hrac"] == hrac, zprava
    predpona = f"/#{kod}/"
    assert zprava["odkaz"].startswith(predpona)
    return zprava["odkaz"].removeprefix(predpona), stav


def uplatni(c, kod, klic):
    return c.post(f"/api/mistnosti/{kod}/navrat", json={"klic": klic})


def test_platny_navrat(slozka):
    c = klient(slozka)
    kod, tokeny, hra = spustena_hra(c, ["A", "B", "C"])
    proved_akci(c, kod, tokeny[0], {"akce": "vyloz", "karta": 0, "sloupec": 0})
    pred = copy.deepcopy(hra.do_slovniku())

    klic, stav_a = vydej_navrat(c, kod, tokeny[0], 1)
    odpoved = uplatni(c, kod, klic)

    assert odpoved.status_code == 200
    data = odpoved.json()
    assert data["kod"] == kod and data["jmeno"] == "B"
    assert data["token"] not in tokeny
    assert stav_a["hra"]["zaznamy"][-1] == \
        "Zakladatel vydal návratový odkaz pro B."
    with c.websocket_connect(f"/ws/{kod}?token={data['token']}") as ws:
        stav = posledni_stav(ws)
    # stejná ruka, pořadí i body; hra se návratem nezměnila
    assert stav["ja"] == 1 and stav["hra"]["ja"] == 1
    assert stav["hra"]["ruka"] == pred["hraci"][1]["ruka"]
    po = hra.do_slovniku()
    assert po.pop("zaznamy")[:-1] == pred.pop("zaznamy")
    assert po == pred
    assert stav["hra"]["hraci"][1]["skore"] == hra.skore(1)
    # záznam o vydání vidí i ostatní hráči
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[2]}") as ws:
        assert "Zakladatel vydal návratový odkaz pro B." in \
            posledni_stav(ws)["hra"]["zaznamy"]
    # nový token platí i po restartu serveru
    c2 = klient(slozka)
    with c2.websocket_connect(f"/ws/{kod}?token={data['token']}") as ws:
        assert posledni_stav(ws)["ja"] == 1


def test_stary_token_po_navratu_neprojde(slozka):
    with klient(slozka) as c:
        kod, tokeny, _ = spustena_hra(c, ["A", "B"])
        klic, _ = vydej_navrat(c, kod, tokeny[0], 1)
        # tablet se mezitím znovu připojil starým tokenem
        with pripojeni(c, kod, tokeny[1]) as (tablet,):
            data = uplatni(c, kod, klic).json()
            assert dalsi_mimo_stav(tablet) == JINDE
            assert spojeni_je_zavrene(tablet)

        with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
            assert ws.receive_json() == NEPLATNY_TOKEN
        assert c.app.state.uloziste.mistnosti[kod].hrac_podle_tokenu(
            data["token"]) == 1


def test_pouzity_klic_neprojde_podruhe(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    klic, _ = vydej_navrat(c, kod, tokeny[0], 1)

    assert uplatni(c, kod, klic).status_code == 200
    odpoved = uplatni(c, kod, klic)

    assert odpoved.status_code == 404
    assert odpoved.json() == {"detail": ODKAZ_NEPLATI}


def test_prosly_klic_neprojde(slozka, monkeypatch):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    klic, _ = vydej_navrat(c, kod, tokeny[0], 1)
    ted = time.time()
    # čas se předá: odkaz je o chvilku starší než 24 h
    monkeypatch.setattr(time, "time",
                        lambda: ted + modul_mistnosti.PLATNOST_NAVRATU + 1)

    odpoved = uplatni(c, kod, klic)

    assert odpoved.status_code == 404
    assert odpoved.json() == {"detail": ODKAZ_NEPLATI}
    mistnost = c.app.state.uloziste.mistnosti[kod]
    assert mistnost.hrac_podle_tokenu(tokeny[1]) == 1


def test_klic_plati_skoro_24_hodin(slozka, monkeypatch):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    klic, _ = vydej_navrat(c, kod, tokeny[0], 1)
    ted = time.time()
    monkeypatch.setattr(time, "time",
                        lambda: ted + modul_mistnosti.PLATNOST_NAVRATU - 60)

    assert uplatni(c, kod, klic).status_code == 200


def test_nove_vydani_zrusi_predchozi_odkaz(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    stary, _ = vydej_navrat(c, kod, tokeny[0], 1)
    novy, _ = vydej_navrat(c, kod, tokeny[0], 1)

    assert uplatni(c, kod, stary).status_code == 404
    assert uplatni(c, kod, novy).status_code == 200


@pytest.mark.parametrize("kod, klic", [
    (None, "spatny-klic"),
    (None, "č"),
    ("ZZZZ", None),
], ids=["cizi_klic", "diakritika", "jina_mistnost"])
def test_neplatny_klic_neprojde(slozka, kod, klic):
    c = klient(slozka)
    kod_hry, tokeny, _ = spustena_hra(c, ["A", "B"])
    platny, _ = vydej_navrat(c, kod_hry, tokeny[0], 1)
    pred = snimek_mistnosti(c, slozka, kod_hry)

    odpoved = uplatni(c, kod or kod_hry, klic or platny)

    assert odpoved.status_code == 404
    assert odpoved.json() == {"detail": ODKAZ_NEPLATI}
    assert snimek_mistnosti(c, slozka, kod_hry) == pred


def test_klic_z_jine_mistnosti_neprojde(slozka):
    c = klient(slozka)
    kod_1, tokeny_1, _ = spustena_hra(c, ["A", "B"])
    kod_2, _, _ = spustena_hra(c, ["C", "D"])
    klic, _ = vydej_navrat(c, kod_1, tokeny_1[0], 1)

    assert uplatni(c, kod_2, klic).status_code == 404
    assert uplatni(c, kod_1, klic).status_code == 200


@pytest.mark.parametrize("token, zprava, text", [
    (1, {"akce": "vydat_navrat", "hrac": 2},
     "Návratový odkaz může vydat jen zakladatel."),
    (0, {"akce": "vydat_navrat", "hrac": 0}, "Sám sobě odkaz nevydáš."),
    (0, {"akce": "vydat_navrat", "hrac": 7}, "Takový hráč ve hře není."),
    (0, {"akce": "vydat_navrat"}, "Neplatná akce."),
], ids=["nezakladatel", "sobe", "neexistujici", "bez_hrace"])
def test_neplatne_vydani_navratu_se_odmitne(slozka, token, zprava, text):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B", "C"])

    odmitni(c, slozka, kod, tokeny[token], zprava, text)


def test_pripojenemu_hraci_se_odkaz_nevyda(slozka):
    with klient(slozka) as c:
        kod, tokeny, _ = spustena_hra(c, ["A", "B"])
        pred = snimek_mistnosti(c, slozka, kod)
        with pripojeni(c, kod, tokeny[1], tokeny[0]) as (_, ws_a):
            ws_a.send_json({"akce": "vydat_navrat", "hrac": 1})
            assert dalsi_mimo_stav(ws_a) == {
                "typ": "chyba", "zprava": "B je připojený(á), odkaz nepotřebuje."}
        assert snimek_mistnosti(c, slozka, kod) == pred


def test_v_lobby_se_odkaz_nevyda(slozka):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, ["A", "B"])

    odmitni(c, slozka, kod, tokeny[0], {"akce": "vydat_navrat", "hrac": 1},
            "Návratový odkaz jde vydat až v rozehrané hře.")


def test_odkaz_dostane_jen_zakladatel(slozka):
    with klient(slozka) as c:
        kod, tokeny, _ = spustena_hra(c, ["A", "B", "C"])
        with pripojeni(c, kod, tokeny[2], tokeny[0]) as (ws_c, ws_a):
            ws_a.send_json({"akce": "vydat_navrat", "hrac": 1})
            assert ws_a.receive_json()["typ"] == "navrat"
            posledni_stav(ws_a)
            # C dostává jen stavy (po připojení A a se záznamem), žádný odkaz
            while True:
                zaznamy = posledni_stav(ws_c)["hra"]["zaznamy"]
                if zaznamy[-1] == "Zakladatel vydal návratový odkaz pro B.":
                    break
            ws_c.send_json({"akce": "vyloz", "karta": 0, "sloupec": 0})
            assert ws_c.receive_json()["typ"] == "chyba"


def test_po_predani_vyda_odkaz_novy_zakladatel(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B", "C"])
    proved_akci(c, kod, tokeny[0], {"akce": "predat", "hrac": 2})

    odmitni(c, slozka, kod, tokeny[0], {"akce": "vydat_navrat", "hrac": 1},
            "Návratový odkaz může vydat jen zakladatel.")
    klic, _ = vydej_navrat(c, kod, tokeny[2], 0)
    data = uplatni(c, kod, klic).json()
    with c.websocket_connect(f"/ws/{kod}?token={data['token']}") as ws:
        stav = posledni_stav(ws)
    assert stav["ja"] == 0 and not stav["zakladatel"]


def test_klic_neni_v_logu_ani_v_souboru(slozka, caplog):
    caplog.set_level(logging.DEBUG)
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    klic, _ = vydej_navrat(c, kod, tokeny[0], 1)

    soubor = soubor_mistnosti(slozka, kod).read_text("utf-8")
    assert klic not in soubor
    ulozeno = json.loads(soubor)["navraty"]
    assert list(ulozeno) == ["1"]
    assert ulozeno["1"]["hash"] == hashlib.sha256(klic.encode()).hexdigest()
    assert ulozeno["1"]["plati_do"] > time.time() + 23 * 3600

    data = uplatni(c, kod, klic).json()

    soubor = soubor_mistnosti(slozka, kod).read_text("utf-8")
    assert klic not in soubor and json.loads(soubor)["navraty"] == {}
    assert klic not in caplog.text and data["token"] not in caplog.text
    assert [z.getMessage() for z in caplog.records if z.name == "rosady"][-2:] \
        == [f"místnost {kod}: vydán návratový odkaz",
            f"místnost {kod}: hráč se vrátil návratovým odkazem"]


def test_odkaz_plati_i_po_restartu(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    klic, _ = vydej_navrat(c, kod, tokeny[0], 1)

    c2 = klient(slozka)

    assert uplatni(c2, kod, klic).status_code == 200


def test_stary_soubor_bez_navratu_se_nacte(slozka):
    c = klient(slozka)
    kod, tokeny, _ = spustena_hra(c, ["A", "B"])
    soubor = soubor_mistnosti(slozka, kod)
    data = json.loads(soubor.read_text("utf-8"))
    del data["navraty"]
    soubor.write_text(json.dumps(data), "utf-8")

    c2 = klient(slozka)

    assert c2.app.state.uloziste.mistnosti[kod].navraty == {}
    klic, _ = vydej_navrat(c2, kod, tokeny[0], 1)
    assert uplatni(c2, kod, klic).status_code == 200


# seed, při kterém se konečné pořadí liší od pořadí v lobby
SEED_PARTIE = 1
JMENA_PARTIE = ["Alfa", "Beta", "Gama", "Delta"]


def rozehrana_mistnost(c):
    """Založí místnost se hrou se seedem a uloží ji ještě před prvním tahem."""
    kod, _ = zaloz_hru(c, JMENA_PARTIE)
    uloziste = c.app.state.uloziste
    mistnost = uloziste.mistnosti[kod]
    mistnost.hra = Hra(JMENA_PARTIE, rng=random.Random(SEED_PARTIE))
    uloziste.uloz(mistnost)
    return mistnost


def dohraj(hra):
    """Dohraje hru náhodnými platnými tahy se seedem."""
    rng = random.Random(SEED_PARTIE)
    for _ in range(5000):
        if hra.faze == KONEC:
            return
        nahodny_krok(hra, rng)
    pytest.fail("hra se nedohrála")


def soubor_mistnosti(slozka, kod):
    return slozka / "data" / "mistnosti" / f"{kod}.json"


def test_dohrana_hra_je_v_sali_slavy_s_poradim_a_body(slozka):
    c = klient(slozka)
    mistnost = rozehrana_mistnost(c)
    assert c.get("/api/sal-slavy").json() == [], "zapsala se rozehraná hra"

    hra = mistnost.hra
    dohraj(hra)
    c.app.state.uloziste.uloz(mistnost)

    zaznamy = c.get("/api/sal-slavy").json()
    assert len(zaznamy) == 1
    assert set(zaznamy[0]) == {"datum", "poradi"}
    # čas ani zónu test neověřuje, jen formát
    datetime.strptime(zaznamy[0]["datum"], "%Y-%m-%d %H:%M")

    body = {jmeno: hra.skore(i) for i, jmeno in enumerate(JMENA_PARTIE)}
    poradi = zaznamy[0]["poradi"]
    assert poradi == [{"jmeno": JMENA_PARTIE[p["hrac"]], "body": p["body"]}
                      for p in hra.poradi]
    assert {p["jmeno"]: p["body"] for p in poradi} == body
    assert [p["body"] for p in poradi] == sorted(body.values(), reverse=True)
    # jinak by test nepoznal záznam zapsaný v pořadí z lobby
    assert [p["jmeno"] for p in poradi] != JMENA_PARTIE


def test_opakovane_ulozeni_zaznam_v_sali_slavy_nezdvoji(slozka):
    c = klient(slozka)
    mistnost = rozehrana_mistnost(c)
    dohraj(mistnost.hra)
    uloziste = c.app.state.uloziste
    uloziste.uloz(mistnost)
    zaznamy = c.get("/api/sal-slavy").json()
    assert len(zaznamy) == 1

    uloziste.uloz(mistnost)
    uloziste.uloz(mistnost)

    assert c.get("/api/sal-slavy").json() == zaznamy
    ulozeno = json.loads(soubor_mistnosti(slozka, mistnost.kod)
                         .read_text("utf-8"))
    assert ulozeno["zapsano_do_salu"] is True


def test_po_restartu_se_zaznam_v_sali_slavy_nezdvoji(slozka):
    c = klient(slozka)
    mistnost = rozehrana_mistnost(c)
    dohraj(mistnost.hra)
    # restart hned po prvním uložení: příznak zapsano_do_salu už musí být
    # na disku, žádné další uložení ho nedoplní
    c.app.state.uloziste.uloz(mistnost)
    zaznamy = c.get("/api/sal-slavy").json()
    assert len(zaznamy) == 1

    c2 = klient(slozka)
    assert c2.get("/api/sal-slavy").json() == zaznamy
    nactena = c2.app.state.uloziste.mistnosti[mistnost.kod]
    assert nactena.hra.faze == KONEC
    assert nactena.zapsano_do_salu is True

    c2.app.state.uloziste.uloz(nactena)
    assert c2.get("/api/sal-slavy").json() == zaznamy
    assert klient(slozka).get("/api/sal-slavy").json() == zaznamy


# --------------------------- načtení místností (SPECIFIKACE §2 scénář 9, §6)

def nastav_stari(slozka, kod, stari):
    """Přepíše v souboru místnosti čas poslední změny na `stari` sekund zpět."""
    soubor = soubor_mistnosti(slozka, kod)
    data = json.loads(soubor.read_text("utf-8"))
    data["zmeneno"] = time.time() - stari
    soubor.write_text(json.dumps(data, ensure_ascii=False), "utf-8")


def test_neaktivni_mistnost_se_pri_nacteni_smaze(slozka):
    c = klient(slozka)
    stara, _ = zaloz_hru(c, ["A"])
    cerstva, _ = zaloz_hru(c, ["B"])
    # minuta rezervy na obě strany hranice, ať test nezávisí na rychlosti
    nastav_stari(slozka, stara, MAX_STARI_MISTNOSTI + 60)
    nastav_stari(slozka, cerstva, MAX_STARI_MISTNOSTI - 60)

    c2 = klient(slozka)

    assert set(c2.app.state.uloziste.mistnosti) == {cerstva}
    assert not soubor_mistnosti(slozka, stara).exists()
    assert soubor_mistnosti(slozka, cerstva).is_file()
    assert c2.post(f"/api/mistnosti/{stara}/pripojit",
                   json={"jmeno": "C"}).status_code == 404
    assert c2.post(f"/api/mistnosti/{cerstva}/pripojit",
                   json={"jmeno": "C"}).status_code == 200


# platný JSON nečekaného tvaru hlídá test níže
@pytest.mark.parametrize("obsah", [
    b"tohle neni json",
    b"",
    b'{"kod": "IIII", "hraci": [{"jme',
    b"\xff\xfe\x00",
], ids=["text", "prazdny", "useknuty", "neni_utf8"])
def test_poskozeny_soubor_mistnosti_server_preskoci(slozka, obsah):
    c = klient(slozka)
    dobre = {}
    for jmeno in ["A", "B", "C"]:
        kod, tokeny = zaloz_hru(c, [jmeno])
        dobre[kod] = tokeny[0]
    # I v kódech místností není, takže se nesrazí s žádnou platnou
    poskozeny = soubor_mistnosti(slozka, "IIII")
    poskozeny.write_bytes(obsah)

    c2 = klient(slozka)

    assert c2.get("/health").json() == {"ok": True}
    assert set(c2.app.state.uloziste.mistnosti) == set(dobre)
    for kod, token in dobre.items():
        with c2.websocket_connect(f"/ws/{kod}?token={token}") as ws:
            assert posledni_stav(ws)["kod"] == kod
    # přeskočený soubor se nesmaže ani nepřepíše, správce ho může opravit
    assert poskozeny.read_bytes() == obsah


def zmen(cesta, hodnota):
    """Úprava dat místnosti: na místě `cesta` nastaví `hodnota`."""
    def uprava(data):
        cil = data
        for klic in cesta[:-1]:
            cil = cil[klic]
        cil[cesta[-1]] = hodnota
        return data
    return uprava


def smaz_pole(*cesta):
    """Úprava dat místnosti: smaže pole na místě `cesta`."""
    def uprava(data):
        cil = data
        for klic in cesta[:-1]:
            cil = cil[klic]
        del cil[cesta[-1]]
        return data
    return uprava


def cele(hodnota):
    """Úprava, která celý obsah souboru nahradí jinou hodnotou."""
    return lambda data: hodnota


NECEKANE_TVARY = {
    "prazdne_pole": cele([]),
    "pole": cele([1, 2]),
    "retezec": cele("x"),
    "cislo": cele(5),
    "null": cele(None),
    "prazdny_objekt": cele({}),
    "chybi_hraci": smaz_pole("hraci"),
    "chybi_cas": smaz_pole("zmeneno"),
    "chybi_hra": smaz_pole("hra"),
    "kod_neni_retezec": zmen(["kod"], ["I"]),
    "hraci_nejsou_pole": zmen(["hraci"], 5),
    "hraci_jako_objekt": zmen(["hraci"], {}),
    "hrac_neni_objekt": zmen(["hraci", 0], "A"),
    "hrac_bez_tokenu": smaz_pole("hraci", 0, "token"),
    "token_neni_retezec": zmen(["hraci", 0, "token"], 5),
    "jmeno_neni_retezec": zmen(["hraci", 0, "jmeno"], None),
    "cas_neni_cislo": zmen(["zmeneno"], "dnes"),
    "cas_prilis_velky": zmen(["zmeneno"], 10 ** 400),
    "hra_je_pole": zmen(["hra"], []),
    "hra_je_prazdny_objekt": zmen(["hra"], {}),
    "hra_je_retezec": zmen(["hra"], "x"),
    "hra_bez_faze": smaz_pole("hra", "faze"),
    "hra_bez_sloupcu": smaz_pole("hra", "sloupce"),
    "hrac_hry_bez_ruky": smaz_pole("hra", "hraci", 0, "ruka"),
    "hrac_hry_neni_objekt": zmen(["hra", "hraci", 0], 5),
    "sloupce_nejsou_pole": zmen(["hra", "sloupce"], 5),
    "karta_neni_objekt": zmen(["hra", "sloupce", 0], [5]),
    "vysledek_neni_objekt": zmen(["hra", "vysledky_kola"], [5]),
    "soucty_nejsou_objekt": zmen(["hra", "vysledky_kola"], [{"soucty": []}]),
    "mene_hracu_ve_hre": smaz_pole("hra", "hraci", 1),
    "zakladatel_mimo_hrace": zmen(["zakladatel"], 2),
    "zakladatel_neni_cislo": zmen(["zakladatel"], "0"),
    "navraty_nejsou_objekt": zmen(["navraty"], []),
    "navrat_mimo_hrace": zmen(["navraty"], {"5": {"hash": "a",
                                                  "plati_do": 1}}),
    "navrat_bez_hashe": zmen(["navraty"], {"1": {"plati_do": 1}}),
    "navrat_platnost_neni_cislo": zmen(["navraty"], {"1": {"hash": "a",
                                                           "plati_do": "x"}}),
}


def zaloz_dobre_a_vzor(c, slozka):
    """Platné místnosti a data rozehrané hry pod volným kódem IIII."""
    dobre = {}
    for jmeno in ["A", "B"]:
        kod, tokeny = zaloz_hru(c, [jmeno])
        dobre[kod] = tokeny[0]
    kod, _, _ = spustena_hra(c, ["C", "D"])
    soubor = soubor_mistnosti(slozka, kod)
    vzor = json.loads(soubor.read_text("utf-8"))
    soubor.unlink()
    # I v kódech místností není, takže se nesrazí s žádnou platnou
    vzor["kod"] = "IIII"
    return dobre, vzor


@pytest.mark.parametrize("uprava", NECEKANE_TVARY.values(),
                         ids=NECEKANE_TVARY.keys())
def test_mistnost_necekaneho_tvaru_server_preskoci(slozka, caplog, uprava):
    c = klient(slozka)
    dobre, vzor = zaloz_dobre_a_vzor(c, slozka)
    poskozeny = soubor_mistnosti(slozka, "IIII")
    obsah = json.dumps(uprava(vzor)).encode()
    poskozeny.write_bytes(obsah)
    caplog.clear()

    c2 = klient(slozka)

    assert c2.get("/health").json() == {"ok": True}
    assert set(c2.app.state.uloziste.mistnosti) == set(dobre)
    for kod, token in dobre.items():
        with c2.websocket_connect(f"/ws/{kod}?token={token}") as ws:
            assert posledni_stav(ws)["kod"] == kod
    assert poskozeny.read_bytes() == obsah, "přeskočený soubor se změnil"
    varovani = [z for z in caplog.records if z.name == "rosady"]
    assert [z.levelno for z in varovani] == [logging.WARNING]
    assert varovani[0].getMessage().startswith(
        "místnost IIII: soubor nelze načíst (")


def test_nezmeneny_vzor_mistnosti_se_nacte(slozka):
    # jinak by test výše prošel i s rozbitým vzorem
    c = klient(slozka)
    _, vzor = zaloz_dobre_a_vzor(c, slozka)
    soubor_mistnosti(slozka, "IIII").write_text(json.dumps(vzor), "utf-8")

    assert "IIII" in klient(slozka).app.state.uloziste.mistnosti


def test_stary_soubor_necekaneho_tvaru_se_nesmaze(slozka):
    c = klient(slozka)
    _, vzor = zaloz_dobre_a_vzor(c, slozka)
    vzor["zmeneno"] = time.time() - MAX_STARI_MISTNOSTI - 60
    del vzor["hra"]["faze"]
    poskozeny = soubor_mistnosti(slozka, "IIII")
    poskozeny.write_text(json.dumps(vzor), "utf-8")

    c2 = klient(slozka)
    # úklid neaktivních místností běží i při zakládání nové hry
    zaloz_hru(c2, ["E"])

    assert poskozeny.is_file()


def test_nova_mistnost_neprepise_nenacteny_soubor(slozka, monkeypatch):
    klient(slozka)
    poskozeny = soubor_mistnosti(slozka, "JJJJ")
    poskozeny.write_text("[]", "utf-8")
    c = klient(slozka)
    # los kódu: nejdřív kód poškozeného souboru, potom volný
    pismena = iter("JJJJKKKK")
    monkeypatch.setattr("rosady.uloziste.secrets.choice",
                        lambda znaky: next(pismena))

    kod, _ = zaloz_hru(c, ["A"])

    assert kod == "KKKK"
    assert poskozeny.read_text("utf-8") == "[]"


# ----------------------------- odolné ukládání (SPECIFIKACE §3, §6, KR-021)

PLATNY_ZAZNAM = {"datum": "2026-01-02 18:30",
                 "poradi": [{"jmeno": "Dříve", "body": 7}]}


def pred_poslednim_tahem(c, jmena):
    """Hra v posledním kole, kterou ukončí vyložení po jedné kartě od každého."""
    kod, tokeny, hra = spustena_hra(c, jmena)
    hra.kolo = POCET_KOL - 1
    hra.hlavicka = [{"kategorie": "Hudba", "hodnota": 1} for _ in jmena]
    c.app.state.uloziste.uloz(c.app.state.uloziste.mistnosti[kod])
    return kod, tokeny


def dohraj_pres_websocket(c, kod, tokeny):
    for hrac, token in enumerate(tokeny):
        stav = proved_akci(c, kod, token,
                           {"akce": "vyloz", "karta": 0, "sloupec": hrac})
    assert stav["hra"]["faze"] == KONEC
    assert stav["hra"]["poradi"]


def chyby_v_logu(caplog):
    return [z.getMessage() for z in caplog.records
            if z.name == "rosady" and z.levelno == logging.ERROR]


@pytest.mark.parametrize("obsah", [
    b"tohle neni json",
    b"",
    b'[{"datum": "2026-01-02 18:30", "por',
    b"\xff\xfe\x00",
    b"{}",
    b"5",
    b"null",
    b'"x"',
    b"[" * 100_000,
], ids=["text", "prazdny", "useknuty", "neni_utf8", "objekt", "cislo", "null",
        "retezec", "hluboke_vnoreni"])
def test_poskozeny_sal_slavy_neshodi_cteni_ani_dohrani(slozka, caplog, obsah):
    c = klient(slozka)
    sal = slozka / "data" / "sal_slavy.json"
    sal.write_bytes(obsah)

    odpoved = c.get("/api/sal-slavy")
    assert (odpoved.status_code, odpoved.json()) == (200, [])
    assert len(chyby_v_logu(caplog)) == 1
    assert chyby_v_logu(caplog)[0].startswith(
        "Sál slávy: soubor nelze načíst (")

    kod, tokeny = pred_poslednim_tahem(c, ["Alfa", "Beta"])
    caplog.clear()
    dohraj_pres_websocket(c, kod, tokeny)

    assert sal.read_bytes() == obsah, "poškozený soubor se přepsal"
    assert chyby_v_logu(caplog)[-1] == (
        f"místnost {kod}: hra skončila, ale do Sálu slávy se nezapsala")
    assert "Alfa" not in caplog.text
    # výsledek zůstává v souboru místnosti a není označený jako zapsaný
    ulozeno = json.loads(soubor_mistnosti(slozka, kod).read_text("utf-8"))
    assert ulozeno["hra"]["faze"] == KONEC
    assert ulozeno["zapsano_do_salu"] is False
    assert c.get("/api/sal-slavy").status_code == 200


def test_necitelny_sal_slavy_neshodi_cteni_ani_dohrani(slozka, caplog):
    c = klient(slozka)
    # složka místo souboru: čtení skončí chybou systému
    (slozka / "data" / "sal_slavy.json").mkdir()

    assert c.get("/api/sal-slavy").json() == []
    kod, tokeny = pred_poslednim_tahem(c, ["Alfa", "Beta"])
    dohraj_pres_websocket(c, kod, tokeny)

    assert chyby_v_logu(caplog)
    assert not c.app.state.uloziste.mistnosti[kod].zapsano_do_salu


@pytest.mark.parametrize("vadny", [
    5,
    None,
    {},
    {"datum": "2026-01-02 18:30"},
    {"datum": 5, "poradi": [{"jmeno": "X", "body": 1}]},
    {"datum": "2026-01-02 18:30", "poradi": []},
    {"datum": "2026-01-02 18:30", "poradi": "x"},
    {"datum": "2026-01-02 18:30", "poradi": [5]},
    {"datum": "2026-01-02 18:30", "poradi": [{"body": 1}]},
    {"datum": "2026-01-02 18:30", "poradi": [{"jmeno": "X"}]},
    {"datum": "2026-01-02 18:30",
     "poradi": [{"jmeno": "X", "body": float("nan")}]},
], ids=["cislo", "null", "prazdny", "bez_poradi", "datum_cislo",
        "prazdne_poradi", "poradi_retezec", "misto_cislo", "bez_jmena",
        "bez_bodu", "body_nan"])
def test_vadny_zaznam_v_sali_slavy_se_neukaze_ani_nesmaze(slozka, caplog,
                                                         vadny):
    c = klient(slozka)
    sal = slozka / "data" / "sal_slavy.json"
    sal.write_text(json.dumps([vadny, PLATNY_ZAZNAM]), "utf-8")

    odpoved = c.get("/api/sal-slavy")
    assert (odpoved.status_code, odpoved.json()) == (200, [PLATNY_ZAZNAM])
    assert chyby_v_logu(caplog) == [
        "Sál slávy: vynechané záznamy nečekaného tvaru: 1"]

    kod, tokeny = pred_poslednim_tahem(c, ["Alfa", "Beta"])
    dohraj_pres_websocket(c, kod, tokeny)

    ulozeno = json.loads(sal.read_text("utf-8"))
    assert len(ulozeno) == 3
    # porovnání přes text, protože NaN se nerovná ani sám sobě
    assert json.dumps(ulozeno[:2]) == json.dumps([vadny, PLATNY_ZAZNAM])
    assert len(c.get("/api/sal-slavy").json()) == 2
    assert c.app.state.uloziste.mistnosti[kod].zapsano_do_salu


def prerus_zapis(monkeypatch, nazev, kolikaty):
    """Daný zápis souboru `nazev.*` zapíše jen půlku a selže jako plný disk."""
    puvodni = Path.write_text
    zapisy = []

    def zapis(cesta, text, *argumenty, **volby):
        if cesta.stem == nazev:
            zapisy.append(cesta)
            if len(zapisy) == kolikaty:
                puvodni(cesta, text[:len(text) // 2], *argumenty, **volby)
                raise OSError("zápis přerušen")
        return puvodni(cesta, text, *argumenty, **volby)

    monkeypatch.setattr(Path, "write_text", zapis)


def test_preruseny_zapis_salu_slavy_necha_puvodni_soubor(slozka, monkeypatch):
    c = klient(slozka)
    sal = slozka / "data" / "sal_slavy.json"
    sal.write_text(json.dumps([PLATNY_ZAZNAM]), "utf-8")
    puvodni = sal.read_bytes()
    mistnost = rozehrana_mistnost(c)
    dohraj(mistnost.hra)
    prerus_zapis(monkeypatch, "sal_slavy", kolikaty=1)

    with pytest.raises(OSError):
        c.app.state.uloziste.uloz(mistnost)

    assert sal.read_bytes() == puvodni
    assert not mistnost.zapsano_do_salu


def test_preruseny_druhy_zapis_mistnosti_necha_citelny_soubor(slozka,
                                                              monkeypatch):
    c = klient(slozka)
    mistnost = rozehrana_mistnost(c)
    dohraj(mistnost.hra)
    # první zápis uloží dohranou hru, druhý ji označí jako zapsanou do Sálu
    prerus_zapis(monkeypatch, mistnost.kod, kolikaty=2)

    with pytest.raises(OSError):
        c.app.state.uloziste.uloz(mistnost)

    nactena = klient(slozka).app.state.uloziste.mistnosti[mistnost.kod]
    assert nactena.hra.faze == KONEC


def test_po_dohrani_nezustanou_docasne_soubory(slozka):
    c = klient(slozka)
    kod, tokeny = pred_poslednim_tahem(c, ["Alfa", "Beta"])
    dohraj_pres_websocket(c, kod, tokeny)

    soubory = {s.relative_to(slozka / "data").as_posix()
               for s in (slozka / "data").rglob("*") if s.is_file()}
    assert soubory == {f"mistnosti/{kod}.json", "sal_slavy.json"}


def test_katalog_a_index(slozka):
    c = klient(slozka)
    assert "Král" in c.get("/api/katalog").json()["karty"]
    assert c.get("/").status_code == 200
    assert c.get("/api/sal-slavy").json() == []
