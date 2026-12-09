"""Jednotkové testy místnosti bez serveru a bez souborů (`rosady/mistnosti.py`)."""

import ast
from pathlib import Path

import pytest

from rosady import mistnosti
from rosady.engine import TAH, VYHODNOCENI, ChybaHry
from rosady.karty import MAX_HRACU
from rosady.mistnosti import (MAX_STARI_MISTNOSTI, ODPOJENI_ZAKLADATELE,
                              Mistnost, NeplatneJmeno)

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


@pytest.mark.parametrize("odchazi, zakladatel_po, jmeno", [
    (0, 0, "B"),   # nižší index: zakladatel se posune dopředu
    (1, 1, "C"),   # sám zakladatel: roli dostane další v pořadí
    (2, 1, "B"),   # vyšší index: beze změny
], ids=["pred_zakladatelem", "zakladatel", "za_zakladatelem"])
def test_odchod_z_lobby_posune_index_zakladatele(odchazi, zakladatel_po, jmeno):
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C", "D")
    mistnost.predat(0, 1, CAS)

    mistnost.opustit(odchazi)

    assert mistnost.zakladatel == zakladatel_po
    assert jmena(mistnost)[mistnost.zakladatel] == jmeno
    assert mistnost.hrac_podle_tokenu(tokeny[odchazi]) is None


def test_odchod_posledniho_zakladatele_preda_roli_prvnimu():
    mistnost, _ = mistnost_s_hraci("A", "B", "C")
    mistnost.predat(0, 2, CAS)

    mistnost.opustit(2)

    assert mistnost.zakladatel == 0
    assert jmena(mistnost)[mistnost.zakladatel] == "A"


# --------------------------------------- odebrání hráče a ukončení (KR-018)

def test_zakladatel_odebere_hrace_z_lobby():
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C")
    spojeni_b, spojeni_c = object(), object()
    mistnost.spojeni = {tokeny[1]: {spojeni_b}, tokeny[2]: {spojeni_c}}

    zavrit = mistnost.odebrat(0, 1)

    assert zavrit == {spojeni_b}
    assert jmena(mistnost) == ["A", "C"]
    assert mistnost.spojeni == {tokeny[2]: {spojeni_c}}
    assert mistnost.hrac_podle_tokenu(tokeny[1]) is None
    assert mistnost.zakladatel == 0


def test_odebrani_se_jmenem_overi_ze_index_ukazuje_na_stejneho_hrace():
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C")
    # B mezitím odešel, C se posunul na index 1; zakladatel klikl na B
    mistnost.opustit(1)

    odmitne(mistnost, lambda: mistnost.odebrat(0, 1, "B"),
            "Seznam hráčů se mezitím změnil, zkus to znovu.")
    assert jmena(mistnost) == ["A", "C"]

    mistnost.odebrat(0, 1, "C")
    assert jmena(mistnost) == ["A"]
    assert mistnost.hrac_podle_tokenu(tokeny[2]) is None


def test_odebrani_pred_zakladatelem_posune_jeho_index():
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C")
    mistnost.predat(0, 2, CAS)

    assert mistnost.odebrat(2, 0) == set()

    assert jmena(mistnost) == ["B", "C"]
    assert mistnost.zakladatel == 1
    assert mistnost.hrac_podle_tokenu(tokeny[2]) == 1


@pytest.mark.parametrize("ja, koho, text", [
    (1, 2, "Hráče může odebrat jen zakladatel."),
    (1, 0, "Hráče může odebrat jen zakladatel."),
    (0, 0, "Sebe neodebereš, na to je tlačítko Opustit."),
    (0, 3, "Takový hráč ve hře není."),
    (0, -1, "Takový hráč ve hře není."),
    (0, True, "Takový hráč ve hře není."),
], ids=["nezakladatel", "nezakladatel_zakladatele", "sebe", "mimo_rozsah",
        "zaporny", "bool"])
def test_neplatne_odebrani_se_odmitne(ja, koho, text):
    mistnost, _ = mistnost_s_hraci("A", "B", "C")

    odmitne(mistnost, lambda: mistnost.odebrat(ja, koho), text)


