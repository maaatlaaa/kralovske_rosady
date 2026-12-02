# Správa her

Co dělat, když se hra zasekne nebo se někdo nemůže vrátit. Po dokončení úkolů M1 se většina řeší v aplikaci. Do té doby pomůže jen zásah na serveru.

## Zaseknutá hra (hráč chybí a nevrátí se)
Zakladatel klikne *Ukončit hru* (v lobby i ve hře) a potvrdí. Hra se smaže a do Sálu slávy se nezapíše. Hráče, který se do lobby připojil, ale hrát nebude, zakladatel odebere křížkem ✕ u jeho jména. Když zakladatel chybí, roli nejdřív převezme jiný hráč (po 10 minutách bez spojení zakladatele).

**Bez zakladatele v aplikaci (na serveru):** příkazy spouštěj jako `matous`, jemu soubory v `data/` patří (kontejner běží pod UID 1000). Když patří rootovi, založil je starší kontejner, viz [Data po starším kontejneru](nasazeni.md#data-po-starším-kontejneru).
```bash
cd /srv/projects/kralovske_rosady
docker compose stop                         # server drží stav v paměti, soubor smaž jen při zastaveném
rm data/mistnosti/<KOD>.json                     # KOD = kód hry z lobby, velkými písmeny
docker compose start
```
Smazání je nevratné. Hráčům zůstane hra v *Moje hry*, po kliknutí dostanou „Do této hry nepatříš nebo už neexistuje.“ a hra ze seznamu zmizí.

## Hráč se nemůže vrátit
- **Stejné zařízení a prohlížeč:** stačí otevřít stránku a v *Moje hry* kliknout *Pokračovat*. Web se po výpadku Wi-Fi připojuje sám.
- **Jiné zařízení nebo smazaná data prohlížeče:**
  - Zakladatel ve hře u odpojeného hráče klikne *Vydat návratový odkaz* a pošle ho (odkaz je v dialogu v poli ke zkopírování). Odkaz platí 24 hodin a jen jednou, nové vydání zruší předchozí. Starý klíč hráče přestane platit.
  - Připojenému hráči ani v lobby se odkaz nevydá. V lobby zakladatel hráče odebere (✕) a hráč se připojí znovu kódem hry.
- Tlačítko ✕ v *Moje hry* smaže klíč bez potvrzení. Vrátí ho návratový odkaz.

## Zakladatel chybí nebo ztratil zařízení
- Když zakladatel nemá spojení déle než 10 minut, kterýkoli připojený hráč klikne *Převzít roli zakladatele*. Po restartu serveru se 10 minut počítá od startu.
- Nový zakladatel pak může původnímu vydat návratový odkaz.
- Zakladatel, který odchází, může roli předat sám (*Předat roli* u hráče).

## „Na serveru je moc rozehraných her, zkus to později.“
Na serveru je nejvýš 50 místností, počítají se i opuštěná lobby a dohrané hry. Místo se uvolní samo: místnost, která se 14 dní nezměnila, se smaže, jakmile někdo zakládá novou hru. Když je potřeba místo hned, smaž nepotřebné místnosti stejným postupem jako u zaseknuté hry (zastavit, smazat soubory, spustit). Smazání dohrané hry Sál slávy nemění.

## Sál slávy
- Soubor `data/sal_slavy.json` je pole záznamů `{datum, poradi: [{jmeno, body}]}`. Datum je místní čas (`Europe/Prague`). Záznamy zapsané starším obrazem bez KR-025 jsou v UTC (o hodinu nebo dvě méně než v Česku) a samy se nepřepočítají.
- **Sloučení jmen** („Matouš“ a „Matous“ jsou pro hru dva hráči) nebo smazání záznamu: zastavit kontejner, opravit JSON v editoru a ověřit, že je platný. Pak kontejner spustit.
  ```bash
  docker compose stop
  cp data/sal_slavy.json data/sal_slavy.json.puvodni      # pro jistotu
  nano data/sal_slavy.json
  python3 -m json.tool data/sal_slavy.json > /dev/null && echo OK
  docker compose start
  ```
  Kopii `.puvodni` po kontrole na webu smaž (`rm`). Data se nezálohují, takže je to jediná pojistka.
- Nedohrané a ukončené hry se do Sálu slávy nezapisují.

### Poškozený Sál slávy
Když soubor nejde přečíst nebo to není pole, web ukazuje „Zatím se nedohrála žádná hra.“ a v logu je `Sál slávy: soubor nelze načíst (druh chyby)`. Server soubor nepřepisuje a hry dál dobíhají, jen se nezapisují. Jeden vadný záznam v jinak platném poli se na webu vynechá (`Sál slávy: vynechané záznamy nečekaného tvaru`), ostatní fungují.

Oprava: stejný postup jako u sloučení jmen. Hry, které mezitím skončily, server sám nedoplní. Poznáš je v logu podle `místnost KOD: hra skončila, ale do Sálu slávy se nezapsala`. Výsledek je v `data/mistnosti/KOD.json`: `hra.poradi` je pořadí (`hrac` = index, `body`), jméno je v `hra.hraci[index].jmeno`. Přidej ho na konec pole ve tvaru záznamu. Udělej to do 14 dní od konce hry, potom server místnost smaže. Soubor místnosti obsahuje i tokeny hráčů, nikam ho nekopíruj.

## Server přeskočil soubor místnosti
V logu je `místnost KOD: soubor nelze načíst (druh chyby)`. Hra v aplikaci není, ostatní běží dál. Soubor `data/mistnosti/KOD.json` zůstává beze změny: buď ho při zastaveném serveru oprav (formát: [SPECIFIKACE](../SPECIFIKACE.md) §3.1), nebo smaž.
