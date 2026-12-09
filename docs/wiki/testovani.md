# Testování

## Automatické testy
- Worker: `run-tests`.
- Na serveru (repozitář `self_hosting`): `server/testing/test.sh kralovske_rosady staging` (nebo `main`). Běží pytest v Dockeru (`python:3.12-slim`) nad commitnutým stavem větve, trvá asi 15 s.
- Lokálně: `pip install -r requirements-dev.txt` a `python -m pytest`.
- Výsledek 2026-11-28 na `staging`: **90 prošlo**, 1 varování (`httpx` se Starlette `TestClient` je zastaralé).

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
| `tests/test_zavislosti.py` | všechny řádky `requirements*.txt` (kromě `-r`) mají pevnou verzi `==` |
| `tests/test_docker.py` | `Dockerfile` má `USER 1000:1000`, `TZ=Europe/Prague`, ověřuje při sestavení soubor zóny a předá `/data` před `VOLUME`; `.dockerignore` vyřadí podklady mimo obraz a nic potřebného; datum v Sálu slávy v zóně z `Dockerfile` je místní. Obraz se nesestavuje |

Nepokryté (stav 2026-11-29): chování webu v prohlížeči (`web/`), příprava obrázků, sestavení obrazu.

**Jména s HTML (KR-017, rozhodl vedoucí 2026-11-29):** zadání chtělo, aby `<script>alert(1)</script>` a `"><img src=x onerror=1>` prošly do stavu beze změny. Mají ale 25 a 23 znaků a limit jména je 20 ([SPECIFIKACE](../SPECIFIKACE.md) §4.2). Testuje se proto průchod zkrácených variant `<script>a()</script>` a `"><img onerror=1>` do lobby, hry, záznamů i souboru místnosti a zvlášť to, že server obě původní jména odmítne s 422. Limit se nemění.

## Audit závislostí
2026-11-29: `pip-audit` nad všemi 29 pevnými verzemi z `requirements*.txt` nenašel žádnou známou zranitelnost [spuštěno].

## Ruční checklist partie
Na náhledu ze `staging` před sloučením do `main`, nebo na trvalé instanci po aktualizaci. Aspoň dvě zařízení (PC a tablet nebo druhý prohlížeč v anonymním okně).

1. Založit hru, druhé zařízení se připojí odkazem i kódem. Duplicitní jméno je odmítnuté.
2. Spustit hru. Každý vidí jen svou ruku a cizí zakryté karty jako rub.
3. Odehrát tah na obou zařízeních a zkusit táhnout mimo pořadí (hláška „Nejsi na tahu.“).
4. Převlek a Zrádce: rozhodnutí vidí jen vlastník, ostatní čekají.
5. Konec kola: výsledky, *Pokračovat*, zakladatel pokračuje za všechny.
6. Vypnout Wi-Fi na jednom zařízení a zapnout: pruh *odpojeno*, pak se samo připojí.
7. Restart kontejneru během hry (`docker compose restart`): hra pokračuje.
8. Po dohrání je hra v Sálu slávy právě jednou.
9. Po M1 navíc: návratový odkaz na třetím zařízení (hráč zavře hru, zakladatel u něj klikne *Vydat návratový odkaz*, odkaz otevřený jinde pokračuje se stejnou rukou; v průběhu hry je „Zakladatel vydal návratový odkaz pro …“; původní zařízení po otevření hlásí, že do hry nepatří, a hru zapomene; druhé otevření odkazu hlásí „Odkaz neplatí. Požádej zakladatele o nový.“; odkaz otevřený na zařízení zakladatele se nejdřív zeptá, jestli smí přepsat jeho hru, a po *Zrušit* zůstane zakladatelem), odebrání hráče v lobby (✕ u jména a potvrzení; odebraný je na úvodu s hláškou „Zakladatel tě ze hry odebral.“, ostatní vidí nový seznam), ukončení hry (*Ukončit hru* a potvrzení; všichni jsou na úvodu s hláškou „Zakladatel hru ukončil.“, hra zmizí z *Moje hry*, Sál slávy beze změny), předání role zakladatele v lobby i ve hře (převzetí po 10 minutách se ručně nezkouší, hlídá ho E2E test KR-029), odkaz k ručnímu zkopírování na `http://`.
10. Po partii: `docker logs kralovske-rosady 2>&1 | grep -c "token="` vrací 0 (u náhledu jeho jméno kontejneru `preview-kralovske-rosady`) a v logu nejsou IP adresy hráčů ani jejich jména.
