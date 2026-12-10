Stav: doplněno v Claude session s Matoušem (2026-11-28), popisuje `staging` v commitu `2311b24`; zkontrolováno proti kódu 2026-11-28 (`c67e028`, kód beze změny)

# kralovske_rosady: specifikace (zadání)

Co se staví. Worker podle ní pracuje a nic, co tu není, nedomýšlí. Brief (cíl, priority, rozhodnutí): [PROJEKT.md](PROJEKT.md). Moduly: [ARCHITEKTURA.md](ARCHITEKTURA.md).

**Značky:**
- **[kód]** platí dnes a vyplývá z kódu,
- **[test]** platí dnes a hlídá to test,
- **[KR-0xx]** se teprve staví v uvedeném úkolu milníku M1 (`_state/kralovske_rosady/TASKS.md`).

Hodnoty označené „návrh“ navrhla session. Změna je rozhodnutí Matouše.

## 1. Uživatelé a role
Účty ani hesla nejsou. Hráč se pozná podle **tokenu**: náhodný řetězec, který dostane při založení nebo připojení. Token si uloží prohlížeč (`localStorage`, klíč `rosady_hry`).

| Role | Kdo | Co smí |
|---|---|---|
| **Hráč** | kdo má platný token místnosti | vidět svou ruku a veřejný stav hry [kód] [test `test_pohled_skryva_cizi_karty`]; táhnout, jen když je na tahu [test `test_hrac_mimo_tah_nevylozi`]; rozhodnout jen svůj Převlek nebo Zrádce [test `test_cizi_volbu_nikdo_jiny_nerozhodne`]; potvrdit výsledky kola za sebe [kód]; opustit lobby [kód] [test `test_opusteni_lobby`]; převzít roli zakladatele, když je zakladatel odpojený déle než 10 minut [test `test_prevzeti_po_limitu_odpojeni`, `test_prevzeti_pred_limitem_se_odmitne`] |
| **Zakladatel** | hráč s indexem v poli `zakladatel` místnosti (§3.1): na začátku ten, kdo místnost založil, pak komu roli předal nebo kdo ji převzal | vše jako hráč a navíc: spustit hru [test `test_lobby_a_start`, `test_start_od_nezakladatele_se_odmitne`]; pokračovat po kole za všechny [test `test_pokracovat_za_vsechny_od_nezakladatele_se_odmitne`]; odebrat hráče v lobby [test `test_odebrani_hrace_v_lobby`, `test_neplatne_odebrani_se_odmitne`]; ukončit hru v jakékoli fázi [test `test_ukonceni_rozehrane_hry`, `test_ukonceni_od_nezakladatele_se_odmitne`]; předat roli jinému hráči [test `test_predani_role_ve_hre`, `test_neplatne_predani_se_odmitne`]; vydat návratový odkaz odpojenému hráči ve hře [test `test_platny_navrat`, `test_neplatne_vydani_navratu_se_odmitne`, `test_pripojenemu_hraci_se_odkaz_nevyda`] |
| **Správce** | Matouš na serveru | nasazení, úprava a mazání souborů v `data/` podle [wiki](wiki/README.md). V aplikaci žádnou roli nemá. |

- Zakladatel nemůže táhnout za jiné, vidět cizí ruku ani rozhodovat cizí Převlek a Zrádce.
- Když zakladatel opustí lobby, roli dostane další hráč v pořadí (po posledním první) a indexy ostatních se posunou [test `test_odchod_z_lobby_posune_index_zakladatele`].
- Všechny kontroly „jen zakladatel“ jdou přes pole `zakladatel` [kód `Mistnost.je_zakladatel`].
- Engine umí pohled diváka (`Hra.pohled(None)`), server ho nepoužívá. Diváci nejsou v rozsahu.

## 2. Scénáře
Každý scénář: kdo, co udělá, co uvidí, co se uloží.

### Dnes (kód)
1. **Založení místnosti.**
   - Hráč zadá jméno a klikne **Založit novou hru**.
   - Server vytvoří místnost se čtyřpísmenným kódem a vrátí kód a token.
   - Prohlížeč uloží `{kód: {token, jmeno, datum}}` a otevře lobby (`/#KOD`).
   - Uloží se `data/mistnosti/KOD.json`.
2. **Připojení.**
   - Hráč otevře odkaz `/#KOD` (tlačítko *Zkopírovat odkaz pro ostatní*) nebo zadá kód, pak jméno a **Připojit se**.
   - Server ho přidá na konec seznamu hráčů a všem pošle nový stav.
   - Připojení jde jen v lobby, do 6 hráčů a s jménem, které v místnosti ještě není (bez ohledu na velikost písmen).
3. **Start.** Zakladatel klikne **Spustit hru** (2–6 hráčů). Vznikne `Hra`, první táhne zakladatel [test `test_prvni_kolo_zacina_hrac_s_indexem_0`, `test_po_startu_je_na_tahu_zakladatel`]. Když zakladatel v lobby dostal roli předáním a nemá index 0, pořadí hráčů se při startu otočí, aby byl první a ostatní šli ve stejném sledu za ním [test `test_po_predani_v_lobby_zacina_hru_novy_zakladatel`]. Všem přijde stav s rukou.
4. **Tah.**
   - Hráč na tahu klepne na kartu v ruce a pak na sloupec.
   - Okamžité schopnosti se provedou podle pravidel (§5). Převlek a Zrádce čekají na rozhodnutí vlastníka (fáze `volba`).
   - Po každé akci se stav uloží a rozešle všem.
