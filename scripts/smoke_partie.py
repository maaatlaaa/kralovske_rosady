#!/usr/bin/env python3
"""Smoke test běžícího serveru: jedna celá partie přes skutečný WebSocket.

Založí hru, připojí smyšlené hráče, dohraje partii náhodnými platnými tahy
a ověří, že v Sálu slávy přibyl její záznam. Kód 0 = prošlo, 1 = chyba.

Použití:
    python scripts/smoke_partie.py --url http://127.0.0.1:8000 --hracu 3
    docker exec preview-kralovske-rosady python scripts/smoke_partie.py

Jen standardní knihovna a `websockets` (je v `uvicorn[standard]`). Tokeny
hráčů se nikam nevypisují. Partie se zapíše do Sálu slávy serveru, proto
jména hráčů začínají „Smoke“.
"""

import argparse
import asyncio
import json
import random
import secrets
import sys
import urllib.error
import urllib.request

CEKANI_NA_ZPRAVU = 10   # s, odpověď serveru na jednu akci
MAX_AKCI = 2000         # pojistka proti nekonečné partii


class Chyba(Exception):
    """Smoke test neprošel; text je pro člověka a neobsahuje tokeny."""


def argumenty(argv=None):
    parser = argparse.ArgumentParser(
        description="Dohraje jednu partii proti běžícímu serveru a ověří "
                    "záznam v Sálu slávy.")
    parser.add_argument("--url", default="http://127.0.0.1:8000",
                        help="adresa serveru (výchozí %(default)s)")
    parser.add_argument("--hracu", type=int, default=3, choices=(2, 3, 4),
                        help="počet hráčů (výchozí %(default)s)")
    parser.add_argument("--seed", type=int, default=None,
                        help="seed výběru tahů (výchozí náhodný)")
    return parser.parse_args(argv)


# ------------------------------------------------------------------- REST

