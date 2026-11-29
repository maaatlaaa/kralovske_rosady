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


def test_katalog_a_index(slozka):
    c = klient(slozka)
    assert "Král" in c.get("/api/katalog").json()["karty"]
    assert c.get("/").status_code == 200
    assert c.get("/api/sal-slavy").json() == []