5. **Konec kola.**
   - Kolo končí, když jsou splněné všechny sloupce. Všichni vidí výsledky sloupců a klikají **Pokračovat**.
   - Zakladatel může pokračovat za všechny. Nové kolo začne, až potvrdí všichni.
6. **Konec hry a Sál slávy.**
   - Po 6. kole ukáže web konečné pořadí.
   - Server zapíše jeden záznam do `data/sal_slavy.json` (jen jednou, příznak `zapsano_do_salu`) [test `test_dohrana_hra_je_v_sali_slavy_s_poradim_a_body`, `test_opakovane_ulozeni_zaznam_v_sali_slavy_nezdvoji`, `test_po_restartu_se_zaznam_v_sali_slavy_nezdvoji`]. S poškozeným souborem hra doběhne, ale nezapíše se (§3.3).
   - Web na úvodní stránce ukazuje počty vítězství a odehrané hry (`GET /api/sal-slavy`).
7. **Návrat po výpadku na stejném zařízení.**
   - Při ztrátě spojení web ukáže pruh *odpojeno* a znovu se připojuje s prodlevou 1 s, zdvojovanou až na 15 s.
   - Po zavření okna hráč otevře stránku a v seznamu **Moje hry** klikne *Pokračovat*.
   - Server pozná hráče podle tokenu. Stav hry se po restartu serveru načte z `data/` [test `test_tah_a_ulozeni_po_restartu`].
8. **Opuštění lobby.** Hráč klikne *Opustit*. Server ho odebere, zavře jeho spojení a místnost bez hráčů smaže. Rozehranou hru opustit nejde.
9. **Neaktivní místnost.** Místnost, která se 14 dní nezměnila, se smaže při dalším startu serveru [kód `Uloziste._nacti`] [test `test_neaktivni_mistnost_se_pri_nacteni_smaze`], nebo dřív, když někdo zakládá novou hru [kód `Uloziste.nova_mistnost`] [test `test_stara_mistnost_uvolni_misto`]. Hráč, který má v tu chvíli smazanou hru otevřenou, se to dozví při další akci: dostane `neplatne` a hru zapomene [test `test_akce_ve_smazane_mistnosti_ji_neobnovi`].

### Nově v M1
10. **Návrat z jiného zařízení** [kód `Mistnost.vydat_navrat`, `Mistnost.uplatnit_navrat`].
    - Zakladatel ve hře u odpojeného hráče klikne **Vydat návratový odkaz**. Odkaz se mu ukáže v dialogu v poli, které jde označit a zkopírovat, a pošle ho hráči.
    - Hráč odkaz otevře na libovolném zařízení a pokračuje se stejnou rukou, pořadím i body [test `test_platny_navrat`].
    - Starý token přestane platit, jeho otevřená spojení dostanou „Do hry ses vrátil(a) z jiného zařízení, tady už nehraješ.“ [test `test_stary_token_po_navratu_neprojde`]. Všichni v záznamu hry vidí „Zakladatel vydal návratový odkaz pro …“.
11. **Odebrání hráče v lobby** [kód `Mistnost.odebrat`]. Zakladatel u hráče klikne ✕ a potvrdí. Odebranému se zavře spojení s hláškou a prohlížeč hru zapomene. Ostatní vidí nový seznam.
12. **Ukončení hry** [kód `Mistnost.ukoncit`, `proved`].
    - Zakladatel klikne **Ukončit hru** a potvrdí v dialogu.
    - Místnost se smaže a do Sálu slávy se nic nezapíše.
    - Všichni připojení dostanou hlášku „Zakladatel hru ukončil.“ a vrátí se na úvod.
13. **Předání a převzetí role zakladatele** [kód `Mistnost.predat`, `Mistnost.prevzit`].
    - Zakladatel u jiného hráče klikne **Předat roli** a potvrdí (v lobby i ve hře). Ve hře se to zapíše do průběhu hry.
    - Když zakladatel nemá žádné spojení déle než 10 minut, každý připojený hráč vidí **Převzít roli zakladatele**. Kdo klikne první, je zakladatel. Ve hře se to zapíše do průběhu hry.
    - Čas odpojení drží server jen v paměti; po restartu se počítá od startu serveru. Když limit uplyne, server ostatním sám pošle nový stav, aby tlačítko uviděli.
    - Nový zakladatel pak může původnímu vydat návratový odkaz. Tím se řeší zakladatel, který ztratil zařízení.
14. **Odkaz k ručnímu zkopírování** [KR-020]. Když prohlížeč nepovolí zápis do schránky (na `http://`), odkaz zůstane v poli jen pro čtení, které se označí jedním klepnutím a jde zkopírovat. Pole nezmizí po 4 s, v lobby zůstane, dokud hráč lobby neopustí. Totéž platí pro návratový odkaz (scénář 10). Na zabezpečené adrese (`https://`, `localhost`) se odkaz dál zapíše rovnou do schránky.

## 2a. Milník M1 Rodinná partie: Scénáře k vyzkoušení
Demo milníku (stav v Roadmapě v [PROJEKT.md](PROJEKT.md)). Matouš ho prokliká v náhledu ze `staging` (`http://server:8204`, jen tailnet) na aspoň dvou zařízeních (PC, tablet nebo druhý prohlížeč). Hráči si demo založí sami se smyšlenými jmény, seed ani účty nejsou potřeba.

