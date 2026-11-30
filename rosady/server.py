"""
Webový server Královských rošád.

Spuštění:  uvicorn rosady.server:vytvor_aplikaci --factory --host 0.0.0.0

Hráči se připojují přes prohlížeč. Každá hra má místnost s krátkým kódem,
hráč dostane tajný token (uložený v prohlížeči), díky kterému se může po
výpadku nebo zavření prohlížeče vrátit do hry. Stav místností se ukládá do
složky DATA_DIR, takže restart serveru hru nepřeruší.
"""

import json
import logging
import os
import secrets
import time
import unicodedata
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import obrazky
from .engine import KONEC, ChybaHry, Hra
from .karty import MAX_HRACU, MIN_HRACU, katalog
from .logy import nastav_logy

KOREN = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", KOREN / "data"))
OBRAZKY_DIR = Path(os.environ.get("OBRAZKY_DIR", KOREN / "data" / "obrazky"))
WEB_DIR = KOREN / "web"
# neaktivni mistnosti se po teto dobe smazou
MAX_STARI_MISTNOSTI = 14 * 24 * 3600

ZNAKY_KODU = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # bez I a O, at se nepletou s 1 a 0
# řídicí a formátovací znaky Unicode se ze jména mažou (SPECIFIKACE §4.2)
NEVIDITELNE_KATEGORIE = ("Cc", "Cf")
# limity serveru (SPECIFIKACE §6, návrh hodnot, KR-016)
MAX_BAJTU_ZPRAVY = 4096   # nejdelší zpráva od hráče
MAX_MISTNOSTI = 50        # nejvíc místností najednou, i v lobby a dohraných

TEXT_NEPLATNE = "Do této hry nepatříš nebo už neexistuje."
SMAZANA_NEAKTIVNI = "smazána po 14 dnech beze změny"   # hláška do logu
# co vyhodí čtení souboru, který je poškozený nebo má nečekaný tvar
CHYBY_OBSAHU = (ValueError, KeyError, TypeError, AttributeError, IndexError,
                OverflowError, RecursionError)

log = logging.getLogger("rosady")


class PlnyServer(Exception):
    """Další místnost už založit nejde; text výjimky je pro hráče."""


def zapis_atomicky(soubor: Path, text: str):
    """Zapíše přes dočasný soubor a přejmenování, ať nezůstane napůl zapsaný."""
    docasny = soubor.with_suffix(".tmp")
    docasny.write_text(text, "utf-8")
    docasny.replace(soubor)


def je_misto_v_poradi(misto) -> bool:
    return (isinstance(misto, dict) and isinstance(misto.get("jmeno"), str)
            and type(misto.get("body")) is int)


def je_zaznam_salu(zaznam) -> bool:
    """Jestli má záznam Sálu slávy tvar, se kterým počítá web (SPECIFIKACE §3.3)."""
    if not isinstance(zaznam, dict) or not isinstance(zaznam.get("datum"), str):
        return False
    poradi = zaznam.get("poradi")
    if not isinstance(poradi, list) or not poradi:
        return False
    return all(je_misto_v_poradi(misto) for misto in poradi)


