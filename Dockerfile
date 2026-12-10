FROM python:3.12-slim

WORKDIR /app
# TZ: datum v Sálu slávy a čas v logu jsou místní
ENV PYTHONUNBUFFERED=1 \
    TZ=Europe/Prague \
    DATA_DIR=/data \
    OBRAZKY_DIR=/app/obrazky

# bez souboru zóny by čas potichu zůstal v UTC, radši ať spadne sestavení
RUN test -f "/usr/share/zoneinfo/$TZ"

# server neběží jako root; UID a GID 1000 má na serveru vlastník složky data/
RUN groupadd --gid 1000 rosady \
    && useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin rosady

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY rosady rosady
COPY web web
# smoke test proti běžícímu kontejneru (docs/wiki/testovani.md)
COPY scripts scripts
COPY zdroje zdroje
# zmensene obrazky karet pro web se pripravi uz pri sestaveni
RUN python -m rosady.obrazky /app/obrazky

# prázdný volume převezme vlastníka z obrazu; po VOLUME by se změna zahodila
RUN mkdir /data && chown 1000:1000 /data
VOLUME /data
# až za kroky, které potřebují roota; kód a obrázky tak server nemůže přepsat
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
# --no-access-log: přístupový log obsahuje IP hráčů (docs/SPECIFIKACE.md §6)
CMD ["uvicorn", "rosady.server:vytvor_aplikaci", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
