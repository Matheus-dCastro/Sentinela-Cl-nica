"""Testes da aba de prescrição, com a API real em memória."""

from __future__ import annotations

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from .apoio import botao, entrar_na_fila


def _selecionar_medicamento(at: AppTest, nome: str) -> AppTest:
    at.selectbox(key="med_escolhido").set_value(nome)
    return at.run()


def _analisar(at: AppTest, nome: str) -> AppTest:
    _selecionar_medicamento(at, nome)
    at.text_input(key="posologia").input("1 comprimido de 8/8h")
    return botao(at, "Analisar prescrição").click().run()


def test_fila_vazia_avisa(tela: AppTest) -> None:
    assert any("Nenhum paciente na fila" in i.value for i in tela.info)
    assert not tela.exception


def test_lista_o_paciente_da_fila_com_nome_e_cor(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    opcoes = [str(o) for o in tela.selectbox(key="atendimento_escolhido").options]
    assert len(opcoes) == 1
    assert "Bruno Teste" in opcoes[0]
    assert "Verde" in opcoes[0]


def test_analise_mostra_estoque_e_reserva_proposta(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    _analisar(tela, "paracetamol")
    assert not tela.exception
    valores = {m.label: m.value for m in tela.metric if m.label in ("Disponível", "Reservado")}
    assert valores == {"Disponível": "300", "Reservado": "0"}
    assert any("Reserva proposta: 1 × paracetamol" in i.value for i in tela.info)


def test_confirmar_registra_a_prescricao_e_tira_da_fila(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    _analisar(tela, "paracetamol")
    tela.text_input(key="medico").input("dr. Bruno")
    botao(tela, "Confirmar prescrição").click().run()
    assert not tela.exception
    assert any("Prescrição 1 registrada para Bruno Teste" in s.value for s in tela.success)
    assert api.get("/fila").json() == []
    pendentes = api.get("/prescricoes/sem-reserva").json()
    assert [(p["medicamento"], p["posologia"], p["prescrito_por"]) for p in pendentes] == [
        ("paracetamol", "1 comprimido de 8/8h", "dr. Bruno")
    ]


def test_confirmar_sem_medico_nao_grava(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    _analisar(tela, "paracetamol")
    botao(tela, "Confirmar prescrição").click().run()
    assert any("médico responsável" in e.value for e in tela.error)
    assert len(api.get("/fila").json()) == 1
    assert api.get("/prescricoes/sem-reserva").json() == []


def test_confirmar_exige_analise_antes(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    assert not any(b.label == "Confirmar prescrição" for b in tela.button)


def test_trocar_o_medicamento_invalida_a_analise(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    _analisar(tela, "paracetamol")
    _selecionar_medicamento(tela, "dipirona")
    assert not any(b.label == "Confirmar prescrição" for b in tela.button)


def test_alerta_grave_exige_ciencia_para_confirmar(api: TestClient, tela: AppTest) -> None:
    # PAC-0007 tem alergia a penicilina: amoxicilina gera alerta ALTA.
    entrar_na_fila(api, "PAC-0007", idade=34)
    tela.run()
    _analisar(tela, "amoxicilina")
    assert any("Alergia" in w.value for w in tela.warning)
    tela.text_input(key="medico").input("dr. Bruno")
    botao(tela, "Confirmar prescrição").click().run()
    assert any("ciência dos alertas" in e.value for e in tela.error)
    assert len(api.get("/fila").json()) == 1

    tela.checkbox(key="ciente_alertas").check()
    botao(tela, "Confirmar prescrição").click().run()
    assert api.get("/fila").json() == []
    assert api.get("/prescricoes/sem-reserva").json()[0]["medicamento"] == "amoxicilina"


def test_medicamento_fora_da_farmacia_avisa_que_nao_ha_estoque(
    api: TestClient, tela: AppTest
) -> None:
    entrar_na_fila(api)
    tela.run()
    _selecionar_medicamento(tela, "Outro (fora da farmácia)")
    tela.text_input(key="med_outro").input("xaropeinexistente")
    botao(tela, "Analisar prescrição").click().run()
    assert any("não está cadastrado na farmácia" in w.value for w in tela.warning)
    assert not tela.exception


def test_analise_sem_medicamento_pede_o_nome(api: TestClient, tela: AppTest) -> None:
    entrar_na_fila(api)
    tela.run()
    _selecionar_medicamento(tela, "Outro (fora da farmácia)")
    botao(tela, "Analisar prescrição").click().run()
    assert any("Informe o medicamento" in e.value for e in tela.error)