Každý scénář je zároveň E2E test serveru a WebSocketu: `tests/test_demo.py`, jeden test na scénář (`test_scenar_d1` …), běží v `run-tests` (pytest, `TestClient`). Playwright se nepoužívá, web pokrývá ruční checklist ([wiki/testovani.md](wiki/testovani.md)).

Stav ověřený 2026-12-10 (KR-030): D1–D6 prošly v `tests/test_demo.py` (435 testů na `staging` `1c68df9`). Náhled 8204 obnovený z `1c68df9` běží a `scripts/smoke_partie.py` v něm dohrál partie pro 2, 3 i 4 hráče; v logu kontejneru není `token=`, soubory v `/data` patří UID 1000 a datum v Sálu slávy je místní čas.

| | Scénář | Dnes |
|---|---|---|
| D1 | Založení a pozvání | funguje (pole s odkazem na `http://` hotové, KR-020) |
| D2 | Partie do konce a Sál slávy | funguje; místní čas v Sálu slávy ověřen i v sestaveném obrazu náhledu (2026-12-10) |
| D3 | Výpadek a restart | funguje, hlídá E2E test |
| D4 | Návrat z jiného zařízení | funguje, hlídá E2E test (KR-008, KR-029) |
| D5 | Zakladatel odebere hráče a ukončí hru | funguje, hlídá E2E test (KR-018, KR-029) |
| D6 | Předání a převzetí role zakladatele | funguje, hlídá E2E test (KR-019, KR-029); převzetí jen E2E |

1. **D1 Založení a pozvání** (zakladatel a 1–3 hráči, každý na svém zařízení).
   - Zakladatel na PC zadá jméno a klikne **Založit novou hru**, pak *Zkopírovat odkaz pro ostatní*.
   - Na `http://` se odkaz ukáže v poli, které jde označit a zkopírovat, a pole nezmizí (KR-020).
   - Ostatní otevřou odkaz, nebo na úvodu zadají čtyřpísmenný kód, pak jméno a **Připojit se**. Jméno, které už ve hře je, se odmítne.
   - **Na konci:** všichni vidí v lobby stejný seznam hráčů se zelenou tečkou u připojených, zakladatel má korunu a tlačítko **Spustit hru**.
2. **D2 Partie do konce a Sál slávy** (2–4 hráči).
   - Zakladatel klikne **Spustit hru**. Každý vidí jen svou ruku, cizí zakryté karty jako rub. První táhne zakladatel.
   - Hráči se střídají: karta z ruky, pak sloupec. Kdo zkusí táhnout mimo pořadí, uvidí „Nejsi na tahu.“.
   - Otočený Převlek nebo Zrádce rozhoduje jen jeho vlastník, ostatní čekají.
   - Na konci kola všichni vidí výsledky sloupců a klikají *Pokračovat do dalšího kola*. Zakladatel může pokračovat za všechny.
   - **Na konci:** po 6. kole všichni vidí konečné pořadí s body. Na úvodu v *Sál slávy* je partie právě jednou, s místním časem [test `test_datum_v_sali_slavy_je_mistni_cas`] a vítězem v počtu vítězství.
3. **D3 Výpadek a restart** (hráč a správce).
   - Uprostřed kola hráč vypne Wi-Fi a zapne: nahoře je pruh *odpojeno*, pak se sám připojí.
   - Hráč zavře okno, znovu otevře stránku a v **Moje hry** klikne *Pokračovat*.
   - Správce mezitím restartuje náhled (rozcestník náhledů, *Restart*).
   - **Na konci:** hra pokračuje se stejnou rukou, body, kolem i hráčem na tahu. Nic se neztratilo.
4. **D4 Návrat z jiného zařízení** (zakladatel a hráč, který přešel z tabletu na PC).
   - Hráč zavře hru na tabletu. Zakladatel u něj (odpojený) klikne **Vydat návratový odkaz** a odkaz mu pošle.
   - Hráč odkaz otevře na PC.
   - **Na konci:** hráč na PC pokračuje se stejnou rukou, pořadím i body. V průběhu hry všichni vidí „Zakladatel vydal návratový odkaz pro …“. Tablet po otevření hlásí, že do hry už nepatří, a hru zapomene. Druhé otevření stejného odkazu nefunguje.
5. **D5 Zakladatel odebere hráče a ukončí hru**.
   - V lobby zakladatel klikne ✕ u hráče a potvrdí. Odebraný uvidí „Zakladatel tě ze hry odebral.“ a je na úvodu, ostatní vidí nový seznam.
   - V rozehrané hře zakladatel klikne **Ukončit hru** a potvrdí.
   - **Na konci:** všichni uvidí „Zakladatel hru ukončil.“ a vrátí se na úvod. Hra zmizí z *Moje hry* a v Sálu slávy nic nepřibude.
6. **D6 Předání a převzetí role zakladatele** [KR-019].
   - Zakladatel ve hře předá roli jinému hráči (*Předat roli*). Nový zakladatel má korunu a jeho tlačítka (*Pokračovat za všechny*, *Ukončit hru*, *Vydat návratový odkaz*).
   - Při ručním testu se zkouší jen předání, převzetí hlídá E2E test (rozhodnutí 2026-11-29). Nový zakladatel zavře prohlížeč a 10 minut se nevrátí. Ostatní pak vidí **Převzít roli zakladatele** a kdo klikne první, je zakladatel.
   - **Na konci:** nový zakladatel vydá původnímu návratový odkaz (D4) a partie se dohraje.

**Demo je hotové** (milník přechází do stavu „čeká na test“), když D1–D6 projdou v `tests/test_demo.py` v `run-tests` a náhled z aktuálního `staging` běží a projde v něm partie skriptem `scripts/smoke_partie.py` (úkol KR-030).

