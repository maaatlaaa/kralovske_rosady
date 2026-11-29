"""Hlídá, že verze závislostí jsou pevné a cizí vydání nerozbije testy ani sestavení."""

from pathlib import Path

import pytest
from packaging.requirements import InvalidRequirement, Requirement

KOREN = Path(__file__).resolve().parent.parent
SOUBORY = sorted(KOREN.glob("requirements*.txt"))


def radky_se_zavislostmi(soubor):
    """Vrátí dvojice (číslo řádku, text) bez komentářů, prázdných řádků a odkazů -r."""
    for cislo, radek in enumerate(soubor.read_text(encoding="utf-8").splitlines(), 1):
        text = radek.split("#", 1)[0].strip()
        if text and not text.startswith("-r "):
            yield cislo, text


def ma_pevnou_verzi(text):
    """Pevná verze = právě jedna podmínka s operátorem == a bez zástupné hvězdičky."""
    try:
        podminky = list(Requirement(text).specifier)
    except InvalidRequirement:
        return False
    if len(podminky) != 1:
        return False
    return podminky[0].operator == "==" and "*" not in podminky[0].version


def test_soubory_se_zavislostmi_existuji():
    nazvy = {soubor.name for soubor in SOUBORY}
    assert {"requirements.txt", "requirements-dev.txt"} <= nazvy


@pytest.mark.parametrize("soubor", SOUBORY, ids=lambda soubor: soubor.name)
def test_vsechny_verze_jsou_pevne(soubor):
    nepevne = [f"řádek {cislo}: {text}"
               for cislo, text in radky_se_zavislostmi(soubor)
               if not ma_pevnou_verzi(text)]
    assert not nepevne, f"{soubor.name} má řádky bez pevné verze (==): {nepevne}"


@pytest.mark.parametrize("text", [
    "fastapi==0.165.0",
    "uvicorn[standard]==0.55.0",
    'uvloop==0.23.0; sys_platform != "win32"',
])
def test_kontrola_prijme_pevnou_verzi(text):
    assert ma_pevnou_verzi(text)


@pytest.mark.parametrize("text", [
    "fastapi",
    "fastapi>=0.115",
    "fastapi~=0.115",
    "fastapi!=0.115",
    "fastapi<1",
    "fastapi==0.*",
    "fastapi===0.115",
    "fastapi>=0.115,==0.165.0",
    'uvloop>=0.23; sys_platform != "win32"',
    "-e .",
])
def test_kontrola_odmitne_nepevnou_verzi(text):
    assert not ma_pevnou_verzi(text)
