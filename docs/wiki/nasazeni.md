# Nasazení a provoz

Stav 2026-11-28: trvalá instance zatím **neběží** (kontejner `kralovske-rosady` ani `data/` na serveru nejsou). Běží jen náhled ze `staging`. Nasazuje jen Matouš.

## Přehled
| Instance | Větev | Adresa | Data |
|---|---|---|---|
| trvalá | `main` | `http://server:8000` (tailnet) | `/srv/projects/kralovske_rosady/data/` |
| náhled | `staging` | `http://server.tail0a0509.ts.net:8204` (rozcestník) | Docker volume náhledu, oddělené od trvalé |

Kontejner běží pod neprivilegovaným uživatelem s UID a GID 1000 (na serveru vlastník `data/`, `matous`) a v časové zóně `Europe/Prague` (obojí nastavuje `Dockerfile`). Se soubory v `data/` se proto pracuje jako `matous`, bez `sudo`.

Obě běží ze stejného `docker-compose.yml`. Náhled k němu přidává `self_hosting/server/services/preview/projects/kralovske_rosady/override.yml` s jiným jménem kontejneru (`preview-kralovske-rosady`), portem 8204 a vlastním volume.

## První nasazení trvalé instance
Předpoklad: `main` obsahuje `ports: "127.0.0.1:8000:8000"` v `docker-compose.yml`. K 2026-11-28 to je jen ve `staging` (commit `2311b24`). S `8000:8000` by hra byla dostupná z celé domácí sítě (ZASADY §3.4).

```bash
ssh server
cd /srv/projects/kralovske_rosady
sudo -n -u matous -H git pull --ff-only          # main
grep -n 127.0.0.1:8000 docker-compose.yml         # musí najít řádek
mkdir -p data                                     # jako matous; chybějící složku Docker založí jako root a server nenaběhne
stat -c '%u:%g' data                              # musí být 1000:1000
docker compose up -d --build                      # obrázky se připraví při sestavení
curl -s http://127.0.0.1:8000/health              # {"ok":true}
sudo tailscale serve --bg --http=8000 http://127.0.0.1:8000
tailscale serve status | grep -A2 :8000
```

Hráči pak otevřou `http://server:8000` na zařízení v tailnetu. Kdo má vlastní účet Tailscale, tomu se server nasdílí (administrace Tailscale: *Machines → server → Share*). HTTPS certifikáty se nezapínají (rozhodnutí 2026-11-28), proto na `http://` nefunguje zápis odkazu do schránky. Web pak odkaz ukáže v poli, které se klepnutím označí, a hráč ho zkopíruje ručně (KR-020).

Zapsat do `self_hosting/server/CHANGELOG.md`.

## Aktualizace
Až Matouš sloučí `staging` do `main`:
```bash
cd /srv/projects/kralovske_rosady
sudo -n -u matous -H git pull --ff-only
docker compose up -d --build
curl -s http://127.0.0.1:8000/health
```
Rozehrané hry přežijí: stav je v `data/` a po startu se načte. Hráčům se spojení na chvíli přeruší a web se sám připojí znovu.

