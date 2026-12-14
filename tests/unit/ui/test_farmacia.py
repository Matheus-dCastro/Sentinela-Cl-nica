"""Testes da aba de farmácia, com a API real em memória."""

from __future__ import annotations

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from .apoio import botao, prescrever


def _estoque(api: TestClient, nome: str) -> dict:  # type: ignore[type-arg]
    return next(i for i in api.get("/estoque").json() if i["principio_ativo"] == nome)


def test_sem_prescricoes_pendentes_avisa(tela: AppTest) -> None:
    assert any("Nenhuma prescrição aguardando reserva" in i.value for i in tela.info)
    assert not tela.exception


def test_lista_a_prescricao_com_nome_do_paciente(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0002", "paracetamol")
    tela.run()
    opcoes = [str(o) for o in tela.selectbox(key="prescricao_escolhida").options]
    assert len(opcoes) == 1
    assert "Bruno Teste" in opcoes[0]
    assert "paracetamol" in opcoes[0]
    assert "dr. Bruno" in opcoes[0]


def test_aprovar_cria_a_reserva_sem_baixar_o_estoque(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0002", "paracetamol")
    inicial = _estoque(api, "paracetamol")["quantidade_estoque"]
    tela.run()
    tela.text_input(key="farmaceutico").input("farm. Carla")
    botao(tela, "Aprovar reserva").click().run()
    assert not tela.exception
    assert any(
        "Reserva 1 aprovada: 1 × paracetamol para Bruno Teste" in s.value for s in tela.success
    )
    reservas = api.get("/reservas").json()
    assert [(r["medicamento"], r["quantidade"], r["aprovado_por"]) for r in reservas] == [
        ("paracetamol", 1, "farm. Carla")
    ]
    assert _estoque(api, "paracetamol")["quantidade_estoque"] == inicial
    assert api.get("/prescricoes/sem-reserva").json() == []


def test_aprovar_sem_nome_do_farmaceutico_nao_reserva(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0002", "paracetamol")
    tela.run()
    botao(tela, "Aprovar reserva").click().run()
    assert any("farmacêutico responsável" in e.value for e in tela.error)
    assert api.get("/reservas").json() == []


def test_quantidade_acima_do_disponivel_e_barrada(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0002", "paracetamol")
    tela.run()
    tela.text_input(key="farmaceutico").input("farm. Carla")
    tela.number_input(key="qtd_reserva_1").set_value(9999)
    botao(tela, "Aprovar reserva").click().run()
    assert any("Estoque insuficiente" in e.value for e in tela.error)
    assert api.get("/reservas").json() == []


def test_substituicao_exige_confirmar_com_o_medico(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0001", "amoxicilina")  # sem estoque na farmácia
    tela.run()
    azitro = next(
        e for e in tela.selectbox(key="med_reserva_1").options if "azitromicina" in str(e)
    )
    tela.selectbox(key="med_reserva_1").select(azitro).run()
    assert any("Substituição" in w.value for w in tela.warning)
    tela.text_input(key="farmaceutico").input("farm. Carla")
    botao(tela, "Aprovar reserva").click().run()
    assert any("substituição com o médico" in e.value for e in tela.error)
    assert api.get("/reservas").json() == []

    tela.checkbox(key="ciente_subst_1").check()
    botao(tela, "Aprovar reserva").click().run()
    reserva = api.get("/reservas").json()[0]
    assert reserva["medicamento"] == "azitromicina"
    assert reserva["medicamento_prescrito"] == "amoxicilina"


def test_mostra_os_substitutos_e_ja_seleciona_o_primeiro(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0001", "amoxicilina")  # sem estoque na farmácia
    tela.run()
    assert any("Substitutos sugeridos" in i.value and "azitromicina" in i.value for i in tela.info)
    assert "azitromicina" in str(tela.selectbox(key="med_reserva_1").value)
    assert any("Substituição" in w.value for w in tela.warning)


def test_alergia_aparece_para_o_farmaceutico(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0007", "amoxicilina")  # PAC-0007 tem alergia a penicilina
    tela.run()
    assert any("Alergia" in w.value for w in tela.warning)


def test_medicamento_fora_do_cadastro_avisa_o_farmaceutico(api: TestClient, tela: AppTest) -> None:
    prescrever(api, "PAC-0002", "xaropeinexistente")
    tela.run()
    assert any("não está cadastrado na farmácia" in w.value for w in tela.warning)


def test_painel_de_estoque_destaca_itens_abaixo_do_minimo(tela: AppTest) -> None:
    assert any("ceftriaxona" in w.value and "abaixo do mínimo" in w.value for w in tela.warning)
    tabela = tela.dataframe[0].value
    linha = tabela[tabela["Medicamento"] == "ceftriaxona"].iloc[0]
    assert linha["Situação"] == "⚠️ abaixo do mínimo"
    colunas = {"Previsão (dias)", "Acaba em", "Consumo 30d · adultos", "Disponível"}
    assert colunas <= set(tabela.columns)
    assert len(tabela) == 13


def test_analise_da_farmacia_e_pedida_uma_vez_so_por_prescricao(
    api: TestClient, tela: AppTest, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    prescrever(api, "PAC-0002", "paracetamol")
    cliente = tela.session_state["cliente_api"]
    pedidos: list[int] = []
    original = cliente.analisar_reserva
    monkeypatch.setattr(
        cliente, "analisar_reserva", lambda pid: pedidos.append(pid) or original(pid)
    )
    tela.run()
    tela.number_input(key="qtd_reserva_1").set_value(2).run()
    tela.text_input(key="farmaceutico").input("farm. Carla").run()
    assert pedidos == [1]
