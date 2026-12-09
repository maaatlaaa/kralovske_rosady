"""Hlídá web: žádná data jako HTML (SPECIFIKACE §5, BEZPECNOST §1) a žádný
obrázek s motivem obálky vydané hry (README, Licence a původ podkladů)."""

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
APP_JS = WEB / "app.js"

# části názvů souborů s motivem obálky (zdroje/obrazky/) i z nich odvozeného pozadi.webp
OBRAZKY_OBALKY = (b"pozadi", b"main_cz")

# Jediná povolená použití innerHTML, celé řádky bez odsazení. Seznam smí jen
# klesat: nové použití sem nepatří, text se vkládá přes h() nebo textContent.
VYJIMKY = ["erb.innerHTML = KORUNA;"]

# řetězec v apostrofech nebo uvozovkách; šablony `…${x}…` konstanta nejsou
RETEZEC = r"""(?:'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")"""
DEKLARACE_KONSTANTY = re.compile(
    rf"^const KORUNA\s*=\s*{RETEZEC}(?:\s*\+\s*{RETEZEC})*\s*;", re.MULTILINE)
DEKLARACE = re.compile(r"\b(?:const|let|var)\s+KORUNA\b")


def radky_s_inner_html(zdroj):
    """Vrátí všechny řádky (bez odsazení), kde se vyskytuje innerHTML."""
    return [radek.strip() for radek in zdroj.splitlines() if "innerHTML" in radek]


def koruna_je_konstanta(zdroj):
    """KORUNA je deklarovaná jen jednou a skládá se jen z pevných řetězců."""
    return (len(DEKLARACE.findall(zdroj)) == 1
            and DEKLARACE_KONSTANTY.search(zdroj) is not None)


def test_inner_html_jen_ve_vyjimkach():
    nalezeno = radky_s_inner_html(APP_JS.read_text("utf-8"))
    # přesná shoda: selže na novém použití i na výjimce, která už v kódu není
    assert sorted(nalezeno) == sorted(VYJIMKY), (
        "innerHTML v web/app.js neodpovídá seznamu výjimek. Nové použití nahraď "
        "za h() nebo textContent, zrušenou výjimku ze seznamu smaž.")


def test_vyjimky_vkladaji_jen_korunu():
    for radek in VYJIMKY:
        assert re.fullmatch(r"\w+\.innerHTML = KORUNA;", radek), radek


def test_koruna_je_konstanta_z_kodu():
    assert koruna_je_konstanta(APP_JS.read_text("utf-8"))


@pytest.mark.parametrize("radek", [
    "prvek.innerHTML = jmeno;",
    "erb.innerHTML = KORUNA + jmeno;",
    "erb.innerHTML += KORUNA;",
    'prvek["innerHTML"] = jmeno;',
    "erb.innerHTML = KORUNA; prvek.innerHTML = jmeno;",
])
def test_kontrola_najde_nepovolene_pouziti(radek):
    zdroj = f"  erb.innerHTML = KORUNA;\n  {radek}\n"
    assert sorted(radky_s_inner_html(zdroj)) != sorted(VYJIMKY)


@pytest.mark.parametrize("zdroj", [
    "const KORUNA = '<svg>' +\n  \"</svg>\";",
    "const KORUNA = '<svg a=\"1;2\"></svg>';",
])
def test_kontrola_prijme_konstantu(zdroj):
    assert koruna_je_konstanta(zdroj)


@pytest.mark.parametrize("zdroj", [
    "const KORUNA = jmeno;",
    "const KORUNA = '<svg>' + jmeno;",
    "const KORUNA = '<svg>' + jmeno + '</svg>';",
    "const KORUNA = `<svg>${jmeno}</svg>`;",
    "let KORUNA = '<svg></svg>';",
    "const KORUNA = '<svg></svg>';\nfunction f(x) { const KORUNA = x; }",
    "",
], ids=["promenna", "pripojena_promenna", "promenna_uprostred", "sablona",
        "let", "zastineni", "chybi"])
def test_kontrola_odmitne_nekonstantu(zdroj):
    assert not koruna_je_konstanta(zdroj)


def odkazy_na_obalku(slozka):
    """Soubory ve složce, které mají obrázek obálky v názvu nebo v obsahu."""
    nalezene = []
    for cesta in sorted(slozka.rglob("*")):
        if not cesta.is_file():
            continue
        nazev = cesta.relative_to(slozka).as_posix()
        text = nazev.encode("utf-8") + b"\n" + cesta.read_bytes()
        if any(obrazek in text.lower() for obrazek in OBRAZKY_OBALKY):
            nalezene.append(nazev)
    return nalezene


def test_web_neodkazuje_na_obrazky_obalky():
    assert APP_JS.is_file(), "složka web/ není, kde ji test čeká"
    assert odkazy_na_obalku(WEB) == []


