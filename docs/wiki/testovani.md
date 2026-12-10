# Testování

## Automatické testy
- Worker: `run-tests`.
- Na serveru (repozitář `self_hosting`): `server/testing/test.sh kralovske_rosady staging` (nebo `main`). Běží pytest v Dockeru (`python:3.12-slim`) nad commitnutým stavem větve, trvá asi 15 s.
- Lokálně: `pip install -r requirements-dev.txt` a `python -m pytest`.
- Výsledek 2026-12-10 na `staging` (KR-030): **435 prošlo**, 1 varování (`httpx` se Starlette `TestClient` je zastaralé).

| Soubor | Co hlídá |
|---|---|
| `tests/test_engine.py` | pravidla karet, vyhodnocení, skóre, 60 náhodných celých her včetně uložení a načtení |
| `tests/test_nejednoznacna_pravidla.py` | rozhodnutí, která originální pravidla neříkají (README), včetně toho, že po `start` je na tahu zakladatel |
| `tests/test_server.py` | lobby, založení s neplatným jménem, cizí token (i mimo ASCII), tah, restart, neplatné zprávy, opuštění, katalog; odmítnutí tahu mimo pořadí, cizího Převleku a Zrádce, `start` a „za všechny“ od nezakladatele; předání role (lobby, hra, odmítnutí), převzetí po limitu odpojení (čas se nastaví, bez čekání) a jeho odmítnutí, stav po limitu přijde sám, starý soubor bez pole `zakladatel`; jména s HTML do 20 znaků beze změny, delší odmítnutá s 422; Sál slávy (jeden záznam s pořadím a body, bez zdvojení po opakovaném uložení i po restartu), smazání neaktivní místnosti při načtení, přeskočení souboru s nevalidním JSON nebo nečekaným tvarem (a jeho kód nedostane nová místnost); poškozený nebo nečitelný Sál slávy a vadný záznam v něm, přerušený zápis Sálu slávy a druhý zápis místnosti |
| `tests/test_mistnosti.py` | místnost bez serveru: připojení a jeho odmítnutí, `start` jen zakladatelem, *Pokračovat za všechny*, opuštění lobby, přechod role zakladatele po odchodu z lobby a posun jeho indexu, předání a převzetí role podle předaného času, otočení pořadí při startu po předání, načtení a kontrola pole `zakladatel`, neaktivita podle předaného času, modul nezávisí na webu, souborech ani hodinách |
| `tests/test_demo.py` | E2E scénáře dema M1 D1–D3 ([SPECIFIKACE](../SPECIFIKACE.md) §2a) přes REST a WebSocket: lobby se 4 hráči, partie 2–4 hráčů do konce (skryté karty, Převlek, Zrádce, *Pokračovat* za sebe i za všechny, Sál slávy), restart uprostřed kola (D1–D3); návrat z jiného zařízení s jednorázovým odkazem, odebrání hráče v lobby a ukončení rozehrané hry, předání role a převzetí po 10 minutách odpojení s posunutým časem (D4–D6). Karty se rozdávají s pevným seedem. Po zavření spojení testy čekají přes neplatnou zprávu (`Stul.srovnej`), protože TestClient obsluhu zavřeného spojení zruší a není jisté, jestli stihla rozeslat stav |
| `tests/pomocne.py`, `tests/conftest.py` | sdílené pomůcky testů: náhodný platný krok enginu, testovací klient, továrna aplikace pro skutečný uvicorn, založení hry, čtení stavu, dočasná složka s daty (bez vlastních testů) |
| `tests/test_limity.py` | čištění jmen (řídicí a neviditelné znaky), zpráva WebSocketu nad 4096 bajtů a přesně na limitu, 51. místnost, uvolnění místa smazáním neaktivní nebo opuštěné místnosti, akce ve smazané místnosti, stará kopie souboru místnosti |
| `tests/test_logy.py` | log bez tokenů, IP a jmen: `--no-access-log` v `Dockerfile`, události místností a chyby načtení v logu aplikace, výstup skutečného uvicornu spuštěného s přepínači z `Dockerfile` (založení, tah, platný i neplatný token, neznámá cesta) |
| `tests/test_web.py` | `web/app.js` používá `innerHTML` jen s konstantou `KORUNA`; web neodkazuje na obrázky obálky; odkaz k ručnímu zkopírování (KR-020): pole jen pro čtení v lobby a v dialogu návratu, označení jedním klepnutím, schránka jen na zabezpečené adrese, bez schránky pole zůstane bez časovače a po odchodu z lobby zmizí |
| `tests/test_smoke.py` | `scripts/smoke_partie.py`: `--help` doběhne, skript importuje jen standardní knihovnu a `websockets`, nedostupný server vrátí kód 1, partie 2 a 4 hráčů proti skutečnému uvicornu projde a ve výstupu není žádný token |
| `tests/test_zavislosti.py` | všechny řádky `requirements*.txt` (kromě `-r`) mají pevnou verzi `==` |
| `tests/test_docker.py` | `Dockerfile` má `USER 1000:1000`, `TZ=Europe/Prague`, ověřuje při sestavení soubor zóny a předá `/data` před `VOLUME`; `.dockerignore` vyřadí podklady mimo obraz a nic potřebného; datum v Sálu slávy v zóně z `Dockerfile` je místní. Obraz se nesestavuje |

Nepokryté (stav 2026-11-29): chování webu v prohlížeči (`web/`), příprava obrázků, sestavení obrazu.