class Mistnost:
    """mistnost s hraci; pred startem je hra None (lobby)"""

    def __init__(self, kod):
        self.kod = kod
        self.hraci = []          # [{"jmeno", "token"}]
        self.hra = None
        self.zapsano_do_salu = False
        self.zmeneno = time.time()
        self.spojeni = {}        # token -> set(WebSocket)

    def hrac_podle_tokenu(self, token):
        # compare_digest umi retezce jen v ASCII, na cizim textu by spadl,
        # proto se porovnavaji bajty
        zadany = (token or "").encode("utf-8")
        for i, hrac in enumerate(self.hraci):
            if secrets.compare_digest(hrac["token"].encode("utf-8"), zadany):
                return i
        return None

    def je_neaktivni(self, ted: float) -> bool:
        """Jestli se místnost nezměnila tak dlouho, že se má smazat."""
        return ted - self.zmeneno > MAX_STARI_MISTNOSTI

    def pohled(self, ja):
        zakladatel = ja == 0
        data = {
            "kod": self.kod,
            "ja": ja,
            "zakladatel": zakladatel,
            "hraci": [{"jmeno": h["jmeno"],
                       "pripojen": bool(self.spojeni.get(h["token"]))}
                      for h in self.hraci],
            "min_hracu": MIN_HRACU,
            "max_hracu": MAX_HRACU,
            "hra": self.hra.pohled(ja) if self.hra else None,
        }
        return data

    def do_slovniku(self):
        return {"kod": self.kod, "hraci": self.hraci, "zmeneno": self.zmeneno,
                "zapsano_do_salu": self.zapsano_do_salu,
                "hra": self.hra.do_slovniku() if self.hra else None}

    @classmethod
    def ze_slovniku(cls, data):
        """Obnoví místnost; na nečekaný tvar dat vyhodí jednu z CHYBY_OBSAHU."""
        mistnost = cls(data["kod"])
        mistnost.hraci = data["hraci"]
        mistnost.zmeneno = data["zmeneno"]
        mistnost.zapsano_do_salu = data.get("zapsano_do_salu", False)
        if data["hra"] is not None:
            mistnost.hra = Hra.ze_slovniku(data["hra"])
        mistnost._over_tvar()
        return mistnost

    def _over_tvar(self):
        """Odmítne načtená data, se kterými by server spadl až za běhu."""
        if not isinstance(self.kod, str) or not isinstance(self.hraci, list):
            raise TypeError("kód musí být řetězec a hráči pole")
        for hrac in self.hraci:
            if not (isinstance(hrac["jmeno"], str)
                    and isinstance(hrac["token"], str)):
                raise TypeError("jméno a token hráče musí být řetězce")
        if type(self.zmeneno) not in (int, float):
            raise TypeError("čas změny musí být číslo")
        # pohled čte většinu stavu hry, takže chybějící údaj se ukáže už tady
        for ja in range(len(self.hraci)):
            self.pohled(ja)


