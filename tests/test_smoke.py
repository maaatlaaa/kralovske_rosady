"""Skript `scripts/smoke_partie.py` (KR-030): nápověda, závislosti a partie
proti skutečnému uvicornu."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_logy import pockej_na_server, prikaz_serveru, volny_port

KOREN = Path(__file__).resolve().parent.parent
SKRIPT = KOREN / "scripts" / "smoke_partie.py"


def spust(*argumenty, timeout=120):
    return subprocess.run([sys.executable, str(SKRIPT), *argumenty],
                          capture_output=True, text=True, timeout=timeout,
                          check=False)


def test_napoveda_dobehne():
    vysledek = spust("--help")
    assert vysledek.returncode == 0, vysledek.stderr
    assert "--url" in vysledek.stdout and "--hracu" in vysledek.stdout


def test_importuje_jen_standardni_knihovnu_a_websockets():
    strom = ast.parse(SKRIPT.read_text("utf-8"))
    moduly = set()
    for uzel in ast.walk(strom):
        if isinstance(uzel, ast.Import):
            moduly |= {a.name.split(".")[0] for a in uzel.names}
        elif isinstance(uzel, ast.ImportFrom):
            moduly.add(uzel.module.split(".")[0])
    cizi = moduly - set(sys.stdlib_module_names) - {"websockets"}
    assert not cizi, f"skript importuje {cizi}"


def test_nedostupny_server_vrati_1():
    vysledek = spust("--url", f"http://127.0.0.1:{volny_port()}", timeout=30)
    assert vysledek.returncode == 1
    assert vysledek.stderr.startswith("CHYBA:")


@pytest.fixture
def server(slozka):
    port = volny_port()
    prostredi = {**os.environ, "DATA_DIR": str(slozka / "data"),
                 "OBRAZKY_DIR": str(slozka / "obrazky")}
    with subprocess.Popen(prikaz_serveru(port), cwd=KOREN, env=prostredi,
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proces:
        adresa = f"http://127.0.0.1:{port}"
        try:
            pockej_na_server(proces, adresa)
            yield adresa, slozka / "data"
        finally:
            proces.terminate()
            proces.wait(timeout=10)


@pytest.mark.parametrize("hracu", [2, 4])
def test_partie_proti_uvicornu(server, hracu):
    adresa, data = server
    vysledek = spust("--url", adresa, "--hracu", str(hracu), "--seed", "1")
    assert vysledek.returncode == 0, vysledek.stderr
    assert vysledek.stdout.startswith("OK: partie ")
    # tokeny hráčů z uložené místnosti se ve výstupu neobjeví
    for soubor in (data / "mistnosti").glob("*.json"):
        for hrac in json.loads(soubor.read_text("utf-8"))["hraci"]:
            assert hrac["token"] not in vysledek.stdout + vysledek.stderr
