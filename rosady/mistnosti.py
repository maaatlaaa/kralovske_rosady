"""
Místnost s hráči: tokeny, role zakladatele a pravidla lobby.

Vrstva service (docs/ARCHITEKTURA.md): nezná web ani soubory a aktuální čas
dostává zvenku, takže jde testovat bez serveru. Texty výjimek jsou pro hráče.
"""

import hashlib
import secrets
import unicodedata

from .engine import ChybaHry, Hra
from .karty import MAX_HRACU, MIN_HRACU

# neaktivni mistnosti se po teto dobe smazou
MAX_STARI_MISTNOSTI = 14 * 24 * 3600
# řídicí a formátovací znaky Unicode se ze jména mažou (SPECIFIKACE §4.2)
NEVIDITELNE_KATEGORIE = ("Cc", "Cf")
# jak dlouho (s) musí být zakladatel bez spojení, než roli může převzít jiný
ODPOJENI_ZAKLADATELE = 600
# jak dlouho (s) platí návratový odkaz (SPECIFIKACE §4.5, rozhodnutí 2026-11-29)
PLATNOST_NAVRATU = 24 * 3600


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


def hash_klice(klic: str) -> str:
    """SHA-256 návratového klíče v hex; samotný klíč se nikam neukládá."""
    # surrogatepass: ani nesmyslný text od klienta nesmí shodit server
    return hashlib.sha256(klic.encode("utf-8", "surrogatepass")).hexdigest()