### Data po starším kontejneru
Obraz bez KR-025 běžel jako root, takže jím založené soubory a složky patří rootovi. Do složek roota nový kontejner nezapíše: hru nejde založit ani uložit, případně server vůbec nenaběhne. `/health` může přitom vracet `ok`, na data se nedívá [kód `zdravi`]. Pomoct má jednorázové předání souborů uživateli 1000 při zastaveném serveru (odhad: postup v Dockeru zatím nikdo nevyzkoušel):
```bash
cd /srv/projects/kralovske_rosady
docker compose stop
docker compose run --rm --no-deps --user 0:0 rosady chown -R 1000:1000 /data
docker compose up -d
```
Trvalá instance to potřebuje jen tehdy, když už dřív běžela ze starého obrazu (k 2026-11-28 neběžela). U náhledu viz [Náhled ze staging](#náhled-ze-staging).

## Vypnutí
```bash
docker compose down                      # data/ zůstane
sudo tailscale serve --http=8000 off
```

## Náhled ze staging
- Spouští a zastavuje se v rozcestníku na přehledu (`http://server:7100`). Popis je v `self_hosting/server/services/preview/README.md`.
- Hry v náhledu jsou jen na zkoušení. Úplný úklid včetně dat: `docker compose -p preview-kralovske_rosady down -v`.
- Volume náhledu založený obrazem bez KR-025 patří rootovi, takže po obnově náhledu na nový obraz do něj server nezapíše. Pomoct má smazání volume příkazem výše a nové spuštění náhledu (odhad: v Dockeru neověřeno). Mazání dat rozhoduje Matouš. Rozhodnutí 2026-11-29 počítá se smazáním volume před testem M1; jestli se smaže hned po sloučení KR-025, zatím rozhodnuté není.

## Logy
- `docker logs kralovske-rosady`.
- Události aplikace mají tvar `2026-11-29 15:28:56,852 INFO rosady: místnost KOD: založena`. Čas je místní (`Europe/Prague`), starší obraz bez KR-025 ho psal v UTC.

| Hláška za `místnost KOD:` | Kdy |
|---|---|
| `založena` | někdo založil novou hru |
| `hra spuštěna` | zakladatel spustil hru |
| `změna zakladatele` | zakladatel předal roli nebo ji po jeho odpojení někdo převzal |
| `hra skončila` | dohrané 6. kolo, zapsáno do Sálu slávy |
| `smazána` | z lobby odešel poslední hráč |
| `smazána po 14 dnech beze změny` | úklid při startu serveru |
| `soubor nelze načíst (druh chyby)` (úroveň `WARNING`) | při startu, soubor `data/mistnosti/KOD.json` server přeskočil a nechal beze změny |
| `hra skončila, ale do Sálu slávy se nezapsala` (úroveň `ERROR`) | dohraná hra při poškozeném `sal_slavy.json`, postup ve [správě her](sprava-her.md#poškozený-sál-slávy) |

- Chyby Sálu slávy (úroveň `ERROR`) kód místnosti nemají: `Sál slávy: soubor nelze načíst (druh chyby)` a `Sál slávy: vynechané záznamy nečekaného tvaru: počet`.

- Vedle nich jsou v logu provozní hlášky uvicornu (start a vypnutí, `connection open`, `connection closed`, chyby s výpisem zásobníku). Jména hráčů, tokeny ani IP adresy log neobsahuje: přístupový log vypíná `--no-access-log` v `Dockerfile` a řádky o WebSocketu zahazuje `rosady/logy.py`.
- Kontrola (obě čísla musí být 0). `2>&1` je nutné, server píše na chybový výstup:
  ```bash
  docker logs kralovske-rosady 2>&1 | grep -c 'token='
  docker logs kralovske-rosady 2>&1 | grep -cE '[0-9]+(\.[0-9]+){3}:[0-9]+ - '
  ```
- **Starší kontejner** (obraz bez KR-015, třeba náhled před aktualizací) má v logu IP i tokeny. Takový log nikam nekopíruj, neposílej a nevkládej do chatu s LLM. Zmizí, až se kontejner vytvoří znovu z nového obrazu.
- Server nespouštěj s `--log-level debug` ani `trace`, tyto úrovně tokeny a IP vypíšou.

## Data a zálohy
- `data/mistnosti/<KOD>.json` je jedna místnost (hráči a tokeny, stav hry), `data/sal_slavy.json` je Sál slávy. Formát popisuje SPECIFIKACE §3.
- Soubory obsahují jména a tokeny, proto se nečtou do výstupu a nepatří do gitu (`data/` je v `.gitignore`).
- **Zálohy se nedělají** (rozhodnutí 2026-11-28). Ztráta disku nebo smazání `data/` znamená ztrátu rozehraných her a Sálu slávy.
- Místnost, která se 14 dní nezměnila, server smaže při startu.
