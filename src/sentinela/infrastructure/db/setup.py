"""Cria as tabelas relacionais e insere os dados fictícios.

Uso: `uv run python -m sentinela.infrastructure.db.setup`
Para bancos online ou já criados; em um Docker Compose novo os SQL rodam sozinhos.
"""

from __future__ import annotations

from pathlib import Path

import psycopg

from sentinela.main.config import load_settings

_DIRETORIO = Path(__file__).parent


def preparar_banco(dsn: str) -> bool:
    """Aplica o schema e, se não houver pacientes, o seed. Retorna True se inseriu dados."""
    schema = (_DIRETORIO / "schema.sql").read_text(encoding="utf-8")
    seed = (_DIRETORIO / "seed.sql").read_text(encoding="utf-8")

    # O bloco `with` é uma única transação: ou grava tudo, ou nada.
    with psycopg.connect(dsn) as conn:
        conn.execute(schema)
        total = conn.execute("SELECT COUNT(*) FROM pacientes").fetchone()[0]
        if total:
            return False
        conn.execute(seed)
    return True


def main() -> int:
    if preparar_banco(load_settings().psycopg_dsn):
        print("Tabelas prontas; dados fictícios inseridos.")
    else:
        print("Tabelas prontas; o banco já tinha pacientes, nada foi inserido.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
