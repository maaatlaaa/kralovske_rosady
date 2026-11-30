"""
Hlídá, že v logu nejsou tokeny, IP adresy ani jména hráčů (SPECIFIKACE §6).

Testovací klient nejde přes uvicorn, takže `caplog` vidí jen záznamy aplikace.
Co vypíše skutečný server, ověřuje test, který uvicorn spustí jako proces
s přepínači z `CMD` v `Dockerfile`.
"""

import json
import logging
import os
import random
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from rosady.engine import KONEC, Hra
from rosady.mistnosti import MAX_STARI_MISTNOSTI
from tests.pomocne import klient, nahodny_krok, posledni_stav, zaloz_hru

KOREN = Path(__file__).resolve().parent.parent
# jména, která se v žádné hlášce nemůžou objevit náhodou
JMENA = ["Bětuška", "Kvídoslav"]
# adresa z rozsahu pro dokumentaci, posílá ji hlavička od proxy
CIZI_IP = "203.0.113.7"
CEKANI_NA_SERVER = 20


def prikaz_z_dockerfile():
    """Vrátí `CMD` z Dockerfile jako seznam argumentů."""
    radky = (KOREN / "Dockerfile").read_text("utf-8").splitlines()
    prikazy = [radek for radek in radky if radek.startswith("CMD [")]
    assert len(prikazy) == 1, "čekám právě jeden CMD ve tvaru seznamu"
    return json.loads(prikazy[0].removeprefix("CMD "))


def hlasky_aplikace(caplog):
    return [zaznam.getMessage() for zaznam in caplog.records
            if zaznam.name == "rosady"]


def over_ze_chybi(text, zakazane):
    for hodnota in zakazane:
        assert hodnota not in text, f"v logu je zakázaná hodnota: {hodnota!r}"


def test_dockerfile_vypina_pristupovy_log():
    assert "--no-access-log" in prikaz_z_dockerfile()


# ------------------------------------------------------- záznamy aplikace

def test_log_pri_hre_neobsahuje_token_ani_jmeno(slozka, caplog):
    caplog.set_level(logging.DEBUG)
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, JMENA)

    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "start"})
        posledni_stav(ws)
        ws.send_json({"akce": "vyloz", "karta": 0, "sloupec": 0})
        posledni_stav(ws)
    neplatny_token = "neplatny-token-hrace"
    with c.websocket_connect(f"/ws/{kod}?token={neplatny_token}") as ws:
        assert ws.receive_json()["typ"] == "neplatne"

    assert hlasky_aplikace(caplog) == [
        f"místnost {kod}: založena",
        f"místnost {kod}: hra spuštěna",
    ]
    over_ze_chybi(caplog.text, [*JMENA, *tokeny, neplatny_token])


def test_odmitnuty_start_se_neloguje(slozka, caplog):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, JMENA)
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[1]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "start"})
        assert ws.receive_json()["typ"] == "chyba"

    assert hlasky_aplikace(caplog) == [f"místnost {kod}: založena"]


def test_konec_hry_se_zaloguje_jednou(slozka, caplog):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, JMENA)
    uloziste = c.app.state.uloziste
    mistnost = uloziste.mistnosti[kod]
    mistnost.hra = Hra(JMENA, rng=random.Random(1))
    rng = random.Random(1)
    for _ in range(5000):
        if mistnost.hra.faze == KONEC:
            break
        nahodny_krok(mistnost.hra, rng)
    assert mistnost.hra.faze == KONEC

    uloziste.uloz(mistnost)
    uloziste.uloz(mistnost)

    assert hlasky_aplikace(caplog) == [
        f"místnost {kod}: založena",
        f"místnost {kod}: hra skončila",
    ]
    over_ze_chybi(caplog.text, [*JMENA, *tokeny])


def test_smazani_po_odchodu_hracu_se_zaloguje(slozka, caplog):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, JMENA[:1])
    with c.websocket_connect(f"/ws/{kod}?token={tokeny[0]}") as ws:
        posledni_stav(ws)
        ws.send_json({"akce": "opustit"})

    assert hlasky_aplikace(caplog) == [
        f"místnost {kod}: založena",
        f"místnost {kod}: smazána",
    ]
    over_ze_chybi(caplog.text, [*JMENA, *tokeny])


def test_smazani_neaktivni_mistnosti_se_zaloguje(slozka, caplog):
    c = klient(slozka)
    kod, tokeny = zaloz_hru(c, JMENA)
    soubor = slozka / "data" / "mistnosti" / f"{kod}.json"
    data = json.loads(soubor.read_text("utf-8"))
    data["zmeneno"] = time.time() - MAX_STARI_MISTNOSTI - 60
    soubor.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    caplog.clear()

    klient(slozka)

    assert hlasky_aplikace(caplog) == [
        f"místnost {kod}: smazána po 14 dnech beze změny"]
    over_ze_chybi(caplog.text, [*JMENA, *tokeny])