## 3. Datový model
Data jsou JSON soubory v `DATA_DIR` (výchozí `data/`, v Dockeru `/data`). Žádná databáze. Formát je kontrakt (PRAVIDLA §3.5). Nové pole se přidává s výchozí hodnotou pro starší soubory, nic se nepřejmenovává.

### 3.1 `data/mistnosti/<KOD>.json` (jedna místnost) [kód `Mistnost.do_slovniku`]
| Pole | Typ | Význam |
|---|---|---|
| `kod` | řetězec | 4 znaky z `ABCDEFGHJKLMNPQRSTUVWXYZ` (bez I a O), unikátní mezi místnostmi |
| `hraci` | pole `{jmeno, token}` | pořadí = index hráče; `token` je `secrets.token_urlsafe(16)` |
| `zmeneno` | číslo | čas poslední změny (Unix, s) |
| `zapsano_do_salu` | bool | hra už je v Sálu slávy (chybí = `false`) |
| `hra` | `null` nebo objekt 3.2 | `null` = lobby |
| `zakladatel` | celé číslo | index zakladatele v `hraci`, chybí = 0 [test `test_stary_soubor_bez_zakladatele_se_nacte`] |
| `navraty` | objekt | `{"<index hráče>": {"hash": sha256 klíče hex, "plati_do": Unix s}}`, chybí = `{}` [test `test_stary_soubor_bez_navratu_se_nacte`], pro hráče nejvýš jeden; prošlé a použité záznamy se mažou |

Každý zápis jde přes dočasný soubor `.tmp` a přejmenování [kód `zapis_atomicky`] [test `test_preruseny_druhy_zapis_mistnosti_necha_citelny_soubor`].

**Načtení při startu** [kód `Uloziste._nacti`, `Mistnost.ze_slovniku`]:
- Soubor, který nejde přečíst jako JSON nebo nemá čekaný tvar, server přeskočí, zapíše varování do logu a nechá ho beze změny. Nesmaže ho ani jako neaktivní [test `test_poskozeny_soubor_mistnosti_server_preskoci`, `test_mistnost_necekaneho_tvaru_server_preskoci`, `test_stary_soubor_necekaneho_tvaru_se_nesmaze`].
- Kontroluje se: `kod` je řetězec, `hraci` pole s textovým `jmeno` a `token`, `zmeneno` číslo, `zakladatel` celé číslo, které je index hráče, `navraty` objekt s indexy hráčů a poli `hash` (text) a `plati_do` (číslo), `hra` je `null` nebo má všechna pole 3.2 a jde z ní sestavit pohled každého hráče. Jiné hodnoty uvnitř stavu hry se neověřují.
- Kód přeskočeného souboru nedostane žádná nová místnost, takže se soubor nepřepíše [test `test_nova_mistnost_neprepise_nenacteny_soubor`].

### 3.2 Stav hry `hra` [kód `Hra.do_slovniku`]
| Pole | Typ | Význam |
|---|---|---|
| `hraci` | pole `{jmeno, balicek[], ruka[], odhozene[], cilove_karty[]}` | karty vlivu jako názvy z `karty.KARTY`, cílové karty jako `{kategorie, hodnota}` |
| `pocet` | celé číslo | počet hráčů = počet sloupců |
| `cilove_balicek` | pole `{kategorie, hodnota}` | zbylé cílové karty |
| `kolo` | celé číslo | od 0, hra má `POCET_KOL` = 6 |
| `hlavicka` | pole `{kategorie, hodnota}` | cílová karta každého sloupce |
| `sloupce` | pole polí `{karta, hrac, odkryta, pod_prevlekem}` | karty shora dolů; `pod_prevlekem` = název nebo `null` |
| `uzavrene` | pole bool | sloupec uzavřela Bouře |
| `na_tahu` | celé číslo | index hráče |
| `faze` | výčet | `tah`, `volba`, `vyhodnoceni`, `konec` |
| `volba` | `null` nebo `{typ, hrac, sloupec, index}` | `typ` je `prevlek` nebo `zradce` |
| `vysledky_kola` | pole | výsledek sloupce `{sloupec, karty[], poznamky[], soucty{hráč: body}, vitez, nejnizsi_vyhrava}` |
| `potvrdili` | pole indexů | kdo potvrdil výsledky kola |
| `zaznamy` | pole řetězců | průběh hry, nejvýš 200, hráčům se posílá posledních 50 |
| `poradi` | pole `{hrac, body}` | konečné pořadí (po `konec`) |

