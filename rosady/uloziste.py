"""
Úložiště místností a Sálu slávy v JSON souborech (SPECIFIKACE §3).

Vrstva repository (docs/ARCHITEKTURA.md): drží místnosti v paměti, načítá je,
atomicky zapisuje a maže, včetně těch neaktivních.
"""

import json
import logging
import secrets
import time
from pathlib import Path

from .engine import KONEC
from .mistnosti import Mistnost

ZNAKY_KODU = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # bez I a O, at se nepletou s 1 a 0
# limit serveru (SPECIFIKACE §6, návrh hodnot, KR-016)
MAX_MISTNOSTI = 50        # nejvíc místností najednou, i v lobby a dohraných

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

    def nova_mistnost(self) -> Mistnost:
        """Založí místnost; na plném serveru vyhodí PlnyServer."""
        ted = time.time()
        # jinak by dohrané hry, které se samy nemažou, limit časem zaplnily
        self.smaz_neaktivni(ted)
        if len(self.mistnosti) >= MAX_MISTNOSTI:
            raise PlnyServer("Na serveru je moc rozehraných her, "
                             "zkus to později.")
        while True:
            kod = "".join(secrets.choice(ZNAKY_KODU) for _ in range(4))
            # soubor, který se nepodařilo načíst, nová místnost nesmí přepsat
            if (kod not in self.mistnosti
                    and not self._soubor_mistnosti(kod).exists()):
                break
        mistnost = Mistnost(kod, ted)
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
