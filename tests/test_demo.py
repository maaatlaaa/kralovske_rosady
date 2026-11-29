"""
E2E scénáře dema milníku M1 (docs/SPECIFIKACE.md §2a), jeden test na scénář.

Se serverem se mluví jen přes REST a WebSocket a tahy se vybírají jen z toho,
co hráč dostane ve stavu. Jediný zásah mimo to je pevný seed náhody enginu
(fixture `pevne_karty`), aby se pokaždé rozdaly stejné karty.
"""

import contextlib
import random
from types import SimpleNamespace

import pytest

from rosady import engine
from tests.pomocne import klient, posledni_stav, zaloz_hru

# seed rozdání i výběru tahů; zvolený tak, aby se v partiích D2 rozhodl
# Převlek (s vloženou kartou) i Zrádce (s prohozením), test to ověřuje
SEED = 1
POCET_KOL = 6
JMENA = ["Bětka", "Kvído", "Radmila", "Zbyšek"]


@pytest.fixture
def pevne_karty(monkeypatch):
    """Každá hra, i načtená po restartu, dostane náhodu se stejným seedem."""
    monkeypatch.setattr(engine, "random",
                        SimpleNamespace(Random=lambda: random.Random(SEED)))


class Stul:
    """Hráči jedné místnosti: otevřené WebSockety a poslední přijaté stavy.

    Index v `spojeni` i `stavy` je index hráče, hráči se proto připojují
    v pořadí, v jakém do místnosti přišli.
    """

    def __init__(self, c, kod):
        self.c = c
        self.kod = kod
        self.spojeni = []
        self.stavy = []

    def __enter__(self):
        self._otevrena = contextlib.ExitStack()
        return self

    def __exit__(self, *chyba):
        return self._otevrena.__exit__(*chyba)

    def pripoj(self, token, kod=None):
        adresa = f"/ws/{kod or self.kod}?token={token}"
        ws = self._otevrena.enter_context(self.c.websocket_connect(adresa))
        self.spojeni.append(ws)
        self.prijmi_stavy()

    def prijmi_stavy(self):
        """Server po každé změně posílá nový stav všem připojeným."""
        self.stavy = [posledni_stav(ws) for ws in self.spojeni]

    def hra(self, hrac=0):
        return self.stavy[hrac]["hra"]

    def proved(self, hrac, zprava):
        """Pošle akci, která musí projít, a přijme nové stavy všech."""
        self.spojeni[hrac].send_json(zprava)
        self.prijmi_stavy()

    def odmitni(self, hrac, zprava, text):
        """Pošle akci, kterou server odmítne chybou jen odesílateli."""
        self.spojeni[hrac].send_json(zprava)
        odpoved = self.spojeni[hrac].receive_json()
        assert odpoved == {"typ": "chyba", "zprava": text}, zprava


def pripoj_vsechny(stul, tokeny):
    for token in tokeny:
        stul.pripoj(token)


# --------------------------------------------------------------- průběh partie

def over_pohledy(stul):
    """Všichni vidí stejný veřejný stav, ruku jen svou a cizí zakryté karty
    jako rub."""
    verejne = ["faze", "kolo", "na_tahu", "hlavicka", "uzavrene", "hraci",
               "volba", "potvrdili", "poradi", "zaznamy"]
    prvni = stul.hra()
    odkryto_vse = prvni["faze"] in ("vyhodnoceni", "konec")
    for ja, stav in enumerate(stul.stavy):
        hra = stav["hra"]
        assert stav["ja"] == ja and hra["ja"] == ja
        for klic in verejne:
            assert hra[klic] == prvni[klic], f"hráč {ja} vidí jiné `{klic}`"
        for hrac in hra["hraci"]:
            assert set(hrac) == {"jmeno", "cilove_karty", "skore"}, (
                "ve veřejných údajích o hráči je něco navíc")
        for karta in (k for sloupec in hra["sloupce"] for k in sloupec):
            if karta["hrac"] == ja or odkryto_vse:
                continue
            assert karta["pod_prevlekem"] is None, f"hráč {ja} vidí Převlek"
            if not karta["odkryta"]:
                assert karta["karta"] is None, f"hráč {ja} vidí cizí kartu"