### 3.3 `data/sal_slavy.json` [kód `Uloziste._zapis_do_salu`]
Pole záznamů `{"datum": "RRRR-MM-DD HH:MM", "poradi": [{"jmeno", "body"}]}` v pořadí odehrání.
- Čas je místní čas serveru. `Dockerfile` nastavuje `TZ=Europe/Prague` (rozhodnutí 2026-11-28) a sestavení spadne, když obraz soubor zóny nemá [test `test_sestaveni_spadne_kdyz_v_obrazu_chybi_casova_zona`, `test_dockerfile_nastavuje_casovou_zonu`, `test_datum_v_sali_slavy_je_mistni_cas`]; mimo Docker platí zóna počítače. Záznamy zapsané starším obrazem jsou v UTC a nepřepočítávají se.
- Hráči se poznají jen podle jména. Při shodě bodů vítězí všichni se shodou.
- Zápis jde přes dočasný soubor `sal_slavy.tmp` a přejmenování [test `test_preruseny_zapis_salu_slavy_necha_puvodni_soubor`].
- **Poškozený soubor** (nejde přečíst, není to JSON nebo to není pole): `GET /api/sal-slavy` vrátí prázdné pole, soubor se nepřepíše a chyba jde do logu. Dohraná hra doběhne, do Sálu slávy se nezapíše a v souboru místnosti zůstane `zapsano_do_salu: false` [test `test_poskozeny_sal_slavy_neshodi_cteni_ani_dohrani`, `test_necitelny_sal_slavy_neshodi_cteni_ani_dohrani`]. Server zápis sám nezopakuje, správce ho doplní ručně ([wiki](wiki/sprava-her.md)).
- **Záznam nečekaného tvaru** v jinak platném poli: `GET` ho vynechá a zapíše chybu do logu. V souboru zůstane a nové záznamy se přidávají dál [test `test_vadny_zaznam_v_sali_slavy_se_neukaze_ani_nesmaze`]. Čekaný tvar: `datum` je řetězec, `poradi` neprázdné pole, každé místo má textové `jmeno` a celočíselné `body`.

### 3.4 Prohlížeč (`localStorage`) [kód `web/app.js`]
- `rosady_hry`: `{KOD: {token, jmeno, datum}}`.
- `rosady_jmeno`: naposledy zadané jméno.

## 4. Rozhraní
### 4.1 Obrazovky (`web/index.html`, `web/app.js`)
- **Úvod:** jméno, založení, připojení kódem, **Moje hry**, *Sál slávy* a *Pravidla a karty* (dialogy).
- **Lobby:** kód, seznam hráčů s příznakem připojení a korunou u zakladatele, *Zkopírovat odkaz pro ostatní*, *Spustit hru* (zakladatel), *Předat roli* u ostatních hráčů (zakladatel), *Převzít roli zakladatele* (když `lze_prevzit`), *Opustit*.
- **Hra:** cílové karty a sloupce, ruka, rozhodnutí o Převleku a Zrádci, výsledky kola, konečné pořadí, záznam průběhu, hráči s body a korunou u zakladatele, *Předat roli* (zakladatel) a *Převzít roli zakladatele* (když `lze_prevzit`). Detail karty klepnutím.
- Upozornění na tah: text a tečka v titulku stránky.
- Texty jsou česky a tykají (brief, Tón).

### 4.2 REST API [kód `vytvor_aplikaci`]
Chyby vrací `{"detail": "<text pro hráče>"}`. Chyba validace těla (FastAPI 422) má `detail` jako pole a web pak ukáže „Něco se nepovedlo.“.

| Metoda a cesta | Tělo | Odpověď | Chyby |
|---|---|---|---|
| `GET /api/katalog` | – | `{karty: {název: {soubor, hodnota, kdy, kratky, popis}}, kategorie: {název: {barva, soubor, specialista}}, barvy: [{nazev, hex, popis}], bonus_specialisty}` | – |
| `GET /api/sal-slavy` | – | pole záznamů 3.3; z poškozeného souboru prázdné pole | – |
| `POST /api/mistnosti` | `{jmeno}` | `{kod, token}` | 400 prázdné jméno, 422 délka, 503 „Na serveru je moc rozehraných her, zkus to později.“ (§6 Limity) |
| `POST /api/mistnosti/{kod}/pripojit` | `{jmeno}` | `{kod, token}`, všem se rozešle stav | 404 kód neexistuje, 409 hra začala / plno / jméno je obsazené, 400, 422 |
| `POST /api/mistnosti/{kod}/navrat` | `{klic}` | `{kod, token, jmeno}`, všem se rozešle stav | 404 „Odkaz neplatí. Požádej zakladatele o nový.“ (neplatný, prošlý, použitý klíč i neznámý kód) [test `test_neplatny_klic_neprojde`, `test_prosly_klic_neprojde`, `test_pouzity_klic_neprojde_podruhe`], 422 klíč delší než 100 znaků |
| `GET /health` | – | `{"ok": true}` (Docker `HEALTHCHECK`) | – |
| `GET /` | – | `web/index.html` | – |
| `GET /static/…` | – | soubory z `web/` | – |
| `GET /obrazky/…` | – | `ilustrace/<soubor>.webp`, `znaky/<soubor>.webp` z `OBRAZKY_DIR` | – |

- Kód místnosti se v cestě porovnává bez ohledu na velikost písmen.
- Jméno se ořízne a vnitřní mezery se sloučí. Pak se z něj smažou řídicí a neviditelné znaky (Unicode kategorie Cc a Cf) a mezery, které po nich zbyly, se znovu oříznou a sloučí [test `test_z_jmena_se_smazou_neviditelne_znaky`]. Tabulátor a konec řádku se berou jako mezera.
- Musí zůstat 1–20 znaků, jinak 400 „Zadej jméno.“ [test `test_jmeno_jen_z_neviditelnych_znaku_se_odmitne`]. Horní mez hlídá už validace těla nad zadaným textem před očištěním: víc než 20 znaků (i neviditelných nebo mezer) nebo prázdný řetězec je 422 [kód `Jmeno`].
- Stejnost jmen v místnosti se porovnává až po očištění [test `test_neviditelny_znak_neobejde_kontrolu_stejneho_jmena`].
- Smazání znaků Cf rozloží složené emoji (spojka U+200D) na jednotlivé obrázky.
- `POST /api/mistnosti` ověří jméno dřív, než místnost vznikne. Po odmítnutém založení nepřibude místnost v paměti ani soubor [test `test_zalozeni_s_neplatnym_jmenem_nevytvori_mistnost`].

