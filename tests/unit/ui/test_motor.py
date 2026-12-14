"""Caixa de troca da arquitetura da IA, na barra lateral."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from sentinela.controllers.http.app import criar_app
from sentinela.controllers.ui.cliente_api import ClienteApi
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.api_factory import criar_servico
from sentinela.main.motor_selecionavel import MotorSelecionavel
from sentinela.main.motor_simulado import MotorSimulado

from .apoio import APP


@pytest.fixture
def api_com_tres_motores() -> TestClient:
    motores = {n: MotorSimulado() for n in ("workflow_fixo", "agente_unico", "multiagente")}
    servico = criar_servico(RepositorioEmMemoria(), MotorSelecionavel(motores, "multiagente"))
    return TestClient(criar_app(servico, modo="teste"))


def _tela(api: TestClient) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state["cliente_api"] = ClienteApi(api)
    return at.run()


def _caixa(at: AppTest):  # type: ignore[no-untyped-def]
    return next(s for s in at.sidebar.selectbox if s.label == "Arquitetura")


def test_com_um_motor_so_mostra_qual_esta_em_uso(api: TestClient, tela: AppTest) -> None:
    assert not any(s.label == "Arquitetura" for s in tela.sidebar.selectbox)
    assert any("Em uso: **Simulado (regras simples)**" in c.value for c in tela.sidebar.caption)


def test_caixa_mostra_o_motor_atual_e_as_opcoes(api_com_tres_motores: TestClient) -> None:
    caixa = _caixa(_tela(api_com_tres_motores))
    assert caixa.value == "multiagente"
    assert list(caixa.options) == ["Workflow fixo", "Agente único", "Multiagente"]


def test_escolher_outra_arquitetura_troca_na_api(api_com_tres_motores: TestClient) -> None:
    at = _tela(api_com_tres_motores)
    _caixa(at).select("agente_unico").run()
    assert not at.exception
    assert api_com_tres_motores.get("/motor").json()["atual"] == "agente_unico"
    assert _caixa(at).value == "agente_unico"


def test_troca_feita_por_outra_pessoa_aparece_sem_ser_desfeita(
    api_com_tres_motores: TestClient,
) -> None:
    at = _tela(api_com_tres_motores)
    api_com_tres_motores.put("/motor", json={"motor": "workflow_fixo"})
    at.run()
    assert _caixa(at).value == "workflow_fixo"
    assert api_com_tres_motores.get("/motor").json()["atual"] == "workflow_fixo"