def vyloz_nahodne(stul, rng):
    hrac = stul.hra()["na_tahu"]
    hra = stul.hra(hrac)
    otevrene = [s for s, uzavreny in enumerate(hra["uzavrene"])
                if not uzavreny]
    stul.proved(hrac, {"akce": "vyloz",
                       "karta": rng.randrange(len(hra["ruka"])),
                       "sloupec": rng.choice(otevrene)})


def rozhodni_prevlek(stul, vlastnik, rng):
    """Vrátí True, když vlastník pod Převlek vložil kartu."""
    hra = stul.hra(vlastnik)
    sloupec = hra["volba"]["sloupec"]
    index = rng.choice([None] + list(range(len(hra["ruka"]))))
    vlozena = None if index is None else hra["ruka"][index]
    stul.proved(vlastnik, {"akce": "prevlek", "karta": index})
    if vlozena is None:
        return False
    pod_prevleky = [k["pod_prevlekem"]
                    for k in stul.hra(vlastnik)["sloupce"][sloupec]
                    if k["hrac"] == vlastnik]
    assert vlozena in pod_prevleky, "karta není pod Převlekem"
    return True


def rozhodni_zradce(stul, vlastnik, rng):
    """Vrátí True, když vlastník prohodil cílové karty."""
    hra = stul.hra(vlastnik)
    vlastni = hra["volba"]["sloupec"]
    jine = [s for s in range(len(hra["sloupce"])) if s != vlastni]
    cil = rng.choice(jine + [None])
    ocekavana = list(hra["hlavicka"])
    if cil is not None:
        ocekavana[vlastni], ocekavana[cil] = ocekavana[cil], ocekavana[vlastni]
    stul.proved(vlastnik, {"akce": "zradce", "sloupec": cil})
    assert stul.hra()["hlavicka"] == ocekavana
    return cil is not None


def rozhodni_volbu(stul, rng):
    """Rozhodne čekající Převlek nebo Zrádce; ostatní to za vlastníka nesmí.

    Vrátí (typ volby, jestli vlastník opravdu něco udělal).
    """
    volba = stul.hra()["volba"]
    typ, vlastnik = volba["typ"], volba["hrac"]
    pole = "karta" if typ == "prevlek" else "sloupec"
    for cizi in range(len(stul.spojeni)):
        if cizi != vlastnik:
            stul.odmitni(cizi, {"akce": typ, pole: None},
                         "Teď nerozhoduješ ty.")
    rozhodnuti = rozhodni_prevlek if typ == "prevlek" else rozhodni_zradce
    return typ, rozhodnuti(stul, vlastnik, rng)


def potvrd_kolo(stul):
    """Po sudých kolech potvrdí každý za sebe, po lichých potvrdí za sebe
    jeden hráč a zakladatel pak pokračuje za všechny.

    Vrátí použité způsoby pokračování.
    """
    kolo = stul.hra()["kolo"]
    pocet = len(stul.spojeni)
    assert len(stul.hra()["vysledky_kola"]) == pocet
    if kolo % 2 == 0:
        for hrac in range(pocet):
            assert stul.hra()["faze"] == "vyhodnoceni", (
                "kolo skončilo dřív, než potvrdili všichni")
            assert stul.hra()["potvrdili"] == list(range(hrac))
            stul.proved(hrac, {"akce": "pokracovat"})
        pouzito = {"za_sebe"}
    else:
        stul.proved(1, {"akce": "pokracovat"})
        assert stul.hra()["faze"] == "vyhodnoceni"
        assert stul.hra()["potvrdili"] == [1]
        stul.proved(0, {"akce": "pokracovat", "za_vsechny": True})
        pouzito = {"za_sebe", "za_vsechny"}
    assert (stul.hra()["faze"], stul.hra()["kolo"]) == ("tah", kolo + 1)
    return pouzito


