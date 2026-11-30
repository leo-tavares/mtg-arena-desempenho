import gzip
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mtg_tracker.catalogo import atualizar


class CatalogoTests(unittest.TestCase):
    def test_ciclo_de_atualizacao(self):
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            origem = raiz / "base"
            destino = raiz / "dados" / "AllPrintings.sqlite"
            pacote = raiz / "base.gz"
            checksum = raiz / "base.sha256"
            for nome in ("Colecao A", "Colecao B"):
                with closing(sqlite3.connect(origem)) as banco:
                    banco.execute("CREATE TABLE IF NOT EXISTS sets(name)")
                    banco.execute("INSERT INTO sets VALUES (?)", (nome,))
                    banco.commit()
                dados = origem.read_bytes()
                checksum.write_text(hashlib.sha256(dados).hexdigest())
                pacote.write_bytes(gzip.compress(dados))
                self.assertTrue(atualizar(destino, origem.as_uri()))
                self.assertEqual(destino.read_bytes(), dados)
                pacote.unlink()
                self.assertFalse(atualizar(destino, origem.as_uri()))

            invalido = b"invalid sqlite database"
            pacote.write_bytes(gzip.compress(invalido))
            checksum.write_text("0" * 64)
            with self.assertRaises(ValueError):
                atualizar(destino, origem.as_uri())
            checksum.write_text(hashlib.sha256(invalido).hexdigest())
            with self.assertRaises(sqlite3.DatabaseError):
                atualizar(destino, origem.as_uri())
            self.assertEqual(destino.read_bytes(), dados)
            self.assertEqual(list(destino.parent.iterdir()), [destino])
