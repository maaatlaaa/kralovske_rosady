import copy
import json

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from rosady.server import vytvor_aplikaci


@pytest.fixture
def slozka(tmp_path):
    (tmp_path / "obrazky").mkdir()
    return tmp_path


def klient(slozka):
    return TestClient(vytvor_aplikaci(data_dir=slozka / "data",
                                      obrazky_dir=slozka / "obrazky",
                                      priprav_obrazky=False))


def zaloz_hru(c, jmena):
    odpoved = c.post("/api/mistnosti", json={"jmeno": jmena[0]}).json()
    kod, tokeny = odpoved["kod"], [odpoved["token"]]
    for jmeno in jmena[1:]:
        tokeny.append(c.post(f"/api/mistnosti/{kod}/pripojit",
                             json={"jmeno": jmeno}).json()["token"])
    return kod, tokeny


def posledni_stav(ws):
    zprava = ws.receive_json()
    assert zprava["typ"] == "stav", zprava
    return zprava["stav"]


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
    "tohle neni json",
    "",
    b'{"akce": "start"}',
], ids=["pole", "retezec", "cislo", "null", "spatna_karta", "nekonecno",
        "hluboke_vnoreni", "nevalidni_json", "prazdny_text", "binarni"])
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


def test_katalog_a_index(slozka):
    c = klient(slozka)
    assert "Král" in c.get("/api/katalog").json()["karty"]
    assert c.get("/").status_code == 200
    assert c.get("/api/sal-slavy").json() == []