def hraj(stul, rng, dokud=lambda hra: hra["faze"] == "konec"):
    """Hraje náhodné platné tahy, dokud stav hry nesplní podmínku `dokud`.

    Vrátí, co během toho nastalo: rozhodnuté volby a způsoby pokračování.
    """
    volby, pokracovani = set(), set()
    for _ in range(1000):
        over_pohledy(stul)
        if dokud(stul.hra()):
            return volby, pokracovani
        faze = stul.hra()["faze"]
        if faze == "tah":
            vyloz_nahodne(stul, rng)
        elif faze == "volba":
            volby.add(rozhodni_volbu(stul, rng))
        else:
            assert faze == "vyhodnoceni", f"nečekaná fáze {faze}"
            pokracovani |= potvrd_kolo(stul)
    pytest.fail("partie se nedohrála")


def over_konec_a_sal_slavy(stul, jmena, sal_pred):
    """Po partii je v Sálu slávy právě jeden nový záznam podle `poradi`."""
    hra = stul.hra()
    assert (hra["faze"], hra["kolo"]) == ("konec", POCET_KOL - 1)
    poradi = hra["poradi"]
    assert sorted(p["hrac"] for p in poradi) == list(range(len(jmena)))
    body = [p["body"] for p in poradi]
    assert body == sorted(body, reverse=True)
    for misto in poradi:
        assert misto["body"] == hra["hraci"][misto["hrac"]]["skore"]

    sal = stul.c.get("/api/sal-slavy").json()
    assert sal[:-1] == sal_pred, "má přibýt právě jeden záznam"
    assert sal[-1]["poradi"] == [
        {"jmeno": jmena[p["hrac"]], "body": p["body"]} for p in poradi]

    # další akce po konci hry záznam nezdvojí
    stul.odmitni(0, {"akce": "pokracovat", "za_vsechny": True},
                 "Tuto akci teď nelze provést.")
    assert stul.c.get("/api/sal-slavy").json() == sal


# -------------------------------------------------------------------- scénáře

def test_scenar_d1(slozka):
    """D1 Založení a pozvání."""
    zakladatel, pozvani = JMENA[0], JMENA[1:]
    with klient(slozka) as c:
        zalozeni = c.post("/api/mistnosti", json={"jmeno": zakladatel})
        assert zalozeni.status_code == 200, zalozeni.text
        kod, token = zalozeni.json()["kod"], zalozeni.json()["token"]
        assert len(kod) == 4 and kod.isalpha() and kod.isupper()
        pripojeni = f"/api/mistnosti/{kod.lower()}/pripojit"

        with Stul(c, kod) as stul:
            stul.pripoj(token)
            tokeny = [token]
            for poradi, jmeno in enumerate(pozvani, start=1):
                if poradi == len(pozvani):
                    # odmítnutá jména se nesmí objevit v dalším stavu lobby
                    for obsazene in (zakladatel, pozvani[0]):
                        duplicitni = c.post(
                            pripojeni, json={"jmeno": obsazene.upper()})
                        assert duplicitni.status_code == 409, obsazene
                        assert duplicitni.json() == {
                            "detail": "Hráč s tímto jménem už ve hře je."}

                odpoved = c.post(pripojeni, json={"jmeno": jmeno})
                assert odpoved.status_code == 200, odpoved.text
                assert odpoved.json()["kod"] == kod
                tokeny.append(odpoved.json()["token"])
                # ostatní vidí nového hráče hned, zatím bez zelené tečky
                stul.prijmi_stavy()
                ocekavani = [{"jmeno": j, "pripojen": i < poradi}
                             for i, j in enumerate(JMENA[:poradi + 1])]
                for stav in stul.stavy:
                    assert stav["hraci"] == ocekavani
                stul.pripoj(odpoved.json()["token"], kod=kod.lower())

            assert len(set(tokeny)) == len(JMENA)
            seznam = [{"jmeno": j, "pripojen": True} for j in JMENA]
            assert len(stul.stavy) == len(JMENA)
            for ja, stav in enumerate(stul.stavy):
                assert stav["kod"] == kod
                assert stav["ja"] == ja
                assert stav["hraci"] == seznam
                assert stav["zakladatel"] is (ja == 0)
                assert stav["hra"] is None


