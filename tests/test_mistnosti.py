"""Jednotkové testy místnosti bez serveru a bez souborů (`rosady/mistnosti.py`)."""

import ast
from pathlib import Path

import pytest

from rosady import mistnosti
from rosady.engine import TAH, VYHODNOCENI, ChybaHry
from rosady.karty import MAX_HRACU
from rosady.mistnosti import MAX_STARI_MISTNOSTI, Mistnost, NeplatneJmeno

CAS = 1_000_000.0


def mistnost_s_hraci(*jmena):
    """Místnost v lobby; vrátí ji spolu s tokeny hráčů v pořadí připojení."""
    mistnost = Mistnost("ABCD", CAS)
    tokeny = [mistnost.pridej_hrace(jmeno) for jmeno in jmena]
    return mistnost, tokeny


def jmena(mistnost):
    return [hrac["jmeno"] for hrac in mistnost.hraci]


def odmitne(mistnost, akce, text):
    """Akce musí skončit chybou s daným textem a nic v místnosti nezměnit."""
    pred = mistnost.do_slovniku()
    hraci_pred = list(mistnost.hraci)
    with pytest.raises(ChybaHry) as chyba:
        akce()
    assert str(chyba.value) == text
    assert mistnost.do_slovniku() == pred
    assert mistnost.hraci == hraci_pred


# ------------------------------------------------------------------ připojení

def test_pridani_hrace_vrati_jeho_token():
    mistnost, tokeny = mistnost_s_hraci("A", "  Bětka ​ Nová ")

    assert jmena(mistnost) == ["A", "Bětka Nová"]
    assert len(set(tokeny)) == 2
    assert [mistnost.hrac_podle_tokenu(t) for t in tokeny] == [0, 1]
    assert mistnost.hrac_podle_tokenu("cizí") is None
    assert mistnost.hrac_podle_tokenu(None) is None


def test_prazdne_jmeno_se_odmitne():
    mistnost, _ = mistnost_s_hraci("A")

    with pytest.raises(NeplatneJmeno, match="Zadej jméno."):
        mistnost.pridej_hrace(" ​ ")

    assert jmena(mistnost) == ["A"]


def test_obsazene_jmeno_se_odmitne():
    mistnost, _ = mistnost_s_hraci("Bětka")

    odmitne(mistnost, lambda: mistnost.pridej_hrace("BĚTKA"),
            "Hráč s tímto jménem už ve hře je.")


def test_do_plne_mistnosti_se_nikdo_neprida():
    mistnost, _ = mistnost_s_hraci(*[f"Hráč {i}" for i in range(MAX_HRACU)])

    odmitne(mistnost, lambda: mistnost.pridej_hrace("Další"),
            f"Hra je plná (max. {MAX_HRACU} hráčů).")


def test_do_rozehrane_hry_se_nikdo_neprida():
    mistnost, _ = mistnost_s_hraci("A", "B")
    mistnost.start(0)

    odmitne(mistnost, lambda: mistnost.pridej_hrace("C"), "Hra už začala.")


# ----------------------------------------------------------------------- start

def test_hru_spusti_jen_zakladatel():
    mistnost, _ = mistnost_s_hraci("A", "B")

    odmitne(mistnost, lambda: mistnost.start(1),
            "Hru může spustit jen ten, kdo ji založil.")
    assert mistnost.hra is None

    mistnost.start(0)

    assert mistnost.hra.faze == TAH
    assert [hrac["jmeno"] for hrac in mistnost.hra.hraci] == ["A", "B"]


def test_bezici_hru_nejde_spustit_znovu():
    mistnost, _ = mistnost_s_hraci("A", "B")
    mistnost.start(0)
    hra = mistnost.hra

    odmitne(mistnost, lambda: mistnost.start(0), "Hra už běží.")
    assert mistnost.hra is hra


def test_jeden_hrac_hru_nespusti():
    mistnost, _ = mistnost_s_hraci("A")

    with pytest.raises(ChybaHry):
        mistnost.start(0)

    assert mistnost.hra is None


# ------------------------------------------------------------------ pokračování

def test_v_lobby_neni_rozehrana_hra():
    mistnost, _ = mistnost_s_hraci("A", "B")

    odmitne(mistnost, mistnost.rozehrana_hra, "Hra ještě nezačala.")
    odmitne(mistnost, lambda: mistnost.pokracovat(0, False),
            "Hra ještě nezačala.")


