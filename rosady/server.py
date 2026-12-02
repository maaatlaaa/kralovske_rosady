"""
Webový server Královských rošád.

Spuštění:  uvicorn rosady.server:vytvor_aplikaci --factory --host 0.0.0.0

Vrstva controller (docs/ARCHITEKTURA.md): REST, WebSocket, rozesílání stavu
a převod výjimek na chyby pro hráče. Pravidla místnosti jsou v `mistnosti`,
ukládání v `uloziste`.

Hráči se připojují přes prohlížeč. Každá hra má místnost s krátkým kódem,
hráč dostane tajný token (uložený v prohlížeči), díky kterému se může po
výpadku nebo zavření prohlížeče vrátit do hry. Stav místností se ukládá do
složky DATA_DIR, takže restart serveru hru nepřeruší.
"""

import asyncio
import json
import logging
import os
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import obrazky
from .engine import ChybaHry, Hra
from .karty import katalog
from .logy import nastav_logy
from .mistnosti import Mistnost, NeplatneJmeno, ocisti_jmeno
from .uloziste import PlnyServer, Uloziste

KOREN = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", KOREN / "data"))
OBRAZKY_DIR = Path(os.environ.get("OBRAZKY_DIR", KOREN / "data" / "obrazky"))
WEB_DIR = KOREN / "web"
# limit serveru (SPECIFIKACE §6, návrh hodnot, KR-016)
MAX_BAJTU_ZPRAVY = 4096   # nejdelší zpráva od hráče

TEXT_NEPLATNE = "Do této hry nepatříš nebo už neexistuje."
TEXT_ODEBRAN = "Zakladatel tě ze hry odebral."
TEXT_UKONCENO = "Zakladatel hru ukončil."
TEXT_JINDE = "Do hry ses vrátil(a) z jiného zařízení, tady už nehraješ."

log = logging.getLogger("rosady")


# ------------------------------------------------------------------ API

class Jmeno(BaseModel):
    jmeno: str = Field(min_length=1, max_length=20)


class Klic(BaseModel):
    # klíč z `secrets.token_urlsafe(16)` má 22 znaků, delší nikdy neplatí
    klic: str = Field(min_length=1, max_length=100)


@contextmanager
def chyby_pro_http():
    """Převede výjimky místnosti a úložiště na odpovědi REST (SPECIFIKACE §4.2)."""
    try:
        yield
    # NeplatneJmeno je potomek ChybaHry, proto musí být první
    except NeplatneJmeno as chyba:
        raise HTTPException(400, str(chyba)) from chyba
    except ChybaHry as chyba:
        raise HTTPException(409, str(chyba)) from chyba
    except PlnyServer as chyba:
        raise HTTPException(503, str(chyba)) from chyba


async def precti_zpravu(websocket: WebSocket):
    """Přečte textovou zprávu hráče; delší než limit odmítne dřív, než ji rozebere."""
    text = await websocket.receive_text()
    if len(text.encode("utf-8")) > MAX_BAJTU_ZPRAVY:
        raise ValueError("zpráva je delší než limit")
    return json.loads(text)


def zahraj(hra: Hra, ja: int, zprava: dict):
    """Přečte ze zprávy parametry herní akce a předá ji enginu."""
    akce = zprava.get("akce")
    if akce == "vyloz":
        hra.vyloz(ja, int(zprava["karta"]), int(zprava["sloupec"]))
    elif akce == "prevlek":
        karta = zprava.get("karta")
        hra.prevlek(ja, None if karta is None else int(karta))
    elif akce == "zradce":
        sloupec = zprava.get("sloupec")
        hra.zradce(ja, None if sloupec is None else int(sloupec))
    else:
        raise ChybaHry("Neznámá akce.")