**Jména s HTML (KR-017, rozhodl vedoucí 2026-11-29):** zadání chtělo, aby `<script>alert(1)</script>` a `"><img src=x onerror=1>` prošly do stavu beze změny. Mají ale 25 a 23 znaků a limit jména je 20 ([SPECIFIKACE](../SPECIFIKACE.md) §4.2). Testuje se proto průchod zkrácených variant `<script>a()</script>` a `"><img onerror=1>` do lobby, hry, záznamů i souboru místnosti a zvlášť to, že server obě původní jména odmítne s 422. Limit se nemění.

## Audit závislostí
2026-11-29: `pip-audit` nad všemi 29 pevnými verzemi z `requirements*.txt` nenašel žádnou známou zranitelnost [spuštěno].

## Demo M1: scénář → test
Scénáře jsou v [SPECIFIKACE](../SPECIFIKACE.md) §2a. Server a WebSocket hlídají E2E testy, web jen ruční checklist níže.

| Scénář | E2E test | Ručně (checklist) |
|---|---|---|
| D1 Založení a pozvání | `test_scenar_d1` | D1 |
| D2 Partie do konce a Sál slávy | `test_scenar_d2`, `test_datum_v_sali_slavy_je_mistni_cas`; běžící server `scripts/smoke_partie.py` | D2 |
| D3 Výpadek a restart | `test_scenar_d3` | D3 |
| D4 Návrat z jiného zařízení | `test_scenar_d4` | D4 |
| D5 Odebrání hráče a ukončení hry | `test_scenar_d5` | D5 |
| D6 Předání a převzetí role | `test_scenar_d6` (převzetí po 10 minutách jen tady) | D6, jen předání |

## Smoke test běžícího serveru
`scripts/smoke_partie.py` založí hru, připojí smyšlené hráče („Smoke …“), dohraje partii přes skutečný WebSocket náhodnými platnými tahy a ověří, že je v Sálu slávy právě jednou. Kód 0 = prošlo, 1 = chyba s hláškou. Tokeny nevypisuje. Partie zůstane v Sálu slávy serveru, proto se pouští na náhled, ne na trvalou instanci.

```bash
# náhled (skript je v obrazu)
docker exec preview-kralovske-rosady python scripts/smoke_partie.py --hracu 3
# odkudkoli s Pythonem a websockets
python scripts/smoke_partie.py --url http://server.tail0a0509.ts.net:8204 --hracu 2
```

Ověřeno 2026-12-10 proti uvicornu v Dockeru (`python:3.12-slim`): partie pro 2, 3 i 4 hráče prošly, nedostupný server vrátil 1.

## Ruční checklist partie (demo M1)
Na náhledu ze `staging` před sloučením do `main`, nebo na trvalé instanci po aktualizaci. Aspoň dvě zařízení (PC a tablet nebo druhý prohlížeč v anonymním okně). Před testem M1 se Sál slávy náhledu vyčistí (rozhodnutí 2026-11-29).

**D1 Založení a pozvání**
1. Založit hru, *Zkopírovat odkaz pro ostatní*. Na `http://` se odkaz ukáže v poli, které jde označit jedním klepnutím a nezmizí.
2. Druhé zařízení se připojí odkazem, další kódem. Duplicitní jméno je odmítnuté.
3. Všichni vidí stejný seznam se zelenou tečkou, zakladatel má korunu a *Spustit hru*.

**D2 Partie do konce a Sál slávy**
4. Spustit hru. Každý vidí jen svou ruku a cizí zakryté karty jako rub. První táhne zakladatel.
5. Zkusit táhnout mimo pořadí (hláška „Nejsi na tahu.“).
6. Převlek a Zrádce: rozhodnutí vidí jen vlastník, ostatní čekají.
7. Konec kola: výsledky, *Pokračovat*, zakladatel pokračuje za všechny.
8. Po 6. kole konečné pořadí; v *Sál slávy* je partie právě jednou, s místním časem.

**D3 Výpadek a restart**
9. Vypnout Wi-Fi na jednom zařízení a zapnout: pruh *odpojeno*, pak se samo připojí.
10. Restart kontejneru během hry (`docker compose restart`, u náhledu `docker restart preview-kralovske-rosady`): hra pokračuje.

**D4 Návrat z jiného zařízení**
11. Hráč zavře hru, zakladatel u něj klikne *Vydat návratový odkaz*. Odkaz otevřený na jiném zařízení pokračuje se stejnou rukou; v průběhu hry je „Zakladatel vydal návratový odkaz pro …“.
12. Původní zařízení po otevření hlásí, že do hry nepatří, a hru zapomene. Druhé otevření odkazu hlásí „Odkaz neplatí. Požádej zakladatele o nový.“.
13. Odkaz otevřený na zařízení zakladatele se nejdřív zeptá, jestli smí přepsat jeho hru, a po *Zrušit* zůstane zakladatelem.

**D5 Odebrání hráče a ukončení hry**
14. V lobby ✕ u hráče a potvrzení: odebraný je na úvodu s hláškou „Zakladatel tě ze hry odebral.“, ostatní vidí nový seznam.
15. Ve hře *Ukončit hru* a potvrzení: všichni jsou na úvodu s hláškou „Zakladatel hru ukončil.“, hra zmizí z *Moje hry*, Sál slávy beze změny.

**D6 Předání role**
16. Předat roli v lobby i ve hře: nový zakladatel má korunu, *Pokračovat za všechny*, *Ukončit hru* a *Vydat návratový odkaz*. Převzetí po 10 minutách se ručně nezkouší, hlídá ho `test_scenar_d6` (rozhodnutí 2026-11-29).

**Po partii**
17. `docker logs kralovske-rosady 2>&1 | grep -c "token="` vrací 0 (u náhledu jeho jméno kontejneru `preview-kralovske-rosady`) a v logu nejsou IP adresy hráčů ani jejich jména.
