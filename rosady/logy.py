"""
Nastavení logů: aplikace píše události místností a z logu serveru se vyřadí
řádky s IP adresou a tokenem (SPECIFIKACE §6).

Do loggeru "rosady" patří jen kód místnosti a co se s ní stalo a chyby Sálu
slávy, nikdy jméno, token, klíč, IP adresa ani obsah souboru.
"""

import logging

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# uvicorn takto začíná cestu ve všech svých hláškách o navázání WebSocketu
HLASKA_O_WEBSOCKETU = '"WebSocket %s"'

# jedna instance, aby opakované nastavení výstup nezdvojilo
_vystup = logging.StreamHandler()
_vystup.setFormatter(logging.Formatter(FORMAT))


def _bez_hlasek_o_websocketu(zaznam):
    """Zahodí hlášky s adresou klienta a cestou včetně `?token=…`.

    Uvicorn je píše do logu "uvicorn.error", takže je přepínač
    --no-access-log nevypne.
    """
    return HLASKA_O_WEBSOCKETU not in str(zaznam.msg)


def nastav_logy():
    """Zapne výstup událostí aplikace a filtr logu serveru; jde volat opakovaně."""
    log_aplikace = logging.getLogger("rosady")
    log_aplikace.setLevel(logging.INFO)
    log_aplikace.addHandler(_vystup)
    logging.getLogger("uvicorn.error").addFilter(_bez_hlasek_o_websocketu)