### 4.3 WebSocket `/ws/{kod}?token=<token>` [kód `soket`, `proved`]
**Připojení:**
- Neznámá místnost nebo cizí token: server pošle `{"typ": "neplatne", "zprava": …}` a zavře spojení [test `test_cizi_token_neprojde`]. Web hru zapomene a vrátí se na úvod.
- Stejně dopadne akce v místnosti, která se mezitím smazala jako neaktivní (§2, scénář 9). Soubor místnosti se neobnoví [test `test_akce_ve_smazane_mistnosti_ji_neobnovi`].
- Token s jiným než ASCII znakem (`?token=č`) je cizí token jako každý jiný. Porovnává se `secrets.compare_digest` nad bajty v UTF-8 [test `test_token_mimo_ascii_dopadne_jako_cizi`].
- Platný token: spojení se přidá k hráči (víc zařízení najednou jde) a všem se rozešle stav.

**Zprávy serveru:**
| `typ` | Obsah | Kdy |
|---|---|---|
| `stav` | `stav`: pohled 4.4 pro adresáta | po připojení, odpojení a každé úspěšné akci, všem připojeným |
| `chyba` | `zprava`: text pro hráče | jen odesílateli neplatné akce; spojení zůstává [test `test_neplatna_zprava_neshodi_spojeni`] |
| `neplatne` | `zprava` | token neplatí nebo je místnost smazaná; odebranému hráči „Zakladatel tě ze hry odebral.“; všem připojeným po ukončení hry „Zakladatel hru ukončil.“; spojením se starým tokenem po návratu z jiného zařízení „Do hry ses vrátil(a) z jiného zařízení, tady už nehraješ.“. Spojení se pak zavře. |
| `navrat` | `hrac` (index), `odkaz` (cesta `/#KOD/<klic>`, adresu serveru doplní web) | jen spojení zakladatele, které akci poslalo, před novým stavem [test `test_odkaz_dostane_jen_zakladatel`] |

**Zprávy klienta:** JSON objekt s polem `akce`. Jiný tvar, nevalidní JSON nebo zpráva delší než 4096 bajtů (§6 Limity) vrátí `chyba` „Neplatná akce.“.

| `akce` | Pole | Kdo a kdy |
|---|---|---|
| `start` | – | zakladatel, lobby, 2–6 hráčů |
| `opustit` | – | kdokoli, jen lobby; zavře jeho spojení |
| `vyloz` | `karta` (index v ruce), `sloupec` | hráč na tahu, fáze `tah`, sloupec není uzavřený |
| `prevlek` | `karta` (index) nebo `null` | vlastník otočeného Převleku, fáze `volba` |
| `zradce` | `sloupec` (jiný než vlastní) nebo `null` | vlastník otočeného Zrádce, fáze `volba` |
| `pokracovat` | `za_vsechny` (bool) | kdokoli za sebe ve fázi `vyhodnoceni`; `za_vsechny` jen zakladatel |
| `odebrat` | `hrac` (index), nepovinně `jmeno` (text) | zakladatel, jen lobby, ne sám sebe; zavře všechna spojení odebraného, ostatním nový stav. Když `jmeno` nesedí na hráče s indexem `hrac` (seznam se mezitím posunul), akce se odmítne a nikdo se neodebere; web jméno posílá vždy |
| `ukoncit` | – | zakladatel, v jakékoli fázi; místnost i její soubor se smažou, do Sálu slávy se nic nezapíše |
| `predat` | `hrac` (index) | zakladatel, jiný hráč místnosti, v lobby i ve hře |
| `prevzit` | – | kdokoli, když zakladatel nemá spojení déle než 10 minut (`ODPOJENI_ZAKLADATELE`) |
| `vydat_navrat` | `hrac` (index) | zakladatel, pro jiného hráče, který právě není připojený, jen rozehraná hra; nové vydání zruší předchozí odkaz [test `test_nove_vydani_zrusi_predchozi_odkaz`] |

### 4.4 Pohled hráče (`stav`) [kód `Mistnost.pohled`, `Hra.pohled`]
- Místnost: `{kod, ja, zakladatel (bool: jsem zakladatel), zakladatel_index, lze_prevzit (bool: smím převzít roli), hraci: [{jmeno, pripojen}], min_hracu, max_hracu, hra}`.
- `hra` je `null` (lobby), nebo pohled hry. Ten obsahuje:
  - `faze`, `kolo`, `pocet_kol`, `na_tahu`, `ja`,
  - `hraci` `[{jmeno, cilove_karty, skore}]`,
  - `hlavicka`, `sloupce`, `uzavrene`, `ruka`, `volba` `{typ, hrac, sloupec}`,
  - `vysledky_kola` (jen ve fázi `vyhodnoceni` a `konec`), `potvrdili`, `poradi`, `zaznamy` (posledních 50).
- **Co hráč nevidí:** zakrytou cizí kartu (`karta: null`), cizí kartu pod Převlekem do konce kola, cizí ruku a balíčky, tokeny.