def http(url, cesta, telo=None):
    data = None if telo is None else json.dumps(telo).encode()
    pozadavek = urllib.request.Request(
        url + cesta, data=data,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(pozadavek, timeout=CEKANI_NA_ZPRAVU) as o:
            return json.load(o)
    except urllib.error.HTTPError as chyba:
        raise Chyba(f"{cesta}: HTTP {chyba.code}") from None
    except (urllib.error.URLError, OSError) as chyba:
        raise Chyba(f"{cesta}: server neodpovídá ({chyba})") from None


# ------------------------------------------------------------- WebSocket

class Hrac:
    """Jedno spojení: čte zprávy serveru a drží poslední stav."""

    def __init__(self, ws):
        self.ws = ws
        self.stav = None
        self.zprav = 0          # kolik zpráv `stav` nebo `chyba` přišlo
        self.chyb = 0
        self.posledni_chyba = None
        self.zmena = asyncio.Event()

    async def cti(self):
        async for text in self.ws:
            zprava = json.loads(text)
            if zprava["typ"] == "stav":
                self.stav = zprava["stav"]
            elif zprava["typ"] == "chyba":
                self.chyb += 1
                self.posledni_chyba = zprava["zprava"]
            else:
                self.chyb += 1
                self.posledni_chyba = f"{zprava['typ']}: {zprava.get('zprava')}"
            self.zprav += 1
            self.zmena.set()

    async def pockej(self, vic_nez):
        """Počká, až přijde víc než `vic_nez` zpráv."""
        async def smycka():
            while self.zprav <= vic_nez:
                self.zmena.clear()
                await self.zmena.wait()
        try:
            await asyncio.wait_for(smycka(), CEKANI_NA_ZPRAVU)
        except TimeoutError:
            raise Chyba("server neposlal stav včas") from None


async def proved(hraci, kdo, akce):
    """Pošle akci a počká, až nový stav dostanou všichni hráči."""
    pred = [h.zprav for h in hraci]
    chyb_pred = [h.chyb for h in hraci]
    await hraci[kdo].ws.send(json.dumps(akce))
    for hrac, pocet, chyb in zip(hraci, pred, chyb_pred):
        await hrac.pockej(pocet)
        if hrac.chyb != chyb:
            raise Chyba(f"server odmítl {akce['akce']}: {hrac.posledni_chyba}")


def vyber_akci(hraci, rng):
    """Vrátí (index hráče, akce) pro další krok, nebo None po konci hry."""
    hra = hraci[0].stav["hra"]
    faze = hra["faze"]
    if faze == "konec":
        return None
    if faze == "tah":
        kdo = hra["na_tahu"]
        moje = hraci[kdo].stav["hra"]
        otevrene = [s for s, uzavreny in enumerate(moje["uzavrene"])
                    if not uzavreny]
        return kdo, {"akce": "vyloz",
                     "karta": rng.randrange(len(moje["ruka"])),
                     "sloupec": rng.choice(otevrene)}
    if faze == "volba":
        volba = hra["volba"]
        kdo = volba["hrac"]
        if volba["typ"] == "prevlek":
            ruka = hraci[kdo].stav["hra"]["ruka"]
            return kdo, {"akce": "prevlek",
                         "karta": rng.choice([None, *range(len(ruka))])}
        jine = [s for s in range(len(hra["sloupce"])) if s != volba["sloupec"]]
        return kdo, {"akce": "zradce", "sloupec": rng.choice([None, *jine])}
    if faze == "vyhodnoceni":
        zakladatel = hraci[0].stav["zakladatel_index"]
        return zakladatel, {"akce": "pokracovat", "za_vsechny": True}
    raise Chyba(f"nečekaná fáze hry {faze!r}")


async def partie(url, jmena, rng):
    from websockets.asyncio.client import connect  # pylint: disable=import-outside-toplevel

    zalozeni = http(url, "/api/mistnosti", {"jmeno": jmena[0]})
    kod, tokeny = zalozeni["kod"], [zalozeni["token"]]
    for jmeno in jmena[1:]:
        tokeny.append(http(url, f"/api/mistnosti/{kod}/pripojit",
                           {"jmeno": jmeno})["token"])

    ws_url = "ws" + url[len("http"):]
    hraci, ctenari = [], []
    try:
        for token in tokeny:
            try:
                ws = await connect(f"{ws_url}/ws/{kod}?token={token}")
            except Exception as chyba:  # pylint: disable=broad-except
                # text výjimky může obsahovat adresu s tokenem
                raise Chyba(f"WebSocket se nepřipojil ({type(chyba).__name__})"
                            ) from None
            hrac = Hrac(ws)
            hraci.append(hrac)
            ctenari.append(asyncio.create_task(hrac.cti()))
            await hrac.pockej(0)
        # stavy po připojení posledních hráčů
        for hrac in hraci:
            while not hrac.stav or len(
                    [h for h in hrac.stav["hraci"] if h["pripojen"]]) < len(jmena):
                await hrac.pockej(hrac.zprav)

        await proved(hraci, 0, {"akce": "start"})
        akci = 1
        while (krok := vyber_akci(hraci, rng)) is not None:
            if akci >= MAX_AKCI:
                raise Chyba("partie se nedohrála")
            await proved(hraci, *krok)
            akci += 1
        return kod, akci, hraci[0].stav["hra"]["poradi"]
    except Chyba:
        raise
    except Exception as chyba:  # pylint: disable=broad-except
        text = f"{type(chyba).__name__}: {chyba}"
        for token in tokeny:
            text = text.replace(token, "…")
        raise Chyba(f"nečekaná chyba ({text})") from None
    finally:
        for ctenar in ctenari:
            ctenar.cancel()
        for hrac in hraci:
            await hrac.ws.close()


def smoke(url, pocet, rng):
    url = url.rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise Chyba("--url musí začínat http:// nebo https://")
    if http(url, "/health") != {"ok": True}:
        raise Chyba("/health nevrací {\"ok\": true}")
    pred = http(url, "/api/sal-slavy")

    znacka = secrets.token_hex(2)
    jmena = [f"Smoke {znacka} {i + 1}" for i in range(pocet)]
    kod, akci, poradi = asyncio.run(partie(url, jmena, rng))

    ocekavany = [{"jmeno": jmena[p["hrac"]], "body": p["body"]}
                 for p in poradi]
    po = http(url, "/api/sal-slavy")
    nove = [z for z in po if z not in pred]
    nase = [z for z in nove if z.get("poradi") == ocekavany]
    if len(nase) != 1:
        raise Chyba(f"v Sálu slávy má partie {len(nase)} záznamů místo 1")
    return (f"OK: partie {kod} pro {pocet} hráče dohrána ({akci} akcí), "
            f"v Sálu slávy právě jednou, vítěz {ocekavany[0]['jmeno']} "
            f"({ocekavany[0]['body']} b.)")


def main(argv=None):
    args = argumenty(argv)
    rng = random.Random(args.seed)
    try:
        print(smoke(args.url, args.hracu, rng))
    except Chyba as chyba:
        print(f"CHYBA: {chyba}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
