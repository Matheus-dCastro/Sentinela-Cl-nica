"""Testes da tela de triagem, com a API real em memória (sem navegador)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from sentinela.controllers.http.app import criar_app
from sentinela.controllers.ui.cliente_api import ClienteApi
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.api_factory import criar_servico

_APP = str(Path(__file__).resolve().parents[3] / "src/sentinela/controllers/ui/app.py")
PAC = "PAC-0002"  # Bruno Teste, nascido em 1988


@pytest.fixture
def api() -> TestClient:
    return TestClient(criar_app(criar_servico(RepositorioEmMemoria()), modo="teste"))


@pytest.fixture
def tela(api: TestClient) -> AppTest:
    at = AppTest.from_file(_APP, default_timeout=30)
    at.session_state["cliente_api"] = ClienteApi(api)
    return at.run()


def _botao(at: AppTest, rotulo: str):  # type: ignore[no-untyped-def]
    return next(b for b in at.button if b.label == rotulo)


def _classificar(at: AppTest, queixa: str = "dor de garganta", eva: int = 2) -> AppTest:
    at.text_input(key="busca_paciente").input("Bruno").run()
    at.text_area(key=f"queixa_{PAC}").input(queixa)
    at.number_input(key=f"sv_eva_dor_{PAC}").set_value(eva)
    return _botao(at, "Classificar risco").click().run()


def test_abas_mostram_o_cargo_de_cada_uma(tela: AppTest) -> None:
    assert not tela.exception
    assert [t.label for t in tela.tabs] == [
        "1 · Triagem (Enfermagem)",
        "2 · Prescrição (Médico)",
        "3 · Farmácia (Farmacêutico)",
        "4 · Administração (Enfermagem)",
    ]


def test_sem_busca_pede_o_paciente(tela: AppTest) -> None:
    assert any("Busque o paciente" in i.value for i in tela.info)


def test_busca_lista_o_paciente_pelo_nome(tela: AppTest) -> None:
    tela.text_input(key="busca_paciente").input("Bruno").run()
    assert not tela.exception
    assert "Bruno Teste (PAC-0002)" in [
        str(o) for o in tela.selectbox(key="paciente_escolhido").options
    ]


def test_busca_sem_resultado_avisa(tela: AppTest) -> None:
    tela.text_input(key="busca_paciente").input("ninguem").run()
    assert any("Nenhum paciente" in w.value for w in tela.warning)


def test_classificar_mostra_a_proposta(tela: AppTest) -> None:
    _classificar(tela)
    assert not tela.exception
    valores = {m.label: m.value for m in tela.metric}
    assert valores["Classificação"] == "🟢 Verde"
    assert valores["Tempo alvo"] == "120 min"
    assert valores["Posição sugerida"] == "1º"


def test_aprovar_coloca_o_paciente_na_fila_e_mostra_o_nome_na_lateral(
    tela: AppTest, api: TestClient
) -> None:
    _classificar(tela)
    tela.text_input(key="enfermeiro").input("enf. Ana")
    _botao(tela, "Confirmar decisão").click().run()
    assert not tela.exception
    assert any("entrou na fila na posição 1" in s.value for s in tela.success)
    assert [i["paciente_token"] for i in api.get("/fila").json()] == [PAC]
    assert any("Bruno Teste" in m.value for m in tela.sidebar.markdown)


def test_decidir_sem_responsavel_nao_grava(tela: AppTest, api: TestClient) -> None:
    _classificar(tela)
    _botao(tela, "Confirmar decisão").click().run()
    assert any("enfermeiro responsável" in e.value for e in tela.error)
    assert api.get("/fila").json() == []


def test_rejeitar_nao_grava_nada(tela: AppTest, api: TestClient) -> None:
    _classificar(tela)
    tela.text_input(key="enfermeiro").input("enf. Ana")
    tela.radio(key="decisao_acao").set_value("REJEITAR")
    _botao(tela, "Confirmar decisão").click().run()
    assert any("rejeitada" in s.value for s in tela.success)
    assert api.get("/fila").json() == []


def test_reordenar_usa_a_posicao_escolhida(tela: AppTest, api: TestClient) -> None:
    api.post("/pacientes", json={"nome": "Outro Paciente"})
    # coloca outro paciente antes, para a posição manual ter efeito
    triagem = api.post(
        "/triagens",
        json={"paciente_token": "PAC-0003", "queixa_principal": "dor", "idade": 25},
    ).json()
    api.post(
        f"/triagens/{triagem['triagem_id']}/fila", json={"acao": "APROVAR", "responsavel": "x"}
    )
    _classificar(tela)
    tela.text_input(key="enfermeiro").input("enf. Ana")
    tela.radio(key="decisao_acao").set_value("REORDENAR").run()
    tela.number_input(key="decisao_posicao").set_value(1)
    _botao(tela, "Confirmar decisão").click().run()
    fila = api.get("/fila").json()
    assert [i["paciente_token"] for i in fila] == [PAC, "PAC-0003"]


def test_descartar_volta_para_a_ficha(tela: AppTest) -> None:
    _classificar(tela)
    _botao(tela, "Descartar e refazer a ficha").click().run()
    assert not tela.exception
    assert any(b.label == "Classificar risco" for b in tela.button)


def test_erro_da_api_aparece_na_tela(tela: AppTest) -> None:
    tela.text_input(key="busca_paciente").input("Bruno").run()
    tela.number_input(key=f"sv_eva_dor_{PAC}").set_value(2)  # ficha sem queixa
    _botao(tela, "Classificar risco").click().run()
    assert not tela.exception
    assert tela.error
    assert not any(m.label == "Classificação" for m in tela.metric)


def test_api_fora_do_ar_mostra_aviso_e_nao_quebra() -> None:
    def recusar(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem conexão")

    cliente = ClienteApi(httpx.Client(base_url="http://x", transport=httpx.MockTransport(recusar)))
    at = AppTest.from_file(_APP, default_timeout=30)
    at.session_state["cliente_api"] = cliente
    at.run()
    assert not at.exception
    assert any("API" in e.value for e in at.error)
    assert len(at.tabs) == 0
