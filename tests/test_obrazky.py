"""Příprava obrázků pro web (rosady/obrazky.py)."""

from PIL import Image

from rosady.karty import KARTY, KATEGORIE
from rosady.obrazky import priprav


def _synteticke_zdroje(zdroje):
    """Malé jednobarevné PNG místo skutečných podkladů, ať je test rychlý.

    Pozadí hlavního menu mezi nimi je schválně: priprav() ho má nechat být.
    """
    podklady = zdroje / "karty_podklady"
    podklady.mkdir(parents=True)
    ilustrace = [info["soubor"] for info in KARTY.values()]
    znaky = [f"{KARTY[info['specialista']]['soubor']}_znak" for info in KATEGORIE.values()]
    cesty = [podklady / f"{nazev}.png" for nazev in ilustrace + znaky]
    cesty.append(zdroje / "pozadi_hlavni_menu.png")
    for cesta in cesty:
        Image.new("RGB", (8, 8)).save(cesta)


def test_priprav_vytvori_jen_ilustrace_a_znaky(tmp_path):
    zdroje, cil = tmp_path / "zdroje", tmp_path / "obrazky"
    _synteticke_zdroje(zdroje)

    pocet = priprav(zdroje, cil)

    assert not (cil / "pozadi.webp").exists(), "priprav() nesmí vytvořit pozadi.webp"
    assert sorted(cesta.name for cesta in cil.iterdir()) == ["ilustrace", "znaky"]
    assert pocet == len(KARTY) + len(KATEGORIE)
