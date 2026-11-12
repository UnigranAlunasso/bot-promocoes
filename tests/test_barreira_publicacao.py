"""Prova a barreira antes de autorizar as suítes operacionais sintéticas."""
import contextlib
import _sqlite3
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from suporte_publicacao_isolada import instalar_barreira


class BarreiraPublicacaoTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory(prefix="bot-prova-barreira-")
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.banco = self.raiz / "sintetico.db"
        self.enterContext(patch.dict(os.environ, {"BOT_PROMOCOES_CAMINHO_BANCO": str(self.banco)}, clear=True))
        self.addCleanup(instalar_barreira(self.raiz, permitir_filhos=True).close)

    def test_conexoes_externas_bloqueadas_inclusive_driver_e_attach(self):
        fora = self.raiz.parent / (self.raiz.name + "-proibido.db")
        for conectar in (sqlite3.connect, _sqlite3.connect):
            with self.assertRaisesRegex(AssertionError, "fora do teste temporário"):
                conectar(fora)
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            with self.assertRaises(sqlite3.DatabaseError):
                con.execute("ATTACH DATABASE ? AS externo", (str(fora),))
            self.assertEqual(con.execute("SELECT 1").fetchone(), (1,))
        self.assertFalse(fora.exists())

    def test_rede_navegador_e_arquivos_sensiveis_bloqueados(self):
        import webbrowser
        acoes = (lambda: socket.create_connection(("127.0.0.1", 9)),
                 lambda: webbrowser.open("https://example.invalid"),
                 lambda: subprocess.Popen(["edge.exe"]),
                 lambda: open(self.raiz / ".env"),
                 lambda: open(self.raiz / "data/edge_afiliado/Default/Cookies"),
                 lambda: open(self.raiz / "Google/Chrome/User Data/Default/Cookies"))
        for acao in acoes:
            with self.assertRaises(AssertionError):
                acao()

    def test_filhos_recebem_barreira_antes_de_importar_aplicacao(self):
        codigo = """
import _sqlite3, json, os, pathlib, socket, sqlite3, subprocess, sys, webbrowser
raiz = pathlib.Path(os.environ['BOT_PROMOCOES_CAMINHO_BANCO']).parent
fora = raiz.parent / (raiz.name + '-filho-proibido.db')
acoes = {
    'sqlite': lambda: sqlite3.connect(fora),
    'driver': lambda: _sqlite3.connect(fora),
    'rede': lambda: socket.create_connection(('127.0.0.1', 9)),
    'net_driver': lambda: socket.socket().connect(('127.0.0.1', 9)),
    'browser': lambda: webbrowser.open('https://example.invalid'),
    'processo': lambda: subprocess.Popen([sys.executable, '-c', 'pass']),
    'env': lambda: open(raiz / '.env'),
}
bloqueadas = []
for nome, acao in acoes.items():
    try: acao()
    except AssertionError: bloqueadas.append(nome)
assert not fora.exists()
print(json.dumps(sorted(bloqueadas)))
"""
        filho = subprocess.run([sys.executable, "-B", "-c", codigo], env=dict(os.environ),
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(filho.returncode, 0, filho.stderr)
        self.assertEqual(json.loads(filho.stdout), ["browser", "driver", "env", "net_driver", "processo", "rede", "sqlite"])


if __name__ == "__main__":
    unittest.main()
