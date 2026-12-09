"""
E2E scénáře dema milníku M1 (docs/SPECIFIKACE.md §2a), jeden test na scénář.

Se serverem se mluví jen přes REST a WebSocket a tahy se vybírají jen z toho,
co hráč dostane ve stavu. Jediný zásah mimo to je pevný seed náhody enginu
(fixture `pevne_karty`), aby se pokaždé rozdaly stejné karty.
"""

import contextlib
import random
import time
from types import SimpleNamespace

import pytest

from rosady import engine
from rosady.mistnosti import ODPOJENI_ZAKLADATELE
from tests.pomocne import klient, posledni_stav, zaloz_hru

# seed rozdání i výběru tahů; zvolený tak, aby se v partiích D2 rozhodl
# Převlek (s vloženou kartou) i Zrádce (s prohozením), test to ověřuje
SEED = 1
POCET_KOL = 6
JMENA = ["Bětka", "Kvído", "Radmila", "Zbyšek"]
NEPATRIS = "Do této hry nepatříš nebo už neexistuje."


@pytest.fixture
def pevne_karty(monkeypatch):
    """Každá hra, i načtená po restartu, dostane náhodu se stejným seedem."""
    monkeypatch.setattr(engine, "random",
                        SimpleNamespace(Random=lambda: random.Random(SEED)))


