"""
Místnost s hráči: tokeny, role zakladatele a pravidla lobby.

Vrstva service (docs/ARCHITEKTURA.md): nezná web ani soubory a aktuální čas
dostává zvenku, takže jde testovat bez serveru. Texty výjimek jsou pro hráče.
"""

import secrets
import unicodedata

from .engine import ChybaHry, Hra
from .karty import MAX_HRACU, MIN_HRACU

# neaktivni mistnosti se po teto dobe smazou
MAX_STARI_MISTNOSTI = 14 * 24 * 3600
# řídicí a formátovací znaky Unicode se ze jména mažou (SPECIFIKACE §4.2)
NEVIDITELNE_KATEGORIE = ("Cc", "Cf")


class NeplatneJmeno(ChybaHry):
    """Ze jména po očištění nic nezbylo."""


def ocisti_jmeno(jmeno: str) -> str:
    """Upraví zadané jméno na to, pod kterým bude hráč v místnosti."""
    # nejdřív mezery: tabulátor a konec řádku jsou taky Cc, ale oddělují slova
    jmeno = " ".join(jmeno.split())
    jmeno = "".join(znak for znak in jmeno
                    if unicodedata.category(znak) not in NEVIDITELNE_KATEGORIE)
    # po smazání můžou zbýt mezery na kraji nebo dvě vedle sebe
    jmeno = " ".join(jmeno.split())
    if not jmeno:
        raise NeplatneJmeno("Zadej jméno.")
    return jmeno


class Mistnost:
    """mistnost s hraci; pred startem je hra None (lobby)"""

    def __init__(self, kod: str, zmeneno: float):
        self.kod = kod
        self.hraci = []          # [{"jmeno", "token"}]
        self.hra = None
        self.zapsano_do_salu = False
        self.zmeneno = zmeneno
        # token -> set otevřených spojení; plní je server, místnost je nepoužívá
        # k ničemu jinému než k příznaku „připojen“
        self.spojeni = {}

    def hrac_podle_tokenu(self, token: str | None) -> int | None:
        # compare_digest umi retezce jen v ASCII, na cizim textu by spadl,
        # proto se porovnavaji bajty
        zadany = (token or "").encode("utf-8")
        for i, hrac in enumerate(self.hraci):
            if secrets.compare_digest(hrac["token"].encode("utf-8"), zadany):
                return i
        return None

    def je_zakladatel(self, ja: int) -> bool:
        """Zakladatel je první hráč v pořadí; po jeho odchodu další v pořadí."""
        return ja == 0

    def je_neaktivni(self, ted: float) -> bool:
        """Jestli se místnost nezměnila tak dlouho, že se má smazat."""
        return ted - self.zmeneno > MAX_STARI_MISTNOSTI

    def pridej_hrace(self, jmeno: str) -> str:
        """Přidá hráče na konec pořadí a vrátí jeho nový token."""
        jmeno = ocisti_jmeno(jmeno)
        if self.hra is not None:
            raise ChybaHry("Hra už začala.")
        if len(self.hraci) >= MAX_HRACU:
            raise ChybaHry(f"Hra je plná (max. {MAX_HRACU} hráčů).")
        if any(h["jmeno"].lower() == jmeno.lower() for h in self.hraci):
            raise ChybaHry("Hráč s tímto jménem už ve hře je.")
        token = secrets.token_urlsafe(16)
        self.hraci.append({"jmeno": jmeno, "token": token})
        return token

    # ------------------------------------------------------- akce hráčů

    def start(self, ja: int) -> None:
        if not self.je_zakladatel(ja):
            raise ChybaHry("Hru může spustit jen ten, kdo ji založil.")
        if self.hra is not None:
            raise ChybaHry("Hra už běží.")
        self.hra = Hra([h["jmeno"] for h in self.hraci])

    def opustit(self, ja: int) -> set:
        """Odebere hráče z lobby a vrátí jeho spojení, aby šla zavřít."""
        if self.hra is not None:
            raise ChybaHry("Rozehranou hru nelze opustit.")
        token = self.hraci[ja]["token"]
        del self.hraci[ja]
        return self.spojeni.pop(token, set())

    def rozehrana_hra(self) -> Hra:
        """Hra pro herní akci; v lobby ji akce odmítne."""
        if self.hra is None:
            raise ChybaHry("Hra ještě nezačala.")
        return self.hra

    def pokracovat(self, ja: int, za_vsechny: bool) -> None:
        """Potvrdí výsledky kola; za všechny to smí jen zakladatel."""
        hra = self.rozehrana_hra()
        if za_vsechny and not self.je_zakladatel(ja):
            raise ChybaHry("Za všechny může pokračovat jen zakladatel.")
        hra.pokracovat(ja, za_vsechny)

    # ---------------------------------------------------- pohled a data

    def pohled(self, ja: int) -> dict:
        data = {
            "kod": self.kod,
            "ja": ja,
            "zakladatel": self.je_zakladatel(ja),
            "hraci": [{"jmeno": h["jmeno"],
                       "pripojen": bool(self.spojeni.get(h["token"]))}
                      for h in self.hraci],
            "min_hracu": MIN_HRACU,
            "max_hracu": MAX_HRACU,
            "hra": self.hra.pohled(ja) if self.hra else None,
        }
        return data

    def do_slovniku(self) -> dict:
        return {"kod": self.kod, "hraci": self.hraci, "zmeneno": self.zmeneno,
                "zapsano_do_salu": self.zapsano_do_salu,
                "hra": self.hra.do_slovniku() if self.hra else None}

    @classmethod
    def ze_slovniku(cls, data: dict) -> "Mistnost":
        """Obnoví místnost; na nečekaný tvar dat vyhodí výjimku."""
        mistnost = cls(data["kod"], data["zmeneno"])
        mistnost.hraci = data["hraci"]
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