@pytest.mark.parametrize("obsah, chyba", [
    (f'{{"jmeno": "{JMENA[0]}", "token": "tajny-token"'.encode(),
     "JSONDecodeError"),
    (f'{{"{JMENA[0]}": "tajny-token"}}'.encode(), "KeyError"),
    (b"\xff\xfe\x00", "UnicodeDecodeError"),
], ids=["useknuty", "chybi_klic", "neni_utf8"])
def test_chyba_nacteni_loguje_jen_kod_a_druh_chyby(slozka, caplog, obsah,
                                                   chyba):
    klient(slozka)
    # I v kódech místností není, takže se nesrazí s žádnou platnou
    (slozka / "data" / "mistnosti" / "IIII.json").write_bytes(obsah)

    klient(slozka)

    assert hlasky_aplikace(caplog) == [
        f"místnost IIII: soubor nelze načíst ({chyba})"]
    assert [z.levelno for z in caplog.records
            if z.name == "rosady"] == [logging.WARNING]
    over_ze_chybi(caplog.text, [JMENA[0], "tajny-token"])


def test_opakovane_vytvoreni_aplikace_nezdvoji_vystup(slozka):
    klient(slozka)
    po_prvnim = list(logging.getLogger("rosady").handlers)
    klient(slozka)

    assert logging.getLogger("rosady").handlers == po_prvnim
    assert len(po_prvnim) == 1


# ------------------------------------------------------- skutečný server

def volny_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def prikaz_serveru(port):
    """Příkaz z Dockerfile, jen s místním portem a bez přípravy obrázků."""
    argumenty = prikaz_z_dockerfile()
    assert argumenty[:2] == ["uvicorn", "rosady.server:vytvor_aplikaci"]
    argumenty[1] = "tests.pomocne:aplikace_bez_obrazku"
    argumenty[argumenty.index("--host") + 1] = "127.0.0.1"
    argumenty[argumenty.index("--port") + 1] = str(port)
    return [sys.executable, "-m", *argumenty]


def pockej_na_server(proces, adresa):
    konec = time.monotonic() + CEKANI_NA_SERVER
    while time.monotonic() < konec:
        assert proces.poll() is None, "server skončil hned po startu"
        try:
            urllib.request.urlopen(f"{adresa}/health", timeout=1).close()
            return
        except OSError:
            time.sleep(0.1)
    pytest.fail("server nenaběhl včas")


def posli_json(adresa, data):
    pozadavek = urllib.request.Request(
        adresa, data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json",
                 "X-Forwarded-For": CIZI_IP})
    with urllib.request.urlopen(pozadavek, timeout=5) as odpoved:
        return json.load(odpoved)


def projdi_hru(port):
    """Založení, tah, neplatný token a neznámá cesta; vrátí kód a tokeny."""
    http = f"http://127.0.0.1:{port}"
    prvni = posli_json(f"{http}/api/mistnosti", {"jmeno": JMENA[0]})
    kod = prvni["kod"]
    druhy = posli_json(f"{http}/api/mistnosti/{kod}/pripojit",
                       {"jmeno": JMENA[1]})
    tokeny = [prvni["token"], druhy["token"]]
    ws_adresa = f"ws://127.0.0.1:{port}/ws"
    od_proxy = {"X-Forwarded-For": CIZI_IP}

    with connect(f"{ws_adresa}/{kod}?token={tokeny[0]}",
                 additional_headers=od_proxy) as ws:
        ws.recv(timeout=5)
        for akce in ({"akce": "start"},
                     {"akce": "vyloz", "karta": 0, "sloupec": 0}):
            ws.send(json.dumps(akce))
            assert json.loads(ws.recv(timeout=5))["typ"] == "stav"
    # bez hlavičky od proxy by se logovala adresa spojení
    with connect(f"{ws_adresa}/{kod}?token={tokeny[1]}") as ws:
        ws.recv(timeout=5)
    with connect(f"{ws_adresa}/{kod}?token=neplatny-token-hrace",
                 additional_headers=od_proxy) as ws:
        assert json.loads(ws.recv(timeout=5))["typ"] == "neplatne"
    # cesta mimo /ws/{kod}: server spojení odmítne ještě před přijetím
    with pytest.raises(InvalidStatus):
        connect(f"{ws_adresa}?token={tokeny[0]}", additional_headers=od_proxy)
    return kod, [*tokeny, "neplatny-token-hrace"]


def test_vystup_serveru_neobsahuje_token_ip_ani_jmeno(slozka):
    port = volny_port()
    prostredi = dict(os.environ, DATA_DIR=str(slozka / "data"),
                     OBRAZKY_DIR=str(slozka / "obrazky"))
    vypis = slozka / "server.log"
    with vypis.open("wb") as vystup:
        proces = subprocess.Popen(prikaz_serveru(port), cwd=KOREN,
                                  env=prostredi, stdout=vystup,
                                  stderr=subprocess.STDOUT)
        try:
            pockej_na_server(proces, f"http://127.0.0.1:{port}")
            kod, tokeny = projdi_hru(port)
        finally:
            proces.terminate()
            proces.wait(timeout=10)
    text = vypis.read_text("utf-8")

    over_ze_chybi(text, [*tokeny, *JMENA, "token=", CIZI_IP])
    # adresa klienta má tvar „IP:port - …“; vlastní adresa serveru v hlášce
    # o startu za sebou pomlčku nemá
    assert not re.search(r"127\.0\.0\.1:\d+ - ", text), text
    # události aplikace s časem a úrovní se naopak vypsat musí
    for udalost in ("založena", "hra spuštěna"):
        vzor = (rf"^\d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d,\d{{3}} INFO rosady: "
                rf"místnost {kod}: {udalost}$")
        assert len(re.findall(vzor, text, re.MULTILINE)) == 1, text
    # filtr nesmí zahodit ostatní hlášky serveru
    assert "Application startup complete." in text