class Mistnost:
    """mistnost s hraci; pred startem je hra None (lobby)"""

    def __init__(self, kod: str, zmeneno: float):
        self.kod = kod
        self.hraci = []          # [{"jmeno", "token"}]
        self.hra = None
        self.zapsano_do_salu = False
        self.zmeneno = zmeneno
        # index zakladatele v `hraci` (SPECIFIKACE §3.1)
        self.zakladatel = 0
        # návratové odkazy: {"<index hráče>": {"hash", "plati_do"}} (§3.1)
        self.navraty = {}
        # od kdy zakladatel nemá žádné spojení; drží se jen v paměti, nastavuje
        # ho `hlidej_zakladatele` (None = připojený nebo ještě nesledovaný)
        self.zakladatel_bez_spojeni_od = None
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
        """Jestli má hráč s indexem `ja` roli zakladatele."""
        return ja == self.zakladatel

    def zakladatel_pripojen(self) -> bool:
        if not self.hraci:
            return False
        return bool(self.spojeni.get(self.hraci[self.zakladatel]["token"]))

    def hlidej_zakladatele(self, ted: float) -> None:
        """Zapamatuje si, od kdy je zakladatel bez spojení.

        Server ji volá po každé změně spojení nebo role. Dokud je zakladatel
        připojený, čas se nedrží; po odpojení se počítá od prvního volání
        (po restartu serveru tedy od jeho startu).
        """
        if self.zakladatel_pripojen():
            self.zakladatel_bez_spojeni_od = None
        elif self.zakladatel_bez_spojeni_od is None:
            self.zakladatel_bez_spojeni_od = ted

    def lze_prevzit(self, ted: float | None) -> bool:
        """Jestli je zakladatel bez spojení déle než `ODPOJENI_ZAKLADATELE`."""
        if ted is None or self.zakladatel_pripojen():
            return False
        od = self.zakladatel_bez_spojeni_od
        return od is not None and ted - od > ODPOJENI_ZAKLADATELE

    def zbyva_do_prevzeti(self, ted: float) -> float | None:
        """Za kolik sekund půjde roli převzít; None, když se nečeká."""
        if self.zakladatel_pripojen() or self.zakladatel_bez_spojeni_od is None:
            return None
        return max(0.0, self.zakladatel_bez_spojeni_od
                   + ODPOJENI_ZAKLADATELE - ted)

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
        # první kolo začíná zakladatel (README, Pravidla) a engine začíná
        # hráčem s indexem 0: po předání role v lobby se pořadí otočí tak,
        # aby zakladatel byl první a ostatní šli dál ve stejném sledu
        poradi = self.hraci[ja:] + self.hraci[:ja]
        self.hra = Hra([h["jmeno"] for h in poradi])
        self.hraci = poradi
        self.zakladatel = 0

    def opustit(self, ja: int) -> set:
        """Odebere hráče z lobby a vrátí jeho spojení, aby šla zavřít."""
        if self.hra is not None:
            raise ChybaHry("Rozehranou hru nelze opustit.")
        return self._odeber(ja)

    def odebrat(self, ja: int, hrac: int, jmeno: str | None = None) -> set:
        """Zakladatel odebere jiného hráče z lobby; vrátí jeho spojení.

        `jmeno` (nepovinné) chrání před odebráním někoho jiného: když se
        mezi kliknutím a doručením seznam posunul (někdo odešel), index už
        ukazuje na jiného hráče a akce se odmítne.
        """
        if not self.je_zakladatel(ja):
            raise ChybaHry("Hráče může odebrat jen zakladatel.")
        if self.hra is not None:
            raise ChybaHry("Z rozehrané hry nejde nikoho odebrat.")
        self._over_index(hrac)
        if hrac == ja:
            raise ChybaHry("Sebe neodebereš, na to je tlačítko Opustit.")
        if jmeno is not None and self.hraci[hrac]["jmeno"] != jmeno:
            raise ChybaHry("Seznam hráčů se mezitím změnil, zkus to znovu.")
        return self._odeber(hrac)

    def ukoncit(self, ja: int) -> set:
        """Zakladatel ukončí hru v jakékoli fázi; vrátí všechna spojení.

        Místnost samotnou smaže server, tady se jen ověří oprávnění.
        """
        if not self.je_zakladatel(ja):
            raise ChybaHry("Hru může ukončit jen zakladatel.")
        sokety = set()
        for spojeni_hrace in self.spojeni.values():
            sokety |= spojeni_hrace
        self.spojeni = {}
        return sokety

    def _over_index(self, hrac) -> None:
        if (isinstance(hrac, bool) or not isinstance(hrac, int)
                or not 0 <= hrac < len(self.hraci)):
            raise ChybaHry("Takový hráč ve hře není.")

    def _odeber(self, index: int) -> set:
        """Odebere hráče z lobby a vrátí jeho spojení, aby šla zavřít."""
        token = self.hraci[index]["token"]
        del self.hraci[index]
        # indexy za odcházejícím se posunou o jedno dopředu; odejde-li sám
        # zakladatel, na jeho index se posune další hráč v pořadí
        if index < self.zakladatel:
            self.zakladatel -= 1
        elif index == self.zakladatel:
            self.zakladatel_bez_spojeni_od = None
            if self.zakladatel >= len(self.hraci):
                self.zakladatel = 0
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

    def predat(self, ja: int, hrac: int, ted: float) -> None:
        """Zakladatel předá roli jinému hráči místnosti (v lobby i ve hře)."""
        if not self.je_zakladatel(ja):
            raise ChybaHry("Roli může předat jen zakladatel.")
        self._over_index(hrac)
        if hrac == ja:
            raise ChybaHry("Zakladatel už jsi ty.")
        self._zmen_zakladatele(hrac, ted)
        self._zaznam(f"{self.hraci[ja]['jmeno']} předal(a) roli zakladatele "
                     f"hráči {self.hraci[hrac]['jmeno']}.")

    def prevzit(self, ja: int, ted: float) -> None:
        """Převezme roli zakladatele, který je dlouho bez spojení."""
        if self.je_zakladatel(ja):
            raise ChybaHry("Zakladatel už jsi ty.")
        if not self.lze_prevzit(ted):
            raise ChybaHry("Zakladatel tu byl nedávno, roli zatím převzít "
                           "nejde.")
        self._zmen_zakladatele(ja, ted)
        self._zaznam(f"{self.hraci[ja]['jmeno']} převzal(a) roli zakladatele.")

    def vydat_navrat(self, ja: int, hrac: int, ted: float) -> str:
        """Zakladatel vydá odpojenému hráči návratový klíč a vrátí ho.

        Uloží se jen hash klíče s platností; předchozí odkaz hráče přestane
        platit. Klíč server pošle jen zakladateli (SPECIFIKACE §4.5).
        """
        if not self.je_zakladatel(ja):
            raise ChybaHry("Návratový odkaz může vydat jen zakladatel.")
        if self.hra is None:
            raise ChybaHry("Návratový odkaz jde vydat až v rozehrané hře.")
        self._over_index(hrac)
        if hrac == ja:
            raise ChybaHry("Sám sobě odkaz nevydáš.")
        if self.spojeni.get(self.hraci[hrac]["token"]):
            raise ChybaHry(f"{self.hraci[hrac]['jmeno']} je připojený(á), "
                           "odkaz nepotřebuje.")
        self._smaz_prosle_navraty(ted)
        klic = secrets.token_urlsafe(16)
        self.navraty[str(hrac)] = {"hash": hash_klice(klic),
                                   "plati_do": ted + PLATNOST_NAVRATU}
        self._zaznam("Zakladatel vydal návratový odkaz pro "
                     f"{self.hraci[hrac]['jmeno']}.")
        return klic

    def uplatnit_navrat(self, klic: str, ted: float) -> tuple[int, str, set]:
        """Vymění platný návratový klíč za nový token hráče.

        Vrátí index hráče, nový token a spojení se starým tokenem, aby je
        server mohl zavřít. Neplatný, prošlý nebo použitý klíč vyhodí
        `ChybaHry`; klíč jde použít jen jednou.
        """
        self._smaz_prosle_navraty(ted)
        zadany = hash_klice(klic).encode("ascii")
        hrac = None
        for index, navrat in self.navraty.items():
            if secrets.compare_digest(navrat["hash"].encode("ascii"), zadany):
                hrac = int(index)
        if hrac is None or not 0 <= hrac < len(self.hraci):
            raise ChybaHry("Odkaz neplatí. Požádej zakladatele o nový.")
        del self.navraty[str(hrac)]
        stary = self.hraci[hrac]["token"]
        token = secrets.token_urlsafe(16)
        self.hraci[hrac]["token"] = token
        return hrac, token, self.spojeni.pop(stary, set())

    def _smaz_prosle_navraty(self, ted: float) -> None:
        self.navraty = {index: navrat for index, navrat in self.navraty.items()
                        if navrat["plati_do"] > ted}

    def _zmen_zakladatele(self, hrac: int, ted: float) -> None:
        self.zakladatel = hrac
        self.zakladatel_bez_spojeni_od = None
        self.hlidej_zakladatele(ted)

    def _zaznam(self, text: str) -> None:
        """Zapíše událost místnosti do průběhu hry; v lobby průběh není."""
        if self.hra is not None:
            # engine má jediné místo, které záznamy přidává a zkracuje
            self.hra._zaznam(text)  # pylint: disable=protected-access

    # ---------------------------------------------------- pohled a data

    def pohled(self, ja: int, ted: float | None = None) -> dict:
        """Pohled hráče `ja`; bez času `ted` je `lze_prevzit` vždy false."""
        data = {
            "kod": self.kod,
            "ja": ja,
            "zakladatel": self.je_zakladatel(ja),
            "zakladatel_index": self.zakladatel,
            "lze_prevzit": (not self.je_zakladatel(ja)
                            and self.lze_prevzit(ted)),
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
                "zakladatel": self.zakladatel,
                "navraty": self.navraty,
                "hra": self.hra.do_slovniku() if self.hra else None}

    @classmethod
    def ze_slovniku(cls, data: dict) -> "Mistnost":
        """Obnoví místnost; na nečekaný tvar dat vyhodí výjimku."""
        mistnost = cls(data["kod"], data["zmeneno"])
        mistnost.hraci = data["hraci"]
        mistnost.zapsano_do_salu = data.get("zapsano_do_salu", False)
        mistnost.zakladatel = data.get("zakladatel", 0)
        mistnost.navraty = data.get("navraty", {})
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
        if (type(self.zakladatel) is not int
                or not 0 <= self.zakladatel < max(1, len(self.hraci))):
            raise TypeError("zakladatel musí být index hráče")
        if not isinstance(self.navraty, dict):
            raise TypeError("návraty musí být objekt")
        for index, navrat in self.navraty.items():
            if not (index.isascii() and index.isdigit()
                    and int(index) < len(self.hraci)
                    and isinstance(navrat["hash"], str)
                    and navrat["hash"].isascii()
                    and type(navrat["plati_do"]) in (int, float)):
                raise TypeError("návrat musí mít index hráče, hash a platnost")
        # pohled čte většinu stavu hry, takže chybějící údaj se ukáže už tady
        for ja in range(len(self.hraci)):
            self.pohled(ja)