### 4.5 Návratový odkaz [kód `Mistnost.vydat_navrat`, `Mistnost.uplatnit_navrat`, `navrat`]
- Tvar `http://<adresa>/#KOD/<klic>`. Klíč je ve fragmentu, takže se neposílá na server ani do logů. Server posílá jen cestu `/#KOD/<klic>`, web před ni dá adresu, na které ho zakladatel má otevřený.
- Klíč: `secrets.token_urlsafe(16)`. Na serveru se ukládá jen jeho SHA-256 [test `test_klic_neni_v_logu_ani_v_souboru`]. Platí 24 hodin (`PLATNOST_NAVRATU` v `rosady/mistnosti.py`) a jen jednou (rozhodnutí 2026-11-29), i po restartu serveru [test `test_odkaz_plati_i_po_restartu`]. Nové vydání pro stejného hráče zruší předchozí.
- Uplatnění dá hráči nový token, starý přestane platit a jeho spojení dostanou `neplatne`. Ruka, pořadí ani body se nemění.
- Web po otevření zavolá `POST /api/mistnosti/{kod}/navrat`, klíč hned smaže z adresy (`/#KOD`), uloží nový token a připojí se. Když už je na zařízení tahle hra uložená (třeba zakladatel otevře odkaz u sebe), web se před použitím klíče zeptá, jestli ji smí přepsat. Neplatný odkaz ukáže hlášku na úvodu.
- Ztracený zakladatel: roli převezme jiný hráč (scénář 13) a vydá původnímu odkaz [test `test_po_predani_vyda_odkaz_novy_zakladatel`].

