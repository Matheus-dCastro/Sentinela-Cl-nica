"""Testes das rotas da API, no repositório em memória e no Postgres (ver conftest.py)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinela.main.api_factory import criar_app_simulado

ENF = "enf. Ana"
MED = "dr. Bruno"


def _ficha(token: str = "PAC-0002", **alteracoes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "paciente_token": token,
        "queixa_principal": "Dor de garganta, tosse seca e coriza há 2 dias",
        "idade": 38,
        "sexo": "M",
        "sinais_vitais": {"pas_mmhg": 120, "pad_mmhg": 80, "spo2_percent": 98.0, "eva_dor": 2},
    }
    base.update(alteracoes)
    return base


def _triar(client: TestClient, ficha: dict[str, Any]) -> dict[str, Any]:
    resposta = client.post("/triagens", json=ficha)
    assert resposta.status_code == 201, resposta.text
    return resposta.json()  # type: ignore[no-any-return]


def _entrar_na_fila(client: TestClient, token: str = "PAC-0002", **ficha: Any) -> dict[str, Any]:
    triagem = _triar(client, _ficha(token, **ficha))
    resposta = client.post(
        f"/triagens/{triagem['triagem_id']}/fila", json={"acao": "APROVAR", "responsavel": ENF}
    )
    assert resposta.status_code == 200, resposta.text
    return resposta.json()  # type: ignore[no-any-return]


def _estoque(client: TestClient, principio: str) -> dict[str, Any]:
    itens = client.get("/estoque").json()
    return next(i for i in itens if i["principio_ativo"] == principio)


def _prescrever(
    client: TestClient, atendimento_id: int, token: str, medicamento: str
) -> dict[str, Any]:
    resposta = client.post(
        f"/atendimentos/{atendimento_id}/prescricao",
        json={
            "paciente_token": token,
            "medicamento": medicamento,
            "posologia": "1 comprimido de 8/8h",
            "prescrito_por": MED,
        },
    )
    assert resposta.status_code == 201, resposta.text
    return resposta.json()  # type: ignore[no-any-return]


def _analisar(
    client: TestClient, atendimento_id: int, token: str, medicamento: str
) -> dict[str, Any]:
    resposta = client.post(
        f"/atendimentos/{atendimento_id}/prescricao/analise",
        json={"paciente_token": token, "medicamento": medicamento},
    )
    assert resposta.status_code == 200, resposta.text
    return resposta.json()  # type: ignore[no-any-return]


# ------------------------------------------------------------------ infra e pacientes
def test_health_informa_o_modo(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok", "modo": "teste", "motor": "simulado"}


def test_fila_comeca_vazia_como_no_seed(client: TestClient) -> None:
    assert client.get("/fila").json() == []


def test_app_simulado_traz_fila_de_demonstracao() -> None:
    fila = TestClient(criar_app_simulado()).get("/fila").json()
    assert [i["cor"] for i in fila] == ["VERMELHO", "AMARELO", "VERDE", "AZUL"]
    assert [i["posicao"] for i in fila] == [1, 2, 3, 4]


def test_cadastrar_paciente_devolve_so_o_codigo(client: TestClient) -> None:
    resposta = client.post(
        "/pacientes",
        json={"nome": "Maria Teste", "cpf": "529.982.247-25", "sexo": "F"},
    )
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert list(corpo) == ["paciente_token"]
    assert corpo["paciente_token"].startswith("PAC-")


def test_cadastrar_mesmo_cpf_devolve_o_mesmo_codigo(client: TestClient) -> None:
    primeiro = client.post("/pacientes", json={"nome": "Ana Exemplo", "cpf": "10000791989"})
    assert primeiro.json()["paciente_token"] == "PAC-0001"


def test_cadastrar_cpf_invalido_retorna_422(client: TestClient) -> None:
    resposta = client.post("/pacientes", json={"nome": "Fulano", "cpf": "11111111111"})
    assert resposta.status_code == 422
    assert "11111111111" not in resposta.text


def test_buscar_paciente_por_nome_e_por_cpf(client: TestClient) -> None:
    por_nome = client.get("/pacientes", params={"busca": "heitor"}).json()
    assert [p["paciente_token"] for p in por_nome] == ["PAC-0008"]
    por_cpf = client.get("/pacientes", params={"busca": "100.063.352-76"}).json()
    assert [p["paciente_token"] for p in por_cpf] == ["PAC-0008"]
    assert "cpf" not in por_nome[0]


def test_obter_paciente_pelo_codigo(client: TestClient) -> None:
    corpo = client.get("/pacientes/PAC-0002").json()
    assert corpo["paciente_token"] == "PAC-0002"
    assert corpo["nome"] == "Bruno Teste"
    assert "cpf" not in corpo


def test_obter_paciente_inexistente_retorna_404(client: TestClient) -> None:
    assert client.get("/pacientes/PAC-9999").status_code == 404


def test_nome_do_paciente_da_fila_pode_ser_consultado(client: TestClient) -> None:
    _entrar_na_fila(client, "PAC-0002")
    token = client.get("/fila").json()[0]["paciente_token"]
    assert client.get(f"/pacientes/{token}").json()["nome"] == "Bruno Teste"


# --------------------------------------------------------------------- histórico
def test_historico_vem_como_texto_simples(client: TestClient) -> None:
    corpo = client.get("/pacientes/PAC-0008/historico").json()
    assert corpo["alergias_status"] == "nega"
    assert "varfarina 5 mg 1x/dia" in corpo["medicacoes_em_uso"]
    assert "insuficiência renal crônica" in corpo["comorbidades"]
    assert corpo["idoso_ou_vulneravel"] is True
    assert any("pico hipertensivo" in a for a in corpo["atendimentos_previos"])


def test_historico_de_paciente_inexistente_retorna_404(client: TestClient) -> None:
    assert client.get("/pacientes/PAC-9999/historico").status_code == 404


# ------------------------------------------------------------------ fase 1: triagem
def test_triagem_leve_propoe_verde(client: TestClient) -> None:
    corpo = _triar(client, _ficha())
    assert corpo["status"] == "aguardando_aprovacao_fila"
    assert corpo["atendimento_id"] is None
    assert corpo["proposta"]["cor"] == "VERDE"
    assert corpo["proposta"]["tempo_alvo_minutos"] == 120
    assert corpo["proposta"]["posicao_sugerida"] == 1


def test_triagem_nao_grava_nada_antes_da_aprovacao(client: TestClient) -> None:
    antes = client.get("/pacientes/PAC-0002/historico").json()
    _triar(client, _ficha(alergias_relatadas_triagem=["látex"]))
    assert client.get("/fila").json() == []
    assert client.get("/pacientes/PAC-0002/historico").json() == antes


def test_ficha_de_paciente_inexistente_retorna_404(client: TestClient) -> None:
    assert client.post("/triagens", json=_ficha("PAC-9999")).status_code == 404


def test_sinal_vital_critico_vai_para_vermelho(client: TestClient) -> None:
    ficha = _ficha(sinais_vitais={"spo2_percent": 82.0, "eva_dor": 0})
    proposta = _triar(client, ficha)["proposta"]
    assert proposta["cor"] == "VERMELHO"
    assert proposta["alertas"][0]["tipo"] == "SINAL_VITAL_CRITICO"


def test_gestante_amarela_usa_tempo_alvo_obstetrico(client: TestClient) -> None:
    ficha = _ficha(
        "PAC-0009",
        idade=27,
        gestante_ou_puerpera=True,
        semanas_gestacao=32,
        sinais_vitais={"eva_dor": 5},
    )
    proposta = _triar(client, ficha)["proposta"]
    assert proposta["cor"] == "AMARELO"
    assert proposta["tempo_alvo_minutos"] == 30
    assert proposta["paciente_vulneravel"] is True


def test_regra_da_fila_vermelho_na_frente_e_idoso_antes_de_adulto(client: TestClient) -> None:
    _entrar_na_fila(client, "PAC-0002", sinais_vitais={"spo2_percent": 82.0, "eva_dor": 0})
    _entrar_na_fila(client, "PAC-0003")
    idoso = _triar(client, _ficha("PAC-0008", idade=70))["proposta"]
    assert idoso["paciente_vulneravel"] is True
    assert idoso["posicao_sugerida"] == 2
    fila = client.get("/fila").json()
    assert [i["cor"] for i in fila] == ["VERMELHO", "VERDE"]


# ------------------------------------------------------------ fase 1: decisão (HITL)
def test_aprovar_grava_a_triagem_e_entra_na_fila(client: TestClient) -> None:
    corpo = _entrar_na_fila(client, "PAC-0002", alergias_relatadas_triagem=["látex"])
    assert corpo["status"] == "fila_aprovada"
    assert isinstance(corpo["atendimento_id"], int)
    assert corpo["posicao_final"] == 1
    fila = client.get("/fila").json()
    assert fila[0]["atendimento_id"] == corpo["atendimento_id"]
    assert fila[0]["paciente_token"] == "PAC-0002"
    assert fila[0]["cor"] == "VERDE"
    historico = client.get("/pacientes/PAC-0002/historico").json()
    assert historico["alergias_status"] == "possui"
    assert "látex" in historico["alergias"]
    assert any("Dor de garganta" in a for a in historico["atendimentos_previos"])


def test_reordenar_usa_a_posicao_manual(client: TestClient) -> None:
    _entrar_na_fila(client, "PAC-0003")
    triagem = _triar(client, _ficha("PAC-0002"))
    resposta = client.post(
        f"/triagens/{triagem['triagem_id']}/fila",
        json={"acao": "REORDENAR", "posicao_manual": 1, "responsavel": ENF},
    )
    assert resposta.json()["posicao_final"] == 1
    assert [i["paciente_token"] for i in client.get("/fila").json()] == ["PAC-0002", "PAC-0003"]


def test_posicao_manual_alem_do_fim_vai_para_o_fim(client: TestClient) -> None:
    _entrar_na_fila(client, "PAC-0003")
    triagem = _triar(client, _ficha("PAC-0002"))
    resposta = client.post(
        f"/triagens/{triagem['triagem_id']}/fila",
        json={"acao": "REORDENAR", "posicao_manual": 50, "responsavel": ENF},
    )
    assert resposta.json()["posicao_final"] == 2


def test_rejeitar_nao_grava_nada(client: TestClient) -> None:
    antes = client.get("/pacientes/PAC-0002/historico").json()
    triagem = _triar(client, _ficha())
    resposta = client.post(
        f"/triagens/{triagem['triagem_id']}/fila", json={"acao": "REJEITAR", "responsavel": ENF}
    )
    assert resposta.json()["status"] == "fila_rejeitada"
    assert client.get("/fila").json() == []
    assert client.get("/pacientes/PAC-0002/historico").json() == antes


def test_decidir_duas_vezes_retorna_409(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    resposta = client.post(
        f"/triagens/{corpo['triagem_id']}/fila", json={"acao": "APROVAR", "responsavel": ENF}
    )
    assert resposta.status_code == 409
    assert len(client.get("/fila").json()) == 1


def test_paciente_que_ja_esta_na_fila_nao_inicia_nova_triagem(client: TestClient) -> None:
    _entrar_na_fila(client)
    resposta = client.post("/triagens", json=_ficha())
    assert resposta.status_code == 409
    assert len(client.get("/fila").json()) == 1


def test_decidir_triagem_inexistente_retorna_404(client: TestClient) -> None:
    resposta = client.post("/triagens/TRI-9999/fila", json={"acao": "APROVAR", "responsavel": ENF})
    assert resposta.status_code == 404
    assert "detalhe" in resposta.json()


@pytest.mark.parametrize(
    "decisao",
    [
        {"acao": "REORDENAR", "responsavel": ENF},
        {"acao": "APROVAR", "posicao_manual": 2, "responsavel": ENF},
        {"acao": "APROVAR", "responsavel": "   "},
        {"acao": "APAGAR", "responsavel": ENF},
    ],
)
def test_decisao_invalida_retorna_422(client: TestClient, decisao: dict[str, Any]) -> None:
    triagem = _triar(client, _ficha())
    assert client.post(f"/triagens/{triagem['triagem_id']}/fila", json=decisao).status_code == 422


@pytest.mark.parametrize(
    "alteracao",
    [
        {"queixa_principal": ""},
        {"idade": -1},
        {"campo_inesperado": "x"},
        {"semanas_gestacao": 20},
        {"sinais_vitais": {"eva_dor": 11}},
        {"paciente_token": "[PACIENTE_1]"},
        {"nega_alergias": True, "alergias_relatadas_triagem": ["dipirona"]},
    ],
)
def test_ficha_invalida_retorna_422(client: TestClient, alteracao: dict[str, Any]) -> None:
    assert client.post("/triagens", json=_ficha(**alteracao)).status_code == 422


# ----------------------------------------------- fases 2 e 3: prescrição e administração
def test_prescricao_de_quem_nao_esta_na_fila_retorna_404(client: TestClient) -> None:
    resposta = client.post(
        "/atendimentos/1/prescricao",
        json={"paciente_token": "PAC-0002", "medicamento": "paracetamol", "prescrito_por": MED},
    )
    assert resposta.status_code == 404


def test_prescricao_com_paciente_trocado_retorna_409(client: TestClient) -> None:
    corpo = _entrar_na_fila(client, "PAC-0002")
    resposta = client.post(
        f"/atendimentos/{corpo['atendimento_id']}/prescricao",
        json={"paciente_token": "PAC-0003", "medicamento": "paracetamol", "prescrito_por": MED},
    )
    assert resposta.status_code == 409


def test_analise_nao_grava_e_mantem_o_paciente_na_fila(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    analise = _analisar(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    assert analise["alertas"] == []
    assert analise["reserva_proposta"]["medicamento"] == "paracetamol"
    assert analise["reserva_proposta"]["requer_aprovacao_humana"] is True
    assert isinstance(analise["reserva_proposta"]["medicamento_id"], int)
    assert len(client.get("/fila").json()) == 1


def test_prescrever_tira_o_paciente_da_fila(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    assert isinstance(prescricao["prescricao_id"], int)
    assert isinstance(prescricao["medicamento_id"], int)
    assert client.get("/fila").json() == []


def test_prescrever_duas_vezes_no_mesmo_atendimento_retorna_404(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    resposta = client.post(
        f"/atendimentos/{corpo['atendimento_id']}/prescricao",
        json={"paciente_token": "PAC-0002", "medicamento": "dipirona", "prescrito_por": MED},
    )
    assert resposta.status_code == 404


def test_baixa_de_estoque_so_acontece_na_administracao(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    inicial = _estoque(client, "paracetamol")
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    assert _estoque(client, "paracetamol")["quantidade_estoque"] == inicial["quantidade_estoque"]

    reserva = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "quantidade": 2, "aprovado_por": MED},
    )
    assert reserva.status_code == 201
    assert reserva.json()["status"] == "reservada"
    reservado = _estoque(client, "paracetamol")
    assert reservado["quantidade_estoque"] == inicial["quantidade_estoque"]
    assert reservado["reservado"] == 2
    assert reservado["disponivel"] == inicial["quantidade_estoque"] - 2

    reserva_id = reserva.json()["reserva_id"]
    administrada = client.post(
        f"/reservas/{reserva_id}/administracao", json={"enfermeiro": ENF, "tomou": True}
    )
    assert administrada.json() == {"reserva_id": reserva_id, "status": "administrada"}
    depois = _estoque(client, "paracetamol")
    assert depois["quantidade_estoque"] == inicial["quantidade_estoque"] - 2
    assert depois["reservado"] == 0
    # O consumo vai para a faixa etária do paciente (adulto), que alimenta a previsão de demanda.
    assert depois["consumo_por_faixa"]["adulto"] == inicial["consumo_por_faixa"]["adulto"] + 2


def test_paciente_que_nao_tomou_cancela_a_reserva_sem_baixa(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    inicial = _estoque(client, "paracetamol")
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    reserva_id = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "quantidade": 5, "aprovado_por": MED},
    ).json()["reserva_id"]
    cancelada = client.post(
        f"/reservas/{reserva_id}/administracao", json={"enfermeiro": ENF, "tomou": False}
    ).json()
    assert cancelada["status"] == "cancelada"
    depois = _estoque(client, "paracetamol")
    assert depois["quantidade_estoque"] == inicial["quantidade_estoque"]
    assert depois["disponivel"] == inicial["quantidade_estoque"]
    assert depois["consumo_por_faixa"] == inicial["consumo_por_faixa"]
    de_novo = client.post(f"/reservas/{reserva_id}/administracao", json={"enfermeiro": ENF})
    assert de_novo.status_code == 409


def test_administrar_duas_vezes_retorna_409_e_nao_baixa_de_novo(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    inicial = _estoque(client, "dipirona")["quantidade_estoque"]
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "dipirona")
    reserva_id = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "aprovado_por": MED},
    ).json()["reserva_id"]
    url = f"/reservas/{reserva_id}/administracao"
    assert client.post(url, json={"enfermeiro": ENF}).status_code == 200
    assert client.post(url, json={"enfermeiro": ENF}).status_code == 409
    assert _estoque(client, "dipirona")["quantidade_estoque"] == inicial - 1


def test_administrar_reserva_inexistente_retorna_404(client: TestClient) -> None:
    resposta = client.post("/reservas/999/administracao", json={"enfermeiro": ENF})
    assert resposta.status_code == 404


def test_reserva_acima_do_disponivel_retorna_409(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    resposta = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={
            "medicamento_id": prescricao["medicamento_id"],
            "quantidade": 9999,
            "aprovado_por": MED,
        },
    )
    assert resposta.status_code == 409
    assert "Estoque insuficiente" in resposta.json()["detalhe"]


def test_reserva_de_medicamento_inexistente_retorna_404(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    resposta = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": 9999, "aprovado_por": MED},
    )
    assert resposta.status_code == 404


def test_reserva_de_prescricao_inexistente_retorna_404(client: TestClient) -> None:
    resposta = client.post(
        "/prescricoes/9999/reserva", json={"medicamento_id": 1, "aprovado_por": MED}
    )
    assert resposta.status_code == 404


def test_reserva_sem_nome_do_aprovador_retorna_422(client: TestClient) -> None:
    resposta = client.post("/prescricoes/1/reserva", json={"medicamento_id": 1, "aprovado_por": ""})
    assert resposta.status_code == 422


def test_medicamento_em_falta_sugere_substituto(client: TestClient) -> None:
    corpo = _entrar_na_fila(client, "PAC-0001")
    analise = _analisar(client, corpo["atendimento_id"], "PAC-0001", "amoxicilina")
    assert analise["estoque_do_prescrito"]["disponivel"] == 0
    assert analise["substitutos_sugeridos"] == ["azitromicina"]
    assert analise["reserva_proposta"]["medicamento"] == "azitromicina"


def test_alergia_a_classe_gera_alerta_e_troca_a_reserva(client: TestClient) -> None:
    # PAC-0012 tem alergia registrada a anti-inflamatórios não esteroidais.
    corpo = _entrar_na_fila(client, "PAC-0012", idade=59)
    analise = _analisar(client, corpo["atendimento_id"], "PAC-0012", "ibuprofeno")
    assert analise["alertas"][0]["tipo"] == "ALERGIA"
    assert analise["alertas"][0]["gravidade"] == "ALTA"
    assert analise["reserva_proposta"]["medicamento"] == "paracetamol"
    assert "ibuprofeno" not in analise["substitutos_sugeridos"]


def test_alergia_registrada_na_triagem_vale_na_prescricao(client: TestClient) -> None:
    corpo = _entrar_na_fila(client, "PAC-0002", alergias_relatadas_triagem=["dipirona"])
    analise = _analisar(client, corpo["atendimento_id"], "PAC-0002", "dipirona")
    assert analise["alertas"][0]["tipo"] == "ALERGIA"
    assert analise["reserva_proposta"]["medicamento"] == "paracetamol"


def test_medicamento_fora_do_cadastro_nao_tem_reserva_proposta(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    analise = _analisar(client, corpo["atendimento_id"], "PAC-0002", "xaropeinexistente")
    assert analise["estoque_do_prescrito"] is None
    assert analise["reserva_proposta"] is None
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "xaropeinexistente")
    assert prescricao["medicamento_id"] is None


# ---------------------------------------------------- listas para farmácia e administração
def test_prescricao_aparece_para_a_farmacia_ate_ser_tratada(client: TestClient) -> None:
    assert client.get("/prescricoes/sem-reserva").json() == []
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")

    pendentes = client.get("/prescricoes/sem-reserva").json()
    assert len(pendentes) == 1
    assert pendentes[0]["prescricao_id"] == prescricao["prescricao_id"]
    assert pendentes[0]["paciente_token"] == "PAC-0002"
    assert pendentes[0]["medicamento"] == "paracetamol"
    assert pendentes[0]["posologia"] == "1 comprimido de 8/8h"
    assert pendentes[0]["prescrito_por"] == MED

    client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "aprovado_por": MED},
    )
    assert client.get("/prescricoes/sem-reserva").json() == []


def test_analise_da_farmacia_sugere_o_mesmo_substituto_do_medico(client: TestClient) -> None:
    corpo = _entrar_na_fila(client, "PAC-0001")
    do_medico = _analisar(client, corpo["atendimento_id"], "PAC-0001", "amoxicilina")
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0001", "amoxicilina")

    # o paciente já saiu da fila e a farmácia ainda recebe a mesma análise
    da_farmacia = client.get(f"/prescricoes/{prescricao['prescricao_id']}/analise")
    assert da_farmacia.status_code == 200
    assert da_farmacia.json() == do_medico
    assert da_farmacia.json()["substitutos_sugeridos"] == ["azitromicina"]


def test_analise_da_farmacia_de_prescricao_ja_tratada_retorna_404(client: TestClient) -> None:
    assert client.get("/prescricoes/999/analise").status_code == 404
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "aprovado_por": MED},
    )
    resposta = client.get(f"/prescricoes/{prescricao['prescricao_id']}/analise")
    assert resposta.status_code == 404


def test_reservas_aguardando_administracao_somem_depois_de_administradas(
    client: TestClient,
) -> None:
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "paracetamol")
    reserva_id = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "quantidade": 3, "aprovado_por": MED},
    ).json()["reserva_id"]

    pendentes = client.get("/reservas").json()
    assert [r["reserva_id"] for r in pendentes] == [reserva_id]
    assert pendentes[0]["paciente_token"] == "PAC-0002"
    assert pendentes[0]["medicamento"] == "paracetamol"
    assert pendentes[0]["apresentacao"] == "comprimido 500 mg"
    assert pendentes[0]["quantidade"] == 3
    assert pendentes[0]["aprovado_por"] == MED
    assert pendentes[0]["status"] == "reservada"

    client.post(f"/reservas/{reserva_id}/administracao", json={"enfermeiro": ENF})
    assert client.get("/reservas").json() == []
    administradas = client.get("/reservas", params={"status": "administrada"}).json()
    assert [r["reserva_id"] for r in administradas] == [reserva_id]


def test_reserva_cancelada_lista_no_status_cancelada(client: TestClient) -> None:
    corpo = _entrar_na_fila(client)
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0002", "dipirona")
    reserva_id = client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": prescricao["medicamento_id"], "aprovado_por": MED},
    ).json()["reserva_id"]
    client.post(f"/reservas/{reserva_id}/administracao", json={"enfermeiro": ENF, "tomou": False})
    assert client.get("/reservas").json() == []
    canceladas = client.get("/reservas", params={"status": "cancelada"}).json()
    assert [r["reserva_id"] for r in canceladas] == [reserva_id]
    # prescrição já tratada não volta para a fila da farmácia
    assert client.get("/prescricoes/sem-reserva").json() == []


def test_reserva_com_substituto_mostra_o_prescrito_e_o_reservado(client: TestClient) -> None:
    corpo = _entrar_na_fila(client, "PAC-0001")
    prescricao = _prescrever(client, corpo["atendimento_id"], "PAC-0001", "amoxicilina")
    azitro = _estoque(client, "azitromicina")["medicamento_id"]
    client.post(
        f"/prescricoes/{prescricao['prescricao_id']}/reserva",
        json={"medicamento_id": azitro, "aprovado_por": MED},
    )
    reserva = client.get("/reservas").json()[0]
    assert reserva["medicamento_prescrito"] == "amoxicilina"
    assert reserva["medicamento"] == "azitromicina"


def test_status_de_reserva_invalido_retorna_422(client: TestClient) -> None:
    assert client.get("/reservas", params={"status": "qualquer"}).status_code == 422


# ------------------------------------------------------------------------- estoque
def test_estoque_traz_consumo_sem_previsao(client: TestClient) -> None:
    item = _estoque(client, "paracetamol")
    assert isinstance(item["medicamento_id"], int)
    assert set(item["consumo_por_faixa"]) == {"crianca", "adulto", "idoso", "nao_informada"}
    assert item["previsao_dias"] is None  # a previsão só vem de /estoque/previsao


def test_estoque_marca_itens_abaixo_do_minimo(client: TestClient) -> None:
    assert _estoque(client, "ceftriaxona")["abaixo_do_minimo"] is True
    assert _estoque(client, "paracetamol")["abaixo_do_minimo"] is False


def test_estoque_tem_a_linha_do_acido_acetilsalicilico(client: TestClient) -> None:
    assert _estoque(client, "ácido acetilsalicílico")["quantidade_estoque"] == 100


def test_estoque_filtra_por_principio_ativo(client: TestClient) -> None:
    itens = client.get("/estoque", params={"principio_ativo": "dipirona"}).json()
    assert [i["principio_ativo"] for i in itens] == ["dipirona"]
    assert client.get("/estoque", params={"principio_ativo": "inexistente"}).status_code == 404