def test_z_rozehrane_hry_nejde_odebrat():
    mistnost, _ = mistnost_s_hraci("A", "B", "C")
    mistnost.start(0)

    odmitne(mistnost, lambda: mistnost.odebrat(0, 1),
            "Z rozehrané hry nejde nikoho odebrat.")


@pytest.mark.parametrize("ve_hre", [False, True], ids=["lobby", "hra"])
def test_zakladatel_ukonci_hru_a_dostane_vsechna_spojeni(ve_hre):
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C")
    if ve_hre:
        mistnost.start(0)
    a1, a2, b = object(), object(), object()
    mistnost.spojeni = {tokeny[0]: {a1, a2}, tokeny[1]: {b}}

    assert mistnost.ukoncit(0) == {a1, a2, b}
    assert mistnost.spojeni == {}


def test_hru_ukonci_jen_zakladatel():
    mistnost, tokeny = mistnost_s_hraci("A", "B")
    mistnost.start(0)
    mistnost.spojeni = {tokeny[1]: {object()}}
    spojeni_pred = dict(mistnost.spojeni)

    odmitne(mistnost, lambda: mistnost.ukoncit(1),
            "Hru může ukončit jen zakladatel.")
    assert mistnost.spojeni == spojeni_pred


# ------------------------------------------------- předání a převzetí role

def test_predani_role_v_lobby():
    mistnost, _ = mistnost_s_hraci("A", "B", "C")

    mistnost.predat(0, 2, CAS)

    assert mistnost.zakladatel == 2
    assert mistnost.pohled(2)["zakladatel"]
    assert not mistnost.pohled(0)["zakladatel"]
    assert all(mistnost.pohled(ja)["zakladatel_index"] == 2 for ja in range(3))
    assert mistnost.do_slovniku()["zakladatel"] == 2
    odmitne(mistnost, lambda: mistnost.start(0),
            "Hru může spustit jen ten, kdo ji založil.")


def test_po_predani_v_lobby_zacina_hru_novy_zakladatel():
    mistnost, tokeny = mistnost_s_hraci("A", "B", "C", "D")
    mistnost.predat(0, 2, CAS)

    mistnost.start(2)

    # pořadí se otočí: zakladatel první, ostatní ve stejném sledu za ním
    assert jmena(mistnost) == ["C", "D", "A", "B"]
    assert [h["jmeno"] for h in mistnost.hra.hraci] == ["C", "D", "A", "B"]
    assert mistnost.zakladatel == 0 and mistnost.hra.na_tahu == 0
    assert mistnost.hrac_podle_tokenu(tokeny[2]) == 0
    assert mistnost.hrac_podle_tokenu(tokeny[0]) == 2


def test_predani_role_ve_hre_se_zapise_do_prubehu():
    mistnost, _ = mistnost_s_hraci("A", "B")
    mistnost.start(0)

    mistnost.predat(0, 1, CAS)

    assert mistnost.hra.zaznamy[-1] == \
        "A předal(a) roli zakladatele hráči B."
    mistnost.hra.faze = VYHODNOCENI
    odmitne(mistnost, lambda: mistnost.pokracovat(0, True),
            "Za všechny může pokračovat jen zakladatel.")
    mistnost.pokracovat(1, True)


@pytest.mark.parametrize("ja, komu, text", [
    (1, 2, "Roli může předat jen zakladatel."),
    (1, 0, "Roli může předat jen zakladatel."),
    (0, 0, "Zakladatel už jsi ty."),
    (0, 3, "Takový hráč ve hře není."),
    (0, -1, "Takový hráč ve hře není."),
    (0, True, "Takový hráč ve hře není."),
    (0, "1", "Takový hráč ve hře není."),
], ids=["nezakladatel", "nezakladatel_zpet", "sam_sobe", "mimo_rozsah",
        "zaporny", "bool", "retezec"])