class Stul:
    """Hráči jedné místnosti: otevřené WebSockety a poslední přijaté stavy.

    Index v `spojeni` i `stavy` je index hráče, hráči se proto připojují
    v pořadí, v jakém do místnosti přišli. Odpojený hráč má na svém místě
    `None` a nový stav nedostává.
    """

    def __init__(self, c, kod):
        self.c = c
        self.kod = kod
        self.spojeni = []
        self.stavy = []
        self._zavreni = []

    def __enter__(self):
        self._otevrena = contextlib.ExitStack()
        return self

    def __exit__(self, *chyba):
        return self._otevrena.__exit__(*chyba)

    def pripoj(self, token, kod=None, hrac=None):
        """Připojí dalšího hráče, nebo s `hrac` znovu odpojeného hráče."""
        adresa = f"/ws/{kod or self.kod}?token={token}"
        zavreni = contextlib.ExitStack()
        ws = zavreni.enter_context(self.c.websocket_connect(adresa))
        self._otevrena.callback(zavreni.close)
        if hrac is None:
            self.spojeni.append(ws)
            self._zavreni.append(zavreni)
        else:
            assert self.spojeni[hrac] is None, "hráč je pořád připojený"
            self.spojeni[hrac] = ws
            self._zavreni[hrac] = zavreni
        self.prijmi_stavy()

    def odpoj(self, hrac):
        """Hráč zavře prohlížeč."""
        self._zavreni[hrac].close()
        self.spojeni[hrac] = None
        self.stavy[hrac] = None
        self.srovnej()

    def vyhozen(self, hrac, text):
        """Server hráči poslal `neplatne` s hláškou; hráč od stolu zmizí
        a indexy dalších hráčů se posunou."""
        assert self.spojeni[hrac].receive_json() == {"typ": "neplatne",
                                                     "zprava": text}
        self._zavreni.pop(hrac).close()
        del self.spojeni[hrac]
        del self.stavy[hrac]
        self.srovnej()

    def srovnej(self):
        """Přijme všechno, co server rozeslal po zavření spojení.

        Obsluhu zavřeného spojení TestClient zruší a nedá se říct, jestli
        stihla ostatním rozeslat stav. Každý připojený proto pošle neplatnou
        zprávu: odpověď `chyba` přijde až po všem, co mu server poslal dřív.
        Ve druhém kole už žádná obsluha nic nerozesílá.
        """
        for _ in range(2):
            for hrac, ws in enumerate(self.spojeni):
                if ws is None:
                    continue
                ws.send_json([])
                while (zprava := ws.receive_json())["typ"] == "stav":
                    self.stavy[hrac] = zprava["stav"]
                assert zprava == {"typ": "chyba", "zprava": "Neplatná akce."}

    def prijmi_stavy(self):
        """Server po každé změně posílá nový stav všem připojeným."""
        self.stavy = [None if ws is None else posledni_stav(ws)
                      for ws in self.spojeni]

    def zakladatel(self):
        return self.stavy[0]["zakladatel_index"]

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
    hráč po zakladateli a zakladatel pak pokračuje za všechny.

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
        zakladatel = stul.zakladatel()
        jiny = (zakladatel + 1) % pocet
        stul.proved(jiny, {"akce": "pokracovat"})
        assert stul.hra()["faze"] == "vyhodnoceni"
        assert stul.hra()["potvrdili"] == [jiny]
        stul.proved(zakladatel, {"akce": "pokracovat", "za_vsechny": True})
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
    stul.odmitni(stul.zakladatel(),
                 {"akce": "pokracovat", "za_vsechny": True},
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


def vrat_se(stul, hrac, stary_token):
    """D4: zakladatel vydá odpojenému hráči návratový odkaz, hráč ho otevře
    na jiném zařízení a připojí se s novým tokenem; vrátí ho."""
    zakladatel = stul.zakladatel()
    jmeno = stul.stavy[zakladatel]["hraci"][hrac]["jmeno"]
    assert stul.stavy[zakladatel]["hraci"][hrac]["pripojen"] is False
    for cizi, ws in enumerate(stul.spojeni):
        if ws is not None and cizi != zakladatel:
            stul.odmitni(cizi, {"akce": "vydat_navrat", "hrac": hrac},
                         "Návratový odkaz může vydat jen zakladatel.")

    # odkaz dostane jen zakladatel, ostatní jen nový stav se záznamem
    stul.spojeni[zakladatel].send_json({"akce": "vydat_navrat",
                                        "hrac": hrac})
    navrat = stul.spojeni[zakladatel].receive_json()
    predpona = f"/#{stul.kod}/"
    assert navrat["typ"] == "navrat" and navrat["hrac"] == hrac
    assert navrat["odkaz"].startswith(predpona)
    klic = navrat["odkaz"][len(predpona):]
    stul.prijmi_stavy()
    for stav in stul.stavy:
        if stav is not None:
            assert stav["hra"]["zaznamy"][-1] == (
                f"Zakladatel vydal návratový odkaz pro {jmeno}.")

    adresa = f"/api/mistnosti/{stul.kod.lower()}/navrat"
    odpoved = stul.c.post(adresa, json={"klic": klic})
    assert odpoved.status_code == 200, odpoved.text
    token = odpoved.json()["token"]
    assert odpoved.json() == {"kod": stul.kod, "token": token, "jmeno": jmeno}
    assert token != stary_token
    stul.prijmi_stavy()

    # odkaz platí jen jednou a tablet se starým tokenem do hry nepatří
    znovu = stul.c.post(adresa, json={"klic": klic})
    assert znovu.status_code == 404
    assert znovu.json() == {
        "detail": "Odkaz neplatí. Požádej zakladatele o nový."}
    with stul.c.websocket_connect(
            f"/ws/{stul.kod}?token={stary_token}") as tablet:
        assert tablet.receive_json() == {"typ": "neplatne",
                                         "zprava": NEPATRIS}

    stul.pripoj(token, hrac=hrac)
    assert stul.stavy[hrac]["ja"] == hrac
    return token


def test_scenar_d4(slozka, pevne_karty):
    """D4 Návrat z jiného zařízení."""
    jmena = JMENA[:3]
    rng = random.Random(SEED)
    with klient(slozka) as c:
        kod, tokeny = zaloz_hru(c, jmena)
        with Stul(c, kod) as stul:
            pripoj_vsechny(stul, tokeny)
            stul.proved(0, {"akce": "start"})
            hraj(stul, rng, dokud=uprostred_kola)
            pred = stul.stavy[1]["hra"]
            assert any(h["skore"] for h in pred["hraci"]), (
                "bez bodů by test neověřil, že se body neztratily")

            # hráč zavře hru na tabletu, připojený hráč odkaz nedostane
            stul.odmitni(0, {"akce": "vydat_navrat", "hrac": 2},
                         f"{jmena[2]} je připojený(á), odkaz nepotřebuje.")
            stul.odpoj(1)
            vrat_se(stul, 1, tokeny[1])

            nyni = stul.stavy[1]["hra"]
            for klic in ("ruka", "hraci", "kolo", "na_tahu", "faze",
                         "hlavicka", "sloupce"):
                assert nyni[klic] == pred[klic], (
                    f"po návratu má hráč jiné `{klic}`")

            hraj(stul, rng)
            over_konec_a_sal_slavy(stul, jmena, sal_pred=[])


def test_scenar_d5(slozka, pevne_karty):
    """D5 Zakladatel odebere hráče a ukončí hru."""
    rng = random.Random(SEED)
    with klient(slozka) as c:
        kod, tokeny = zaloz_hru(c, JMENA)
        soubor = slozka / "data" / "mistnosti" / f"{kod}.json"
        with Stul(c, kod) as stul:
            pripoj_vsechny(stul, tokeny)

            # odebrání v lobby
            odebrat = {"akce": "odebrat", "hrac": 2, "jmeno": JMENA[2]}
            stul.odmitni(1, odebrat, "Hráče může odebrat jen zakladatel.")
            stul.odmitni(0, {"akce": "odebrat", "hrac": 0,
                             "jmeno": JMENA[0]},
                         "Sebe neodebereš, na to je tlačítko Opustit.")
            stul.spojeni[0].send_json(odebrat)
            stul.vyhozen(2, "Zakladatel tě ze hry odebral.")
            zbyli = [j for j in JMENA if j != JMENA[2]]
            for ja, stav in enumerate(stul.stavy):
                assert stav["ja"] == ja
                assert stav["zakladatel"] is (ja == 0)
                assert stav["hraci"] == [{"jmeno": j, "pripojen": True}
                                         for j in zbyli]
            with c.websocket_connect(f"/ws/{kod}?token={tokeny[2]}") as ws:
                assert ws.receive_json() == {"typ": "neplatne",
                                             "zprava": NEPATRIS}

            # ukončení rozehrané hry
            stul.proved(0, {"akce": "start"})
            stul.odmitni(1, odebrat, "Hráče může odebrat jen zakladatel.")
            stul.odmitni(0, {"akce": "odebrat", "hrac": 1,
                             "jmeno": zbyli[1]},
                         "Z rozehrané hry nejde nikoho odebrat.")
            hraj(stul, rng, dokud=uprostred_kola)
            assert soubor.exists()
            stul.odmitni(1, {"akce": "ukoncit"},
                         "Hru může ukončit jen zakladatel.")
            stul.spojeni[0].send_json({"akce": "ukoncit"})
            for ws in stul.spojeni:
                assert ws.receive_json() == {
                    "typ": "neplatne", "zprava": "Zakladatel hru ukončil."}

        assert not soubor.exists()
        assert c.get("/api/sal-slavy").json() == []
        for token in tokeny:
            with c.websocket_connect(f"/ws/{kod}?token={token}") as ws:
                assert ws.receive_json() == {"typ": "neplatne",
                                             "zprava": NEPATRIS}
        pripojit = c.post(f"/api/mistnosti/{kod}/pripojit",
                          json={"jmeno": "Ludmila"})
        assert pripojit.status_code == 404


def test_scenar_d6(slozka, pevne_karty, monkeypatch):
    """D6 Předání a převzetí role zakladatele."""
    jmena = JMENA[:3]
    rng = random.Random(SEED)
    with klient(slozka) as c:
        kod, tokeny = zaloz_hru(c, jmena)
        with Stul(c, kod) as stul:
            pripoj_vsechny(stul, tokeny)
            stul.proved(0, {"akce": "start"})
            hraj(stul, rng, dokud=lambda hra: hra["faze"] == "vyhodnoceni")

            # předání ve hře
            stul.odmitni(2, {"akce": "predat", "hrac": 2},
                         "Roli může předat jen zakladatel.")
            stul.proved(0, {"akce": "predat", "hrac": 1})
            for ja, stav in enumerate(stul.stavy):
                assert stav["zakladatel_index"] == 1
                assert stav["zakladatel"] is (ja == 1)
                assert stav["hra"]["zaznamy"][-1] == (
                    f"{jmena[0]} předal(a) roli zakladatele hráči "
                    f"{jmena[1]}.")
            stul.odmitni(0, {"akce": "pokracovat", "za_vsechny": True},
                         "Za všechny může pokračovat jen zakladatel.")
            stul.proved(1, {"akce": "pokracovat", "za_vsechny": True})
            assert stul.hra()["faze"] == "tah"

            # nový zakladatel zavře prohlížeč a 10 minut se nevrátí
            stul.odpoj(1)
            for stav in (stul.stavy[0], stul.stavy[2]):
                assert stav["lze_prevzit"] is False
            stul.odmitni(2, {"akce": "prevzit"},
                         "Zakladatel tu byl nedávno, roli zatím převzít "
                         "nejde.")
            skutecny_cas = time.time
            monkeypatch.setattr(
                time, "time",
                lambda: skutecny_cas() + ODPOJENI_ZAKLADATELE + 5)
            stul.proved(2, {"akce": "prevzit"})
            for ja in (0, 2):
                stav = stul.stavy[ja]
                assert stav["zakladatel_index"] == 2
                assert stav["zakladatel"] is (ja == 2)
                assert stav["lze_prevzit"] is False
                assert stav["hra"]["zaznamy"][-1] == (
                    f"{jmena[2]} převzal(a) roli zakladatele.")
            # kdo klikne první, je zakladatel; druhý už roli nepřevezme
            stul.odmitni(0, {"akce": "prevzit"},
                         "Zakladatel tu byl nedávno, roli zatím převzít "
                         "nejde.")

            # nový zakladatel vydá původnímu návratový odkaz a dohraje se
            vrat_se(stul, 1, tokeny[1])
            assert stul.stavy[1]["zakladatel"] is False
            hraj(stul, rng)
            over_konec_a_sal_slavy(stul, jmena, sal_pred=[])