class Uloziste:
    """mistnosti v pameti + jejich ukladani do JSON souboru"""

    def __init__(self, slozka):
        self.slozka = Path(slozka)
        self.slozka_mistnosti = self.slozka / "mistnosti"
        self.soubor_salu = self.slozka / "sal_slavy.json"
        self.slozka_mistnosti.mkdir(parents=True, exist_ok=True)
        self.mistnosti = {}
        self._nacti()

    def _nacti(self):
        for soubor in self.slozka_mistnosti.glob("*.json"):
            try:
                mistnost = Mistnost.ze_slovniku(json.loads(soubor.read_text("utf-8")))
                # příliš velké číslo v čase změny spadne až při porovnání
                neaktivni = mistnost.je_neaktivni(time.time())
            except CHYBY_OBSAHU as chyba:
                # text výjimky se neloguje, může v něm být obsah souboru
                log.warning("místnost %s: soubor nelze načíst (%s)",
                            soubor.stem, type(chyba).__name__)
                continue
            if neaktivni:
                # maže se přečtený soubor: u kopie se stejným kódem by smazání
                # podle kódu vzalo i ten platný
                soubor.unlink()
                log.info("místnost %s: %s", mistnost.kod, SMAZANA_NEAKTIVNI)
                continue
            self.mistnosti[mistnost.kod] = mistnost

    def smaz_neaktivni(self, ted: float):
        """Smaže místnosti, které se k času `ted` 14 dní nezměnily."""
        for mistnost in list(self.mistnosti.values()):
            if mistnost.je_neaktivni(ted):
                self.smaz(mistnost, SMAZANA_NEAKTIVNI)

    def nova_mistnost(self):
        """Založí místnost; na plném serveru vyhodí PlnyServer."""
        # jinak by dohrané hry, které se samy nemažou, limit časem zaplnily
        self.smaz_neaktivni(time.time())
        if len(self.mistnosti) >= MAX_MISTNOSTI:
            raise PlnyServer("Na serveru je moc rozehraných her, "
                             "zkus to později.")
        while True:
            kod = "".join(secrets.choice(ZNAKY_KODU) for _ in range(4))
            # soubor, který se nepodařilo načíst, nová místnost nesmí přepsat
            if (kod not in self.mistnosti
                    and not self._soubor_mistnosti(kod).exists()):
                break
        mistnost = Mistnost(kod)
        self.mistnosti[kod] = mistnost
        return mistnost

    def _soubor_mistnosti(self, kod) -> Path:
        return self.slozka_mistnosti / f"{kod}.json"

    def _zapis_mistnost(self, mistnost):
        zapis_atomicky(self._soubor_mistnosti(mistnost.kod),
                       json.dumps(mistnost.do_slovniku(), ensure_ascii=False))

    def uloz(self, mistnost):
        mistnost.zmeneno = time.time()
        self._zapis_mistnost(mistnost)
        if (mistnost.hra and mistnost.hra.faze == KONEC
                and not mistnost.zapsano_do_salu):
            self._zapis_do_salu(mistnost)

    def existuje(self, mistnost) -> bool:
        """Jestli je tahle místnost pořád na serveru (mohla se mezitím smazat)."""
        return self.mistnosti.get(mistnost.kod) is mistnost

    def smaz(self, mistnost, udalost="smazána"):
        self.mistnosti.pop(mistnost.kod, None)
        self._soubor_mistnosti(mistnost.kod).unlink(missing_ok=True)
        log.info("místnost %s: %s", mistnost.kod, udalost)

    def sal_slavy(self):
        """Záznamy pro web; co je poškozené, vynechá a zapíše chybu do logu."""
        zaznamy = self._precti_sal()
        if zaznamy is None:
            return []
        platne = [zaznam for zaznam in zaznamy if je_zaznam_salu(zaznam)]
        if len(platne) < len(zaznamy):
            log.error("Sál slávy: vynechané záznamy nečekaného tvaru: %d",
                      len(zaznamy) - len(platne))
        return platne

    def _precti_sal(self) -> list | None:
        """Celý obsah Sálu slávy; None, když je soubor poškozený."""
        if not self.soubor_salu.exists():
            return []
        try:
            zaznamy = json.loads(self.soubor_salu.read_text("utf-8"))
            if not isinstance(zaznamy, list):
                raise TypeError("Sál slávy musí být pole")
        except (OSError, *CHYBY_OBSAHU) as chyba:
            # jen druh chyby, v textu výjimky můžou být jména hráčů
            log.error("Sál slávy: soubor nelze načíst (%s)",
                      type(chyba).__name__)
            return None
        return zaznamy

    def _zapis_do_salu(self, mistnost):
        hra = mistnost.hra
        # včetně záznamů nečekaného tvaru, zápis nesmí nic zahodit
        zaznamy = self._precti_sal()
        if zaznamy is None:
            # poškozený soubor se nepřepisuje, přišlo by se o dřívější hry;
            # příznak zůstane vypnutý, ať je poznat, že hra v Sálu chybí
            log.error("místnost %s: hra skončila, ale do Sálu slávy se "
                      "nezapsala", mistnost.kod)
            return
        zaznamy.append({
            "datum": time.strftime("%Y-%m-%d %H:%M"),
            "poradi": [{"jmeno": hra.hraci[p["hrac"]]["jmeno"],
                        "body": p["body"]} for p in hra.poradi],
        })
        zapis_atomicky(self.soubor_salu,
                       json.dumps(zaznamy, ensure_ascii=False, indent=1))
        mistnost.zapsano_do_salu = True
        self._zapis_mistnost(mistnost)
        log.info("místnost %s: hra skončila", mistnost.kod)


# ------------------------------------------------------------------ API

class Jmeno(BaseModel):
    jmeno: str = Field(min_length=1, max_length=20)


def ocisti_jmeno(jmeno):
    # nejdřív mezery: tabulátor a konec řádku jsou taky Cc, ale oddělují slova
    jmeno = " ".join(jmeno.split())
    jmeno = "".join(znak for znak in jmeno
                    if unicodedata.category(znak) not in NEVIDITELNE_KATEGORIE)
    # po smazání můžou zbýt mezery na kraji nebo dvě vedle sebe
    jmeno = " ".join(jmeno.split())
    if not jmeno:
        raise HTTPException(400, "Zadej jméno.")
    return jmeno


async def precti_zpravu(websocket: WebSocket):
    """Přečte textovou zprávu hráče; delší než limit odmítne dřív, než ji rozebere."""
    text = await websocket.receive_text()
    if len(text.encode("utf-8")) > MAX_BAJTU_ZPRAVY:
        raise ValueError("zpráva je delší než limit")
    return json.loads(text)