@pytest.mark.parametrize("nazev, obsah", [
    ("style.css", 'body { background: url("/obrazky/pozadi.webp"); }'),
    ("index.html", '<img src="/obrazky/Main_CZ.large.png">'),
    ("pozadi.webp", ""),
])
def test_kontrola_najde_obrazek_obalky(tmp_path, nazev, obsah):
    (tmp_path / nazev).write_text(obsah, "utf-8")
    assert odkazy_na_obalku(tmp_path) == [nazev]


# --- KR-020: odkaz k ručnímu zkopírování na http:// (SPECIFIKACE §2 scénář 14) ---

INDEX_HTML = WEB / "index.html"


def prvek_podle_id(html, ident):
    """Vrátí otevírací značku prvku s daným id (nebo None)."""
    nalez = re.search(rf'<[a-z]+\b[^>]*\bid="{ident}"[^>]*>', html)
    return nalez.group(0) if nalez else None


def telo_funkce(zdroj, zacatek):
    """Vrátí kód od `zacatek` po první řádek, který začíná na `}` bez odsazení."""
    od = zdroj.index(zacatek)
    return zdroj[od:zdroj.index("\n}", od)]


@pytest.mark.parametrize("ident", ["lobby-odkaz", "navrat-odkaz"])
def test_odkaz_je_v_poli_jen_pro_cteni(ident):
    znacka = prvek_podle_id(INDEX_HTML.read_text("utf-8"), ident)
    assert znacka is not None and znacka.startswith("<input")
    assert "readonly" in znacka


def test_pole_s_odkazem_je_v_lobby():
    html = INDEX_HTML.read_text("utf-8")
    lobby = html[html.index('<section id="lobby"'):]
    lobby = lobby[:lobby.index("</section>")]
    assert 'id="lobby-odkaz"' in lobby
    # blok se ukáže, až když schránka chybí nebo selže
    assert "hidden" in prvek_podle_id(html, "lobby-odkaz-blok")


def test_schranka_se_zkousi_jen_na_zabezpecene_adrese():
    zdroj = APP_JS.read_text("utf-8")
    funkce = telo_funkce(zdroj, "async function zkopirujDoSchranky(")
    assert "!navigator.clipboard" in funkce and "isSecureContext" in funkce
    assert "navigator.clipboard.writeText(text)" in funkce
    assert "catch" in funkce and "return false" in funkce
    # do schránky se zapisuje jen tady, nikde jinde
    assert zdroj.count("navigator.clipboard.writeText") == 1


@pytest.mark.parametrize("tlacitko, pole, napoveda", [
    ("#kopirovat", "#lobby-odkaz", "#lobby-odkaz-blok"),
    ("#navrat-kopirovat", "#navrat-odkaz", "#navrat-rucne"),
])
def test_bez_schranky_zustane_odkaz_oznaceny_v_poli(tlacitko, pole, napoveda):
    zdroj = APP_JS.read_text("utf-8")
    od = zdroj.index(f'$("{tlacitko}").addEventListener("click"')
    obsluha = zdroj[od:zdroj.index("\n});", od)]
    assert "await zkopirujDoSchranky(" in obsluha
    assert f'$("{napoveda}").hidden = false' in obsluha
    assert f'oznacPole($("{pole}"))' in obsluha or "oznacPole(pole)" in obsluha
    # pole ani nápověda se nezavírají časovačem jako hláška
    assert "setTimeout" not in obsluha


@pytest.mark.parametrize("ident", ["#lobby-odkaz", "#navrat-odkaz"])
def test_pole_se_oznaci_jednim_klepnutim(ident):
    zdroj = APP_JS.read_text("utf-8")
    assert re.search(rf'for \(const id of \[[^\]]*"{ident}"[^\]]*\]\) {{\n'
                     r'  \$\(id\)\.addEventListener\("click", \(e\) => oznacPole\(e\.target\)\);',
                     zdroj)
    funkce = telo_funkce(zdroj, "function oznacPole(")
    assert "select()" in funkce and "setSelectionRange(0, pole.value.length)" in funkce


def test_pole_s_odkazem_zmizi_po_odchodu_z_lobby():
    """Po odchodu z lobby (Opustit, odebrání, start hry) se pole schová a vyprázdní,
    aby se po návratu do stejné lobby neukázalo samo (SPECIFIKACE §2 scénář 14)."""
    funkce = telo_funkce(APP_JS.read_text("utf-8"), "function ukaz(")
    assert 'obrazovka !== "lobby"' in funkce
    assert '$("#lobby-odkaz-blok").hidden = true' in funkce
    assert '$("#lobby-odkaz").value = ""' in funkce