def test_scenar_d2(slozka, pevne_karty):
    """D2 Partie do konce a Sál slávy pro 2, 3 a 4 hráče."""
    rng = random.Random(SEED)
    volby, pokracovani = set(), set()
    with klient(slozka) as c:
        for pocet in (2, 3, 4):
            jmena = JMENA[:pocet]
            sal_pred = c.get("/api/sal-slavy").json()
            kod, tokeny = zaloz_hru(c, jmena)
            with Stul(c, kod) as stul:
                pripoj_vsechny(stul, tokeny)
                stul.proved(0, {"akce": "start"})
                assert stul.hra()["na_tahu"] == 0, "první táhne zakladatel"
                for ja in range(pocet):
                    assert len(stul.hra(ja)["ruka"]) == 3
                for mimo_poradi in range(1, pocet):
                    stul.odmitni(mimo_poradi,
                                 {"akce": "vyloz", "karta": 0, "sloupec": 0},
                                 "Nejsi na tahu.")

                # před posledním kolem se do Sálu slávy nic nezapíše
                volby_pred, pokracovani_pred = hraj(
                    stul, rng,
                    dokud=lambda hra: hra["kolo"] == POCET_KOL - 1)
                assert c.get("/api/sal-slavy").json() == sal_pred
                volby_po, pokracovani_po = hraj(stul, rng)
                volby |= volby_pred | volby_po
                pokracovani |= pokracovani_pred | pokracovani_po

                over_konec_a_sal_slavy(stul, jmena, sal_pred)

        assert len(c.get("/api/sal-slavy").json()) == 3

    assert {("prevlek", True), ("zradce", True)} <= volby, (
        f"se seedem {SEED} nenastal Převlek i Zrádce: {volby}")
    assert pokracovani == {"za_sebe", "za_vsechny"}


def uprostred_kola(hra):
    """Třetí kolo, hráč na tahu a na stole aspoň tolik karet, kolik je hráčů."""
    karet = sum(len(sloupec) for sloupec in hra["sloupce"])
    return (hra["kolo"] == 2 and hra["faze"] == "tah"
            and karet >= len(hra["sloupce"]))


def test_scenar_d3(slozka, pevne_karty):
    """D3 Výpadek a restart uprostřed kola."""
    jmena = JMENA[:3]
    rng = random.Random(SEED)
    with klient(slozka) as c:
        kod, tokeny = zaloz_hru(c, jmena)
        with Stul(c, kod) as stul:
            pripoj_vsechny(stul, tokeny)
            stul.proved(0, {"akce": "start"})
            hraj(stul, rng, dokud=uprostred_kola)
            pred = stul.stavy
        assert c.get("/api/sal-slavy").json() == []

    # restart: nová aplikace nad stejnou složkou, hráči se stejnými tokeny
    with klient(slozka) as c:
        with Stul(c, kod) as stul:
            pripoj_vsechny(stul, tokeny)
            assert any(h["skore"] for h in pred[0]["hra"]["hraci"]), (
                "bez bodů by test neověřil, že se body neztratily")
            for ja, (drive, nyni) in enumerate(zip(pred, stul.stavy,
                                                   strict=True)):
                for klic in ("ruka", "hraci", "kolo", "na_tahu"):
                    assert nyni["hra"][klic] == drive["hra"][klic], (
                        f"po restartu má hráč {ja} jiné `{klic}`")
                assert nyni == drive, f"po restartu se hráči {ja} změnil stav"

            hraj(stul, rng)
            over_konec_a_sal_slavy(stul, jmena, sal_pred=[])
            assert len(c.get("/api/sal-slavy").json()) == 1