def test_neplatne_predani_se_odmitne(ja, komu, text):
    mistnost, _ = mistnost_s_hraci("A", "B", "C")

    odmitne(mistnost, lambda: mistnost.predat(ja, komu, CAS), text)


def odpojeny_zakladatel(ted=CAS):
    """Rozehraná hra A, B; A (zakladatel) nemá spojení od `ted`, B je připojený."""
    mistnost, tokeny = mistnost_s_hraci("A", "B")
    mistnost.start(0)
    mistnost.spojeni[tokeny[1]] = {"spojeni-b"}
    mistnost.hlidej_zakladatele(ted)
    return mistnost, tokeny


def test_prevzeti_po_limitu():
    mistnost, _ = odpojeny_zakladatel()
    pozde = CAS + ODPOJENI_ZAKLADATELE + 1

    assert mistnost.pohled(1, pozde)["lze_prevzit"]
    mistnost.prevzit(1, pozde)

    assert mistnost.zakladatel == 1
    assert mistnost.hra.zaznamy[-1] == "B převzal(a) roli zakladatele."
    stav = mistnost.pohled(1, pozde)
    assert stav["zakladatel"] and not stav["lze_prevzit"]


@pytest.mark.parametrize("za", [0, ODPOJENI_ZAKLADATELE - 1,
                                ODPOJENI_ZAKLADATELE],
                         ids=["hned", "pred_limitem", "presne_na_limitu"])
def test_prevzeti_pred_limitem_se_odmitne(za):
    mistnost, _ = odpojeny_zakladatel()

    assert not mistnost.pohled(1, CAS + za)["lze_prevzit"]
    odmitne(mistnost, lambda: mistnost.prevzit(1, CAS + za),
            "Zakladatel tu byl nedávno, roli zatím převzít nejde.")


def test_pripojeny_zakladatel_roli_neda():
    mistnost, tokeny = odpojeny_zakladatel()
    mistnost.spojeni[tokeny[0]] = {"spojeni-a"}
    mistnost.hlidej_zakladatele(CAS + 5)
    pozde = CAS + 10 * ODPOJENI_ZAKLADATELE

    assert not mistnost.pohled(1, pozde)["lze_prevzit"]
    odmitne(mistnost, lambda: mistnost.prevzit(1, pozde),
            "Zakladatel tu byl nedávno, roli zatím převzít nejde.")


def test_odpojeni_se_pocita_od_posledniho_odchodu():
    mistnost, tokeny = odpojeny_zakladatel()
    # zakladatel se vrátil a znovu odešel: čas běží od nového odchodu
    mistnost.spojeni[tokeny[0]] = {"spojeni-a"}
    mistnost.hlidej_zakladatele(CAS + 500)
    del mistnost.spojeni[tokeny[0]]
    mistnost.hlidej_zakladatele(CAS + 550)

    assert not mistnost.lze_prevzit(CAS + ODPOJENI_ZAKLADATELE + 1)
    assert mistnost.lze_prevzit(CAS + 550 + ODPOJENI_ZAKLADATELE + 1)
    assert mistnost.zbyva_do_prevzeti(CAS + 550) == ODPOJENI_ZAKLADATELE


def test_zakladatel_roli_neprevezme_sam_od_sebe():
    mistnost, _ = odpojeny_zakladatel()

    odmitne(mistnost, lambda: mistnost.prevzit(0, CAS + 10_000),
            "Zakladatel už jsi ty.")


def test_bez_casu_nejde_prevzit():
    mistnost, _ = odpojeny_zakladatel()

    assert not mistnost.pohled(1)["lze_prevzit"]


def test_novy_zakladatel_se_odpocitava_od_predani():
    mistnost, _ = mistnost_s_hraci("A", "B", "C")
    mistnost.spojeni[mistnost.hraci[0]["token"]] = {"spojeni-a"}
    mistnost.hlidej_zakladatele(CAS)

    # C není připojený: ostatní ho můžou nahradit až po limitu od předání
    mistnost.predat(0, 2, CAS + 100)

    assert not mistnost.lze_prevzit(CAS + ODPOJENI_ZAKLADATELE + 1)
    assert mistnost.lze_prevzit(CAS + 100 + ODPOJENI_ZAKLADATELE + 1)


