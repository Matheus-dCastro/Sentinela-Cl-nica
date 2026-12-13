"""Fixtures da API: o mesmo conjunto de testes roda no repositório em memória e no Postgres.

O Postgres de teste sobe sozinho se o pacote `pgserver` estiver instalado. Para usar um banco
seu, defina `SENTINELA_TEST_DSN`: ATENÇÃO, o schema `public` desse banco é APAGADO e recriado
a cada teste. Sem nenhum dos dois, os testes de Postgres são pulados.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from sentinela.controllers.http.app import criar_app
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.api_factory import criar_servico

_DB = Path(__file__).resolve().parents[3] / "src" / "sentinela" / "infrastructure" / "db"


@pytest.fixture(scope="session")
def dsn_postgres(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    dsn = os.environ.get("SENTINELA_TEST_DSN")
    if dsn:
        yield dsn
        return
    pgserver = pytest.importorskip(
        "pgserver", reason="instale pgserver ou defina SENTINELA_TEST_DSN"
    )
    servidor = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="delete")
    yield servidor.get_uri()
    servidor.cleanup()


@pytest.fixture(params=["memoria", "postgres"])
def client(request: pytest.FixtureRequest) -> TestClient:
    if request.param == "memoria":
        repositorio = RepositorioEmMemoria()
    else:
        from sentinela.infrastructure.db.repository import RepositorioClinico

        dsn = request.getfixturevalue("dsn_postgres")
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            conn.execute((_DB / "schema.sql").read_text(encoding="utf-8"))
            conn.execute((_DB / "seed.sql").read_text(encoding="utf-8"))
        repositorio = RepositorioClinico(dsn)
    return TestClient(criar_app(criar_servico(repositorio), modo="teste"))