def vytvor_aplikaci(data_dir=DATA_DIR, obrazky_dir=OBRAZKY_DIR,
                    priprav_obrazky=True):
    nastav_logy()
    if priprav_obrazky:
        obrazky.priprav(KOREN / "zdroje" / "obrazky", obrazky_dir)

    aplikace = FastAPI(title="Královské rošády")
    uloziste = Uloziste(data_dir)
    aplikace.state.uloziste = uloziste
    # po restartu se odpojení zakladatele počítá od startu serveru
    start_serveru = time.time()
    for nactena in uloziste.mistnosti.values():
        nactena.hlidej_zakladatele(start_serveru)
    # kód místnosti -> naplánované rozeslání stavu, až půjde převzít roli
    casovace = {}
    ulohy = set()

    def najdi(kod):
        mistnost = uloziste.mistnosti.get(kod.upper())
        if mistnost is None:
            raise HTTPException(404, "Hra s tímto kódem neexistuje.")
        return mistnost

    async def rozesli(mistnost):
        """kazdemu pripojenemu hraci posle jeho pohled na hru"""
        for token, sokety in list(mistnost.spojeni.items()):
            ja = mistnost.hrac_podle_tokenu(token)
            zprava = {"typ": "stav", "stav": mistnost.pohled(ja, time.time())}
            for soket in list(sokety):
                try:
                    await soket.send_json(zprava)
                except Exception:  # pylint: disable=broad-except
                    sokety.discard(soket)

    async def vyhod(sokety, text):
        """Pošle spojením `neplatne` s hláškou pro hráče a zavře je."""
        for soket in list(sokety):
            try:
                await soket.send_json({"typ": "neplatne", "zprava": text})
                await soket.close()
            except Exception:  # pylint: disable=broad-except
                # spojení se mezitím zavřelo samo, hráč už nic nečte
                pass

    def hlidej_zakladatele(mistnost):
        """Po změně spojení nebo role zapamatuje odpojení zakladatele.

        Když je zakladatel bez spojení, naplánuje rozeslání stavu na chvíli,
        kdy půjde roli převzít, ať ostatní uvidí tlačítko i bez další akce.
        """
        ted = time.time()
        mistnost.hlidej_zakladatele(ted)
        stary = casovace.pop(mistnost.kod, None)
        if stary is not None:
            stary.cancel()
        zbyva = mistnost.zbyva_do_prevzeti(ted)
        if zbyva is None:
            return
        smycka = asyncio.get_running_loop()

        def ozvi_se():
            casovace.pop(mistnost.kod, None)
            if uloziste.existuje(mistnost):
                uloha = smycka.create_task(rozesli(mistnost))
                ulohy.add(uloha)
                uloha.add_done_callback(ulohy.discard)

        # sekunda navíc: limit musí být překročený, ne jen dosažený
        casovace[mistnost.kod] = smycka.call_later(zbyva + 1, ozvi_se)

    @aplikace.get("/api/katalog")
    def api_katalog():
        return katalog()

    @aplikace.get("/api/sal-slavy")
    def api_sal_slavy():
        return uloziste.sal_slavy()

    # async: ve vlákně by dvě založení najednou mohla překročit limit a mazání
    # neaktivních místností by se srazilo s akcemi hráčů
    @aplikace.post("/api/mistnosti")
    async def zaloz(telo: Jmeno):
        # jmeno se overi driv, nez mistnost vznikne: jinak by po chybe zustala
        # v pameti prazdna a kdo by se do ni pripojil, byl by zakladatel
        with chyby_pro_http():
            jmeno = ocisti_jmeno(telo.jmeno)
            mistnost = uloziste.nova_mistnost()
            token = mistnost.pridej_hrace(jmeno)
        uloziste.uloz(mistnost)
        log.info("místnost %s: založena", mistnost.kod)
        return {"kod": mistnost.kod, "token": token}

    @aplikace.post("/api/mistnosti/{kod}/pripojit")
    async def pripoj(kod: str, telo: Jmeno):
        mistnost = najdi(kod)
        with chyby_pro_http():
            token = mistnost.pridej_hrace(telo.jmeno)
        uloziste.uloz(mistnost)
        await rozesli(mistnost)
        return {"kod": mistnost.kod, "token": token}

    @aplikace.post("/api/mistnosti/{kod}/navrat")
    async def navrat(kod: str, telo: Klic):
        """Uplatní návratový odkaz: hráč dostane nový token (SPECIFIKACE §4.5)."""
        mistnost = uloziste.mistnosti.get(kod.upper())
        try:
            if mistnost is None:
                raise ChybaHry("Odkaz neplatí. Požádej zakladatele o nový.")
            hrac, token, stare = mistnost.uplatnit_navrat(telo.klic,
                                                          time.time())
        except ChybaHry as chyba:
            raise HTTPException(404, str(chyba)) from chyba
        uloziste.uloz(mistnost)
        log.info("místnost %s: hráč se vrátil návratovým odkazem",
                 mistnost.kod)
        # starý token už neplatí: jeho spojení se dozví proč a zavřou se
        await vyhod(stare, TEXT_JINDE)
        hlidej_zakladatele(mistnost)
        await rozesli(mistnost)
        return {"kod": mistnost.kod, "token": token,
                "jmeno": mistnost.hraci[hrac]["jmeno"]}

    async def proved(mistnost: Mistnost, ja: int, zprava: dict,
                     websocket: WebSocket):
        """provede akci hrace; vraci True, pokud hrac mistnost opustil"""
        akce = zprava.get("akce")
        if akce == "opustit":
            sokety = mistnost.opustit(ja)
            # nejdřív uložit: během zavírání spojení by se neaktivní místnost
            # mohla smazat a pozdější zápis by její soubor obnovil
            if mistnost.hraci:
                uloziste.uloz(mistnost)
                hlidej_zakladatele(mistnost)
            else:
                uloziste.smaz(mistnost)
            for soket in sokety:
                await soket.close()
            return True
        if akce == "ukoncit":
            sokety = mistnost.ukoncit(ja)
            # nic se neukládá, takže se nic nezapíše ani do Sálu slávy
            uloziste.smaz(mistnost, "ukončena zakladatelem")
            casovac = casovace.pop(mistnost.kod, None)
            if casovac is not None:
                casovac.cancel()
            await vyhod(sokety, TEXT_UKONCENO)
            return True
        if akce == "odebrat":
            jmeno = zprava.get("jmeno")
            if jmeno is not None and not isinstance(jmeno, str):
                raise TypeError("jmeno neni text")
            sokety = mistnost.odebrat(ja, int(zprava["hrac"]), jmeno)
            # nejdřív uložit, pak zavírat spojení (stejně jako u `opustit`)
            uloziste.uloz(mistnost)
            hlidej_zakladatele(mistnost)
            log.info("místnost %s: zakladatel odebral hráče", mistnost.kod)
            await vyhod(sokety, TEXT_ODEBRAN)
            return False
        if akce == "vydat_navrat":
            hrac = int(zprava["hrac"])
            klic = mistnost.vydat_navrat(ja, hrac, time.time())
            uloziste.uloz(mistnost)
            log.info("místnost %s: vydán návratový odkaz", mistnost.kod)
            # klíč dostane jen zakladatel; ostatní uvidí jen záznam ve hře
            await websocket.send_json({"typ": "navrat", "hrac": hrac,
                                       "odkaz": f"/#{mistnost.kod}/{klic}"})
            return False
        if akce == "start":
            mistnost.start(ja)
        elif akce == "pokracovat":
            mistnost.pokracovat(ja, bool(zprava.get("za_vsechny")))
        elif akce == "predat":
            mistnost.predat(ja, int(zprava["hrac"]), time.time())
        elif akce == "prevzit":
            mistnost.prevzit(ja, time.time())
        else:
            zahraj(mistnost.rozehrana_hra(), ja, zprava)
        uloziste.uloz(mistnost)
        if akce == "start":
            log.info("místnost %s: hra spuštěna", mistnost.kod)
        elif akce in ("predat", "prevzit"):
            hlidej_zakladatele(mistnost)
            log.info("místnost %s: změna zakladatele", mistnost.kod)
        return False

    @aplikace.websocket("/ws/{kod}")
    async def soket(websocket: WebSocket, kod: str, token: str = ""):
        await websocket.accept()
        mistnost = uloziste.mistnosti.get(kod.upper())
        ja = mistnost.hrac_podle_tokenu(token) if mistnost else None
        if ja is None:
            await websocket.send_json({"typ": "neplatne",
                                       "zprava": TEXT_NEPLATNE})
            await websocket.close()
            return

        mistnost.spojeni.setdefault(token, set()).add(websocket)
        hlidej_zakladatele(mistnost)
        await rozesli(mistnost)
        try:
            while True:
                try:
                    # KeyError: binarni zprava, ValueError: dlouha zprava nebo
                    # nevalidni JSON, RecursionError: prilis hluboko vnoreny JSON
                    zprava = await precti_zpravu(websocket)
                    # smazaná místnost se nesmí akcí hráče znovu uložit
                    if not uloziste.existuje(mistnost):
                        await websocket.send_json({"typ": "neplatne",
                                                   "zprava": TEXT_NEPLATNE})
                        await websocket.close()
                        break
                    ja = mistnost.hrac_podle_tokenu(token)
                    if ja is None:
                        break
                    if not isinstance(zprava, dict):
                        raise TypeError("zprava neni JSON objekt")
                    odesel = await proved(mistnost, ja, zprava, websocket)
                # OverflowError: int() z nekonecna
                except (ChybaHry, KeyError, TypeError, ValueError,
                        OverflowError, RecursionError) as chyba:
                    text = str(chyba) if isinstance(chyba, ChybaHry) \
                        else "Neplatná akce."
                    await websocket.send_json({"typ": "chyba", "zprava": text})
                    continue
                if odesel:
                    break
                await rozesli(mistnost)
        except WebSocketDisconnect:
            pass
        finally:
            sokety = mistnost.spojeni.get(token)
            if sokety is not None:
                sokety.discard(websocket)
                if not sokety:
                    del mistnost.spojeni[token]
            if uloziste.existuje(mistnost):
                hlidej_zakladatele(mistnost)
                await rozesli(mistnost)

    @aplikace.get("/health")
    def zdravi():
        return {"ok": True}

    aplikace.mount("/obrazky", StaticFiles(directory=obrazky_dir), name="obrazky")
    aplikace.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @aplikace.get("/")
    def index():
        return FileResponse(WEB_DIR / "index.html")

    return aplikace