def test_za_vsechny_pokracuje_jen_zakladatel():
    mistnost, _ = mistnost_s_hraci("A", "B")
    mistnost.start(0)
    mistnost.hra.faze = VYHODNOCENI

    odmitne(mistnost, lambda: mistnost.pokracovat(1, True),
            "Za všechny může pokračovat jen zakladatel.")

    mistnost.pokracovat(1, False)
    assert mistnost.hra.potvrdili == [1]

    mistnost.pokracovat(0, True)
    assert (mistnost.hra.faze, mistnost.hra.kolo) == (TAH, 1)


# -------------------------------------------------------------- opuštění lobby

def test_opusteni_lobby_odebere_hrace_a_vrati_jeho_spojeni():
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C")
    # místnost spojení jen drží, takže stačí libovolné objekty
    spojeni_b, spojeni_c = object(), object()
    mistnost.spojeni = {tokeny[1]: {spojeni_b}, tokeny[2]: {spojeni_c}}

    zavrit = mistnost.opustit(1)

    assert zavrit == {spojeni_b}
    assert jmena(mistnost) == ["A", "C"]
    assert mistnost.spojeni == {tokeny[2]: {spojeni_c}}
    assert mistnost.hrac_podle_tokenu(tokeny[1]) is None
    assert mistnost.hrac_podle_tokenu(tokeny[2]) == 1


def test_opusteni_bez_spojeni_a_posledniho_hrace():
    mistnost, _ = mistnost_s_hraci("A")

    assert mistnost.opustit(0) == set()
    assert mistnost.hraci == []


def test_rozehranou_hru_nelze_opustit():
    mistnost, _ = mistnost_s_hraci("A", "B")
    mistnost.start(0)

    odmitne(mistnost, lambda: mistnost.opustit(1),
            "Rozehranou hru nelze opustit.")


def test_po_odchodu_zakladatele_prejde_role_na_dalsiho():
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C")
    assert mistnost.pohled(0)["zakladatel"]
    assert not mistnost.pohled(1)["zakladatel"]

    mistnost.opustit(0)

    novy = mistnost.hrac_podle_tokenu(tokeny[1])
    dalsi = mistnost.hrac_podle_tokenu(tokeny[2])
    assert mistnost.pohled(novy)["zakladatel"]
    assert not mistnost.pohled(dalsi)["zakladatel"]
    odmitne(mistnost, lambda: mistnost.start(dalsi),
            "Hru může spustit jen ten, kdo ji založil.")
    mistnost.start(novy)
    assert [hrac["jmeno"] for hrac in mistnost.hra.hraci] == ["B", "C"]


# ------------------------------------------------------------- čas a hranice

@pytest.mark.parametrize("stari, neaktivni", [
    (0, False),
    (MAX_STARI_MISTNOSTI, False),
    (MAX_STARI_MISTNOSTI + 1, True),
], ids=["cerstva", "presne_na_hranici", "po_hranici"])
def test_neaktivita_se_pocita_z_predaneho_casu(stari, neaktivni):
    mistnost = Mistnost("ABCD", CAS)

    assert mistnost.je_neaktivni(CAS + stari) is neaktivni


def test_modul_nezavisi_na_webu_souborech_ani_hodinach():
    """Hranice vrstvy service (docs/ARCHITEKTURA.md, oddíl Vrstvy)."""
    strom = ast.parse(Path(mistnosti.__file__).read_text("utf-8"))
    importy = set()
    for uzel in ast.walk(strom):
        if isinstance(uzel, (ast.Import, ast.ImportFrom)):
            # i importovaná jména: „from . import uloziste“ má modul jen v nich
            nazvy = [alias.name for alias in uzel.names]
            if isinstance(uzel, ast.ImportFrom) and uzel.module:
                nazvy.append(uzel.module)
            for nazev in nazvy:
                importy.update(nazev.split("."))
    zakazane = {"fastapi", "starlette", "pydantic", "os", "pathlib", "time",
                "datetime", "random", "uloziste", "server"}

    assert "engine" in importy, "kontrola nenašla žádné importy"
    assert not importy & zakazane
