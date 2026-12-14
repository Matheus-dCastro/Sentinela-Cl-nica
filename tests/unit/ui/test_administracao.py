"""Testes da aba de administração, com a API real em memória."""

from __future__ import annotations

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from .apoio import botao, prescrever


def _reservar(api: TestClient, token: str, medicamento: str, quantidade: int = 2) -> int:
    prescricao = prescrever(api, token, medicamento)
    estoque = api.get("/estoque").json()
    item = next(i for i in estoque if i["principio_ativo"] == medicamento)
    resposta = api.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={
            "medicamento_id": item["medicamento_id"],
            "quantidade": quantidade,
            "aprovado_por": "farm. Carla",
        },
    )
    return int(resposta.json()["reserva_id"])


def _quantidade(api: TestClient, nome: str) -> int:
    return next(
        i["quantidade_estoque"] for i in api.get("/estoque").json() if i["principio_ativo"] == nome
    )


def test_sem_reservas_avisa(tela: AppTest) -> None:
    assert any("Nenhuma reserva aguardando administração" in i.value for i in tela.info)
    assert not tela.exception


def test_lista_a_reserva_com_nome_e_quantidade(api: TestClient, tela: AppTest) -> None:
    _reservar(api, "PAC-0002", "paracetamol", 2)
    tela.run()
    opcoes = [str(o) for o in tela.selectbox(key="reserva_escolhida").options]
    assert len(opcoes) == 1
    assert "Bruno Teste" in opcoes[0]
    assert "2 × paracetamol" in opcoes[0]


def test_tomou_baixa_o_estoque_e_encerra_a_reserva(api: TestClient, tela: AppTest) -> None:
    _reservar(api, "PAC-0002", "paracetamol", 2)
    inicial = _quantidade(api, "paracetamol")
    tela.run()
    tela.text_input(key="enfermeiro_administracao").input("enf. Ana")
    botao(tela, "Tomou").click().run()
    assert not tela.exception
    assert any("Administração confirmada para Bruno Teste" in s.value for s in tela.success)
    assert _quantidade(api, "paracetamol") == inicial - 2
    assert api.get("/reservas").json() == []
    assert any("Nenhuma reserva aguardando administração" in i.value for i in tela.info)


def test_nao_tomou_cancela_sem_mexer_no_estoque(api: TestClient, tela: AppTest) -> None:
    _reservar(api, "PAC-0002", "paracetamol", 2)
    inicial = _quantidade(api, "paracetamol")
    tela.run()
    tela.text_input(key="enfermeiro_administracao").input("enf. Ana")
    botao(tela, "Não tomou").click().run()
    assert any("Reserva cancelada para Bruno Teste" in s.value for s in tela.success)
    assert _quantidade(api, "paracetamol") == inicial
    assert api.get("/reservas").json() == []
    assert len(api.get("/reservas", params={"status": "cancelada"}).json()) == 1


def test_sem_nome_do_enfermeiro_nao_confirma(api: TestClient, tela: AppTest) -> None:
    _reservar(api, "PAC-0002", "paracetamol")
    tela.run()
    botao(tela, "Tomou").click().run()
    assert any("enfermeiro responsável" in e.value for e in tela.error)
    assert len(api.get("/reservas").json()) == 1


def test_substituicao_aparece_para_o_enfermeiro(api: TestClient, tela: AppTest) -> None:
    prescricao = prescrever(api, "PAC-0001", "amoxicilina")
    azitro = next(i for i in api.get("/estoque").json() if i["principio_ativo"] == "azitromicina")
    api.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": azitro["medicamento_id"], "aprovado_por": "farm. Carla"},
    )
    tela.run()
    assert any(
        "Substituição aprovada" in w.value and "amoxicilina" in w.value for w in tela.warning
    )


def test_barra_lateral_mostra_quem_aguarda_farmacia_e_administracao(
    api: TestClient, tela: AppTest
) -> None:
    prescrever(api, "PAC-0002", "paracetamol")  # aguardando farmácia
    _reservar(api, "PAC-0001", "dipirona")  # aguardando administração
    tela.run()
    lateral = " ".join(m.value for m in tela.sidebar.markdown)
    assert "Aguardando farmácia" in lateral
    assert "Bruno Teste" in lateral and "paracetamol" in lateral
    assert "Aguardando administração" in lateral
    assert "1 × dipirona" in lateral or "2 × dipirona" in lateral