def vytvor_aplikaci(data_dir=DATA_DIR, obrazky_dir=OBRAZKY_DIR,
                    priprav_obrazky=True):
    nastav_logy()
    if priprav_obrazky:
        obrazky.priprav(KOREN / "zdroje" / "obrazky", obrazky_dir)

    aplikace = FastAPI(title="Královské rošády")
    uloziste = Uloziste(data_dir)
    aplikace.state.uloziste = uloziste

    def najdi(kod):
        mistnost = uloziste.mistnosti.get(kod.upper())
        if mistnost is None:
            raise HTTPException(404, "Hra s tímto kódem neexistuje.")
        return mistnost

    async def rozesli(mistnost):
        """kazdemu pripojenemu hraci posle jeho pohled na hru"""
        for token, sokety in list(mistnost.spojeni.items()):
            ja = mistnost.hrac_podle_tokenu(token)
            zprava = {"typ": "stav", "stav": mistnost.pohled(ja)}
            for soket in list(sokety):
                try:
                    await soket.send_json(zprava)
                except Exception:  # pylint: disable=broad-except
                    sokety.discard(soket)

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
        jmeno = ocisti_jmeno(telo.jmeno)
        try:
            mistnost = uloziste.nova_mistnost()
        except PlnyServer as chyba:
            raise HTTPException(503, str(chyba)) from chyba
        token = secrets.token_urlsafe(16)
        mistnost.hraci.append({"jmeno": jmeno, "token": token})
        uloziste.uloz(mistnost)
        log.info("místnost %s: založena", mistnost.kod)
        return {"kod": mistnost.kod, "token": token}

    @aplikace.post("/api/mistnosti/{kod}/pripojit")
    async def pripoj(kod: str, telo: Jmeno):
        mistnost = najdi(kod)
        jmeno = ocisti_jmeno(telo.jmeno)
        if mistnost.hra is not None:
            raise HTTPException(409, "Hra už začala.")
        if len(mistnost.hraci) >= MAX_HRACU:
            raise HTTPException(409, f"Hra je plná (max. {MAX_HRACU} hráčů).")
        if any(h["jmeno"].lower() == jmeno.lower() for h in mistnost.hraci):
            raise HTTPException(409, "Hráč s tímto jménem už ve hře je.")
        token = secrets.token_urlsafe(16)
        mistnost.hraci.append({"jmeno": jmeno, "token": token})
        uloziste.uloz(mistnost)
        await rozesli(mistnost)
        return {"kod": mistnost.kod, "token": token}

    async def proved(mistnost, ja, zprava):
        """provede akci hrace; vraci True, pokud hrac mistnost opustil"""
        akce = zprava.get("akce")
        hra = mistnost.hra
        if akce == "start":
            if ja != 0:
                raise ChybaHry("Hru může spustit jen ten, kdo ji založil.")
            if hra is not None:
                raise ChybaHry("Hra už běží.")
            mistnost.hra = Hra([h["jmeno"] for h in mistnost.hraci])
        elif akce == "opustit":
            if hra is not None:
                raise ChybaHry("Rozehranou hru nelze opustit.")
            token = mistnost.hraci[ja]["token"]
            del mistnost.hraci[ja]
            sokety = mistnost.spojeni.pop(token, set())
            # nejdřív uložit: během zavírání spojení by se neaktivní místnost
            # mohla smazat a pozdější zápis by její soubor obnovil
            if mistnost.hraci:
                uloziste.uloz(mistnost)
            else:
                uloziste.smaz(mistnost)
            for soket in sokety:
                await soket.close()
            return True
        elif hra is None:
            raise ChybaHry("Hra ještě nezačala.")
        elif akce == "vyloz":
            hra.vyloz(ja, int(zprava["karta"]), int(zprava["sloupec"]))
        elif akce == "prevlek":
            karta = zprava.get("karta")
            hra.prevlek(ja, None if karta is None else int(karta))
        elif akce == "zradce":
            sloupec = zprava.get("sloupec")
            hra.zradce(ja, None if sloupec is None else int(sloupec))
        elif akce == "pokracovat":
            za_vsechny = bool(zprava.get("za_vsechny"))
            if za_vsechny and ja != 0:
                raise ChybaHry("Za všechny může pokračovat jen zakladatel.")
            hra.pokracovat(ja, za_vsechny)
        else:
            raise ChybaHry("Neznámá akce.")
        uloziste.uloz(mistnost)
        if akce == "start":
            log.info("místnost %s: hra spuštěna", mistnost.kod)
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
                    odesel = await proved(mistnost, ja, zprava)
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

