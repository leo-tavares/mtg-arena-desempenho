"""Instala ou atualiza a cópia local do SQLite oficial do MTGJSON."""

import gzip
import hashlib
import http.client
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import zlib
from contextlib import closing
from urllib.request import Request, urlopen

BASE = "https://mtgjson.com/api/v5/AllPrintings.sqlite"
DESTINO = Path(__file__).resolve().parents[1] / "dados/mtgjson/AllPrintings.sqlite"


def abrir(url):
    return urlopen(Request(url, headers={"User-Agent": "MTGArenaDesempenho/1.0"}), timeout=90)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def atualizar(destino=DESTINO, base=BASE):
    with abrir(base + ".sha256") as resposta:
        checksum = resposta.read(256).decode("ascii").strip().lower()
    if not re.fullmatch("[0-9a-f]{64}", checksum):
        raise ValueError("SHA-256 oficial inválido.")
    if destino.exists() and sha256(destino) == checksum:
        return False

    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destino.parent) as pasta:
        novo = Path(pasta) / "AllPrintings.sqlite"
        with abrir(base + ".gz") as resposta:
            with gzip.GzipFile(fileobj=resposta) as dados, novo.open("wb") as arquivo:
                shutil.copyfileobj(dados, arquivo, length=1024 * 1024)
        if sha256(novo) != checksum:
            raise ValueError("O SHA-256 do download difere do oficial.")
        with closing(sqlite3.connect(novo.as_uri() + "?mode=ro", uri=True)) as banco:
            if banco.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("A verificação de integridade do SQLite falhou.")
        os.replace(novo, destino)
    return True


def main():
    try:
        mudou = atualizar()
    except PermissionError as erro:
        sys.exit(f"Falha de acesso. Confira as permissões e feche o catálogo se estiver em uso. {erro}")
    except (OSError, ValueError, EOFError, zlib.error, sqlite3.Error, http.client.HTTPException) as erro:
        sys.exit(f"Falha ao atualizar o catálogo: {erro}")
    print("Catálogo instalado:" if mudou else "Catálogo já atualizado:", DESTINO)


if __name__ == "__main__":
    main()