def test_stara_data_bez_zakladatele_maji_zakladatele_0():
    mistnost, _ = mistnost_s_hraci("A", "B")
    data = mistnost.do_slovniku()
    del data["zakladatel"]

    nactena = Mistnost.ze_slovniku(data)

    assert nactena.zakladatel == 0
    assert nactena.pohled(0)["zakladatel"]


def test_zakladatel_se_ulozi_a_nacte():
    mistnost, _ = mistnost_s_hraci("A", "B", "C")
    mistnost.predat(0, 2, CAS)

    nactena = Mistnost.ze_slovniku(mistnost.do_slovniku())

    assert nactena.zakladatel == 2


@pytest.mark.parametrize("hodnota", [3, -1, True, "1", None, 1.0])
def test_neplatny_zakladatel_v_datech_se_odmitne(hodnota):
    mistnost, _ = mistnost_s_hraci("A", "B", "C")
    data = mistnost.do_slovniku()
    data["zakladatel"] = hodnota

    with pytest.raises(TypeError):
        Mistnost.ze_slovniku(data)


# ------------------------------------------------------------- čas a hranice

# --------------------------------------------------- návratový odkaz (KR-008)

def rozehrana(*jmena):
    mistnost, tokeny = mistnost_s_hraci(*jmena)
    mistnost.start(0)
    return mistnost, tokeny


def test_navrat_vymeni_token_a_klic_plati_jednou():
    mistnost, tokeny = rozehrana("A", "B")
    stare_spojeni = {object()}
    klic = mistnost.vydat_navrat(0, 1, CAS)
    mistnost.spojeni[tokeny[1]] = stare_spojeni

    hrac, token, zavrit = mistnost.uplatnit_navrat(klic, CAS + 10)

    assert hrac == 1 and token != tokeny[1]
    assert zavrit is stare_spojeni and tokeny[1] not in mistnost.spojeni
    assert mistnost.hrac_podle_tokenu(token) == 1
    assert mistnost.hrac_podle_tokenu(tokeny[1]) is None
    assert mistnost.navraty == {}
    with pytest.raises(ChybaHry):
        mistnost.uplatnit_navrat(klic, CAS + 20)


def test_navrat_plati_24_hodin():
    mistnost, _ = rozehrana("A", "B")
    klic = mistnost.vydat_navrat(0, 1, CAS)

    with pytest.raises(ChybaHry):
        mistnost.uplatnit_navrat(klic, CAS + mistnosti.PLATNOST_NAVRATU)
    assert mistnost.navraty == {}


def test_v_datech_je_jen_hash_klice():
    mistnost, _ = rozehrana("A", "B")
    klic = mistnost.vydat_navrat(0, 1, CAS)

    data = mistnost.do_slovniku()
    assert klic not in repr(data)
    assert data["navraty"] == {"1": {"hash": mistnosti.hash_klice(klic),
                                     "plati_do": CAS
                                     + mistnosti.PLATNOST_NAVRATU}}
    nactena = Mistnost.ze_slovniku(data)
    assert nactena.uplatnit_navrat(klic, CAS + 1)[0] == 1


def test_pripojenemu_ani_v_lobby_se_navrat_nevyda():
    mistnost, tokeny = mistnost_s_hraci("A", "B")
    odmitne(mistnost, lambda: mistnost.vydat_navrat(0, 1, CAS),
            "Návratový odkaz jde vydat až v rozehrané hře.")
    mistnost.start(0)
    mistnost.spojeni[tokeny[1]] = {object()}
    odmitne(mistnost, lambda: mistnost.vydat_navrat(0, 1, CAS),
            "B je připojený(á), odkaz nepotřebuje.")
    odmitne(mistnost, lambda: mistnost.vydat_navrat(1, 0, CAS),
            "Návratový odkaz může vydat jen zakladatel.")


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