## 5. Pravidla a výpočty
- **Pravidla hry** jsou kompletní a otestovaná. Zdroj pravdy jsou [README.md, oddíl Pravidla](../README.md#pravidla), `rosady/engine.py` a testy `tests/test_engine.py` a `tests/test_nejednoznacna_pravidla.py`. Tady se nepřepisují. Mapa pravidel na kód a testy je v [archiv/STAV-2026-11-26.md](archiv/STAV-2026-11-26.md) §3.
- Doplnění, která README neuvádí [kód]:
  - mají-li Prince i Panoše dva hráči, vyhrává karta z dvojice nejblíž cílové kartě,
  - při shodě bodů na konci hry vítězí všichni se shodou,
  - Poustevník nemá spodní hranici,
  - hráč bez karet v ruce se přeskakuje, a když nemá karty nikdo, kolo končí.
- **Konstanty** (`rosady/karty.py`, `rosady/engine.py`, `rosady/mistnosti.py`, `rosady/uloziste.py`, `rosady/server.py`):
  - 2–6 hráčů, 6 kol, 3 karty v ruce, bonus specialisty 12,
  - kód místnosti má 4 znaky, místnost se smaže po 14 dnech nečinnosti,
  - roli zakladatele jde převzít po 10 minutách bez jeho spojení (`ODPOJENI_ZAKLADATELE = 600` s),
  - návratový odkaz platí 24 hodin (`PLATNOST_NAVRATU`),
  - nejvýš 50 místností najednou, zpráva WebSocketu nejvýš 4096 bajtů,
  - jméno má 1–20 znaků.
- **Autorizace** (BEZPECNOST §5): server pro každou zprávu znovu najde hráče podle tokenu. Oprávnění kontroluje server, ne skrytím tlačítka. Kdo smí kterou akci, říká tabulka 4.3. Odmítnutí tahu mimo pořadí, cizí volby, `start`, `za_vsechny`, `predat`, `odebrat`, `ukoncit` a `vydat_navrat` od nezakladatele a `prevzit` před limitem hlídá `tests/test_server.py` [test].
- **Escapování** (BEZPECNOST §1): jména hráčů a záznamy se ve webu vkládají jen jako text (`h()`, `textContent`). `innerHTML` se smí použít jen pro konstanty z kódu (dnes `KORUNA`) [test `tests/test_web.py`]. Seznam povolených použití v testu smí jen klesat. Server jména neescapuje a posílá je jako text [test `test_jmeno_s_html_projde_do_stavu_jako_text`]. Odchylka od zadání KR-017 (rozhodl vedoucí 2026-11-29): ukázková jména `<script>alert(1)</script>` (25 znaků) a `"><img src=x onerror=1>` (23 znaků) do stavu projít nemůžou, protože jméno má nejvýš 20 znaků (§4.2). Průchod beze změny se proto testuje na zkrácených variantách `<script>a()</script>` a `"><img onerror=1>` (lobby, hra, záznamy, soubor místnosti) a u obou původních jmen se testuje odmítnutí s 422 [test `test_prilis_dlouhe_jmeno_s_html_se_odmitne`].

## 6. Nefunkční požadavky
- **Kde běží:**
  - trvalá instance z `main` v Dockeru na domácím serveru, port `127.0.0.1:8000`, ven `http://server:8000` přes `tailscale serve` jako ostatní služby, HTTPS certifikáty se nezapínají,
  - náhled ze `staging` v rozcestníku na portu 8204.

  Postup je ve [wiki/nasazeni.md](wiki/nasazeni.md).
- **Kontejner:**
  - server běží pod neprivilegovaným uživatelem s UID a GID 1000 (vlastník `data/` na serveru) a zapisuje jen do `/data` [test `test_kontejner_bezi_pod_neprivilegovanym_uzivatelem`, `test_data_patri_uzivateli_driv_nez_vznikne_volume`],
  - časová zóna je `Europe/Prague` [test `test_dockerfile_nastavuje_casovou_zonu`],
  - font Canterbury, návrhy grafiky, starý generátor a pozadí `pozadi_*` se do obrazu nekopírují (`.dockerignore`) [test `test_podklad_nepatri_do_obrazu`].
- **Přístup:** jen tailnet. Žádné veřejné adresy ani Funnel.
- **Objem:** jednotky současně rozehraných her. Stav je v paměti procesu, proto běží jeden proces uvicornu (žádné workery navíc).
- **Limity** (BEZPECNOST §15, návrh hodnot, konstanty `MAX_BAJTU_ZPRAVY` v `rosady/server.py` a `MAX_MISTNOSTI` v `rosady/uloziste.py`):
  - zpráva WebSocketu nejvýš 4096 bajtů (v UTF-8), delší dostane `chyba` „Neplatná akce.“, nic se neprovede a spojení zůstane [test `test_dlouha_zprava_se_odmitne_a_dalsi_tah_projde`, `test_zprava_dlouha_presne_jako_limit_projde`],
  - zprávu nad 16 MiB odmítne už uvicorn (výchozí `--ws-max-size`) a spojení zavře s kódem 1009 [spuštěno 2026-11-29: uvicorn 0.55.0]; web se pak sám připojí znovu,
  - nejvýš 50 místností najednou (počítají se i lobby a dohrané hry), další založení vrátí 503 „Na serveru je moc rozehraných her, zkus to později.“ [test `test_mistnost_nad_limit_se_nezalozi`]. Připojení do existující místnosti limit neomezuje,
  - před kontrolou limitu se smažou místnosti, které se 14 dní nezměnily (stejné pravidlo jako při startu, scénář 9). Jinak by dohrané hry, které se samy nemažou, limit po čase zaplnily [test `test_stara_mistnost_uvolni_misto`],
  - limit podle IP adresy není.
- **Logy** (BEZPECNOST §10, NALEZY N-012):
  - log neobsahuje tokeny, návratové klíče, IP adresy ani jména hráčů [test `test_vystup_serveru_neobsahuje_token_ip_ani_jmeno`, `test_log_pri_hre_neobsahuje_token_ani_jmeno`, `test_klic_neni_v_logu_ani_v_souboru`],
  - aplikace (logger `rosady`) píše s časem a úrovní jen události místnosti (založení, start, konec hry, smazání, chybu načtení, vydání a uplatnění návratového odkazu, vždy s kódem místnosti) a chyby Sálu slávy (§3.3). U chyby načtení je navíc jen druh výjimky, ne její text [test `tests/test_logy.py`],
  - přístupový log uvicornu je vypnutý (`--no-access-log` v `Dockerfile`) [test `test_dockerfile_vypina_pristupovy_log`],
  - řádky `IP - "WebSocket /ws/KOD?token=…"` píše uvicorn do logu `uvicorn.error`, takže je `--no-access-log` nevypne [spuštěno 2026-11-29: uvicorn 0.55.0]. Zahazuje je filtr v `rosady/logy.py`,
  - provozní hlášky uvicornu (start, `connection open`, chyby) zůstávají,
  - úrovně `debug` a `trace` uvicornu tokeny a IP vypisují [spuštěno 2026-11-29], instance se s nimi nespouští.
- **Zálohy:** nedělají se (rozhodnutí 2026-11-28). Ztráta `data/` znamená ztrátu rozehraných her a Sálu slávy.
- **Osobní údaje:** jen jména, která hráči sami zadají. Žádné účty, e-maily, analytika ani cookies.
- **Prohlížeče:** současné prohlížeče na PC a tabletu. CSS používá `container-type`, `color-mix` a `<dialog>`, takže prohlížeč musí být zhruba z roku 2023 nebo novější (odhad). Mobil se zatím neladí.
- **Spolehlivost:** restart serveru hru nepřeruší. Poškozený soubor místnosti nesmí zabránit startu (§3.1). Poškozený Sál slávy nesmí shodit jeho čtení ani dohrání hry (§3.3).

## 7. Mimo rozsah
- Mobilní úpravy plochy (KR-009) a instalace na plochu (KR-010).
- AI protihráč a náhrada hráče botem, další sady karet, diváci.
- Veřejný přístup, účty, hesla, e-maily, HTTPS certifikáty tailnetu.
- Zálohy `data/`, mazání a úpravy Sálu slávy v aplikaci (dělá správce ručně, wiki).
- „Hrát znovu se stejnými lidmi“ (kandidát pro M3).
- Změny pravidel hry.

## 8. Akceptace
**Každý úkol:** `run-tests` projde a má testy podle sloupce „Kdo a kdy“ v tabulce 4.3. U nové akce to je povolený případ a každé odmítnutí.

**Verze k vyzkoušení** (stav „čeká na test“): D1–D6 prošly jako E2E a náhled běží (§2a, KR-030). Demo se zkouší na PC a tabletu, mobil je odložený (rozhodnutí 2026-11-29).

**M1 je hotový** (až po stavu „doladěno“, rozhodnutí 2026-11-29), **když:**
1. úkoly M1 jsou v `main`: KR-011, KR-024, KR-013, KR-014 až KR-022, KR-025, KR-008, KR-002, KR-005,
2. trvalá instance běží podle wiki a `GET /health` vrací `{"ok": true}`,
3. Matouš odehrál 2–3 partie na aspoň dvou zařízeních a prošel ruční checklist ([wiki/testovani.md](wiki/testovani.md)),
4. v logu kontejneru není token ani IP (`docker logs kralovske-rosady 2>&1 | grep -c token=` vrací 0, další kontrola je ve [wiki/nasazeni.md](wiki/nasazeni.md), oddíl Logy).

## 9. Otevřené otázky
Žádná neblokuje. Neblokující otázky jsou v briefu (jména v Sálu slávy, platnost odkazu).
