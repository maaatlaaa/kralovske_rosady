"""
Hlídá Docker obraz: neprivilegovaný uživatel, časová zóna a podklady mimo obraz.

Obraz se tu nesestavuje (testy běží bez Dockeru), kontroluje se obsah
`Dockerfile` a `.dockerignore`.
"""

import time
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from rosady.engine import KONEC, Hra
from rosady.karty import KARTY, KATEGORIE
from rosady.uloziste import Uloziste

KOREN = Path(__file__).resolve().parent.parent
ZONA = "Europe/Prague"
UZIVATEL = "1000:1000"   # UID a GID vlastníka data/ na serveru


def instrukce_dockerfile():
    """Instrukce z Dockerfile jako dvojice (jméno, zbytek), pokračování spojená."""
    radky = [radek.strip() for radek
             in (KOREN / "Dockerfile").read_text("utf-8").splitlines()]
    text = "\n".join(radek for radek in radky if not radek.startswith("#"))
    spojene = text.replace("\\\n", " ").splitlines()
    return [tuple(radek.split(maxsplit=1)) for radek in spojene if radek]


def argumenty(jmeno):
    return [zbytek for nazev, zbytek in instrukce_dockerfile() if nazev == jmeno]


def promenne_prostredi():
    return dict(dvojice.split("=", 1)
                for radek in argumenty("ENV") for dvojice in radek.split())


def je_vyrazena(cesta, vzor):
    """Jestli vzor z `.dockerignore` vyřadí cestu nebo některou nadřazenou složku."""
    def odpovida(casti, casti_vzoru):
        if not casti_vzoru:
            return True
        if casti_vzoru[0] == "**":
            return any(odpovida(casti[od:], casti_vzoru[1:])
                       for od in range(len(casti) + 1))
        return (bool(casti) and fnmatchcase(casti[0], casti_vzoru[0])
                and odpovida(casti[1:], casti_vzoru[1:]))
    return odpovida(cesta.split("/"), vzor.split("/"))


def vzory_dockerignore():
    radky = (KOREN / ".dockerignore").read_text("utf-8").splitlines()
    vzory = [radek.strip() for radek in radky
             if radek.strip() and not radek.startswith("#")]
    assert not any(vzor.startswith("!") for vzor in vzory), \
        "test neumí výjimky se znakem !, doplň je do je_vyrazena()"
    return vzory


# ------------------------------------------------------------- Dockerfile

def test_kontejner_bezi_pod_neprivilegovanym_uzivatelem():
    uzivatele = argumenty("USER")
    assert uzivatele, "Dockerfile nemá USER, server by běžel jako root"
    assert uzivatele[-1] == UZIVATEL


def test_data_patri_uzivateli_driv_nez_vznikne_volume():
    instrukce = instrukce_dockerfile()
    volume = instrukce.index(("VOLUME", "/data"))
    predani = [poradi for poradi, (nazev, zbytek) in enumerate(instrukce)
               if nazev == "RUN" and f"chown {UZIVATEL} /data" in zbytek]
    assert predani and predani[0] < volume, \
        "složka /data se musí předat uživateli před instrukcí VOLUME"


def test_dockerfile_nastavuje_casovou_zonu():
    assert promenne_prostredi().get("TZ") == ZONA


def test_sestaveni_spadne_kdyz_v_obrazu_chybi_casova_zona():
    instrukce = instrukce_dockerfile()
    kontrola = ("RUN", 'test -f "/usr/share/zoneinfo/$TZ"')
    assert kontrola in instrukce, \
        "Dockerfile neověřuje, že obraz nastavenou zónu zná"
    zona = next(poradi for poradi, (nazev, zbytek) in enumerate(instrukce)
                if nazev == "ENV" and f"TZ={ZONA}" in zbytek)
    assert zona < instrukce.index(kontrola), \
        "kontrola musí přijít až po nastavení TZ"


@pytest.fixture
def zona_z_dockerfile(monkeypatch):
    """Přepne proces testů do zóny, se kterou běží kontejner."""
    monkeypatch.setenv("TZ", promenne_prostredi()["TZ"])
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def mistni_cas():
    return datetime.now(ZoneInfo(ZONA)).strftime("%Y-%m-%d %H:%M")


def test_datum_v_sali_slavy_je_mistni_cas(tmp_path, zona_z_dockerfile):
    uloziste = Uloziste(tmp_path)
    mistnost = uloziste.nova_mistnost()
    for jmeno in ("Anežka", "Bořek"):
        mistnost.pridej_hrace(jmeno)
    mistnost.hra = Hra(["Anežka", "Bořek"])
    mistnost.hra.faze = KONEC
    mistnost.hra.poradi = [{"hrac": 0, "body": 2}, {"hrac": 1, "body": 1}]

    pred = mistni_cas()
    uloziste.uloz(mistnost)
    po = mistni_cas()

    assert uloziste.sal_slavy()[0]["datum"] in {pred, po}


# ---------------------------------------------------------- .dockerignore

@pytest.mark.parametrize("cesta", [
    "zdroje/fonty/Canterbury.ttf",
    "zdroje/obrazky/navrhy/README.md",
    "ilustrace_navrhy/log.json",
    "generovani_karet.py",
    "generovani_ilustraci.py",
    "zdroje/obrazky/pozadi_hlavni_menu.png",
    "zdroje/obrazky/pozadi_tlacitko.png",
    "zdroje/obrazky/pozadi_vyber.png",
])
def test_podklad_nepatri_do_obrazu(cesta):
    assert any(je_vyrazena(cesta, vzor) for vzor in vzory_dockerignore()), \
        f".dockerignore nevyřadí {cesta}"


def soubory_potrebne_v_obrazu():
    ilustrace = [info["soubor"] for info in KARTY.values()]
    znaky = [f"{KARTY[info['specialista']]['soubor']}_znak"
             for info in KATEGORIE.values()]
    podklady = [f"zdroje/obrazky/karty_podklady/{nazev}.png"
                for nazev in ilustrace + znaky]
    return ["requirements.txt", "rosady/obrazky.py", "web/index.html",
            "scripts/smoke_partie.py", *podklady]


def test_dockerignore_nevyradi_nic_potrebneho():
    vzory = vzory_dockerignore()
    vyrazene = [cesta for cesta in soubory_potrebne_v_obrazu()
                if any(je_vyrazena(cesta, vzor) for vzor in vzory)]
    assert not vyrazene, f".dockerignore vyřadil potřebné soubory: {vyrazene}"
