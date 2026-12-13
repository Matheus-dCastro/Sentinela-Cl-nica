"""Fixtures compartilhadas das telas: a API real em memória e o AppTest já ligado a ela."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from sentinela.controllers.http.app import criar_app
from sentinela.controllers.ui.cliente_api import ClienteApi
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.api_factory import criar_servico

from .apoio import APP


@pytest.fixture
def api() -> TestClient:
    return TestClient(criar_app(criar_servico(RepositorioEmMemoria()), modo="teste"))


@pytest.fixture
def tela(api: TestClient) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["cliente_api"] = ClienteApi(api)
    return at.run()
