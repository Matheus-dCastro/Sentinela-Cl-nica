"""Multiagente: o supervisor aciona o especialista de segurança só quando necessário."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.graph import END

from sentinela.controllers.http.app import criar_app
from sentinela.controllers.http.schemas import FichaIn
from sentinela.domain.entities import HistoricoPaciente, ItemEstoqueMedicamento
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.infrastructure.llm.specialists import (
    MedicamentosSpecialist,
    SegurancaParecerSpecialist,
    TriagemFilaSpecialist,
)
from sentinela.infrastructure.orchestration import (
    Supervisor,
    build_multiagente_prescricao,
    build_multiagente_triagem,
)
from sentinela.infrastructure.orchestration.fases import (
    NO_MEDICAMENTOS,
    NO_SEGURANCA_PRESCRICAO,
    NO_SEGURANCA_TRIAGEM,
    NO_TRIAGEM_FILA,
)
from sentinela.infrastructure.orchestration.supervisor import NO_SUPERVISOR
from sentinela.infrastructure.rag.pgvector_repository import InMemoryNormativeRagRepository
from sentinela.main.api_factory import criar_servico
from sentinela.main.motor_multiagente import MotorMultiagente
from tests.fakes import FakeClinicalMcp, FakeStructuredLlm
from tests.unit.orchestration.cenarios import (
    ALERTA_ALERGIA,
    TOKEN,
    ficha_dominio,
    historico_out,
    llm_fake,
    nos_executados,
)

PARACETAMOL = ItemEstoqueMedicamento(
    medicamento_id=8,
    principio_ativo="paracetamol",
    apresentacao="comprimido 500 mg",
    quantidade_estoque=10,
    disponivel=10,
    estoque_minimo=2,
    abaixo_do_minimo=False,
)


def _grafo_triagem(
    rag: InMemoryNormativeRagRepository, mcp: FakeClinicalMcp, llm: FakeStructuredLlm
) -> Any:
    return build_multiagente_triagem(
        TriagemFilaSpecialist(rag, mcp, llm),
        SegurancaParecerSpecialist(rag, mcp, llm),
        Supervisor(llm, mcp),
    )


def _grafo_prescricao(
    rag: InMemoryNormativeRagRepository, mcp: FakeClinicalMcp, llm: FakeStructuredLlm
) -> Any:
    return build_multiagente_prescricao(
        MedicamentosSpecialist(rag, mcp, llm),
        SegurancaParecerSpecialist(rag, mcp, llm),
        Supervisor(llm, mcp),
    )


# ------------------------------------------------------------------ fase 1: triagem
def test_caso_simples_supervisor_dispensa_a_seguranca(
    rag: InMemoryNormativeRagRepository,
) -> None:
    llm = llm_fake(revisar=False)
    grafo = _grafo_triagem(rag, FakeClinicalMcp(), llm)
    entrada = {"ficha": ficha_dominio(), "alergias_status": "nega"}

    assert nos_executados(grafo, entrada) == [NO_TRIAGEM_FILA, NO_SUPERVISOR]
    assert "ParecerSegurancaSchema" not in llm.chamadas

    final = grafo.invoke(entrada)
    assert final["parecer"].alertas == ()
    assert "dispensada pelo supervisor" in final["parecer"].resumo_seguranca_triagem
    [registro] = final["roteamento"]
    assert (registro.origem, registro.destino) == ("llm", END)


def test_caso_simples_llm_pode_pedir_a_seguranca(rag: InMemoryNormativeRagRepository) -> None:
    llm = llm_fake(revisar=True)
    grafo = _grafo_triagem(rag, FakeClinicalMcp(), llm)
    entrada = {"ficha": ficha_dominio(), "alergias_status": "nega"}

    assert nos_executados(grafo, entrada) == [
        NO_TRIAGEM_FILA,
        NO_SUPERVISOR,
        NO_SEGURANCA_TRIAGEM,
    ]
    final = grafo.invoke(entrada)
    assert final["roteamento"][-1].origem == "llm"


@pytest.mark.parametrize(
    ("ficha", "historico", "alergias_status", "motivo"),
    [
        ({}, {"alergias": ("dipirona",)}, "possui", "alergia"),
        ({}, {}, "nao_informado", "alergias ainda não confirmadas"),
        ({"medicacoes_relatadas": ("losartana",)}, {}, "nega", "medicação"),
        ({}, {"comorbidades": ("asma",)}, "nega", "comorbidades"),
        ({"gestante_ou_puerpera": True}, {}, "nega", "gestante"),
        ({"idade": 72}, {}, "nega", "faixa etária"),
        ({"idade": 5}, {}, "nega", "faixa etária"),
        ({}, {"idoso_ou_vulneravel": True}, "nega", "vulnerável"),
    ],
)
def test_regras_obrigam_a_seguranca_mesmo_que_o_llm_dispense(
    rag: InMemoryNormativeRagRepository,
    ficha: dict[str, Any],
    historico: dict[str, Any],
    alergias_status: str,
    motivo: str,
) -> None:
    mcp = FakeClinicalMcp(historicos={TOKEN: HistoricoPaciente(paciente_token=TOKEN, **historico)})
    llm = llm_fake(revisar=False)
    grafo = _grafo_triagem(rag, mcp, llm)

    final = grafo.invoke({"ficha": ficha_dominio(**ficha), "alergias_status": alergias_status})

    [registro] = final["roteamento"]
    assert registro.origem == "regra"
    assert registro.destino == NO_SEGURANCA_TRIAGEM
    assert motivo in registro.motivo
    assert "RoteamentoSupervisorSchema" not in llm.chamadas
    assert "ParecerSegurancaSchema" in llm.chamadas


# ------------------------------------------------------------------ fase 2: prescrição
def test_prescricao_simples_dispensa_a_checagem(rag: InMemoryNormativeRagRepository) -> None:
    llm = llm_fake(revisar=False, reserva_id=8)
    grafo = _grafo_prescricao(rag, FakeClinicalMcp(estoque=[PARACETAMOL]), llm)
    entrada = {
        "ficha": ficha_dominio(),
        "medicamento_prescrito": "paracetamol",
        "alergias_status": "nega",
    }

    assert nos_executados(grafo, entrada) == [NO_MEDICAMENTOS, NO_SUPERVISOR]
    final = grafo.invoke(entrada)
    assert final["analise_medicamentos"].proposta_reserva.medicamento_id == 8
    assert final["parecer"].alertas == ()


def test_substituto_sugerido_obriga_a_checagem(rag: InMemoryNormativeRagRepository) -> None:
    llm = llm_fake(revisar=False, reserva_id=8, substitutos=["paracetamol"])
    grafo = _grafo_prescricao(rag, FakeClinicalMcp(estoque=[PARACETAMOL]), llm)
    entrada = {
        "ficha": ficha_dominio(),
        "medicamento_prescrito": "dipirona",
        "alergias_status": "nega",
    }

    assert nos_executados(grafo, entrada) == [
        NO_MEDICAMENTOS,
        NO_SUPERVISOR,
        NO_SEGURANCA_PRESCRICAO,
    ]
    final = grafo.invoke(entrada)
    assert "substituto sugerido" in final["roteamento"][-1].motivo
    assert "substituto: paracetamol" in llm.prompts[-1]


# ------------------------------------------------------------------ motor (contrato da API)
def test_motor_paciente_com_alergia_traz_os_alertas(rag: InMemoryNormativeRagRepository) -> None:
    motor = MotorMultiagente(rag, llm_fake(alertas=[ALERTA_ALERGIA], revisar=False))
    ficha = FichaIn(paciente_token=TOKEN, queixa_principal="Dor abdominal", idade=40)

    proposta = motor.classificar(ficha, historico_out(), [])

    assert [a.tipo for a in proposta.alertas] == ["ALERGIA"]


def test_motor_caso_simples_explica_a_dispensa(rag: InMemoryNormativeRagRepository) -> None:
    motor = MotorMultiagente(rag, llm_fake(revisar=False))
    ficha = FichaIn(paciente_token=TOKEN, queixa_principal="Dor abdominal", idade=40)
    historico = historico_out(
        alergias_status="nega", alergias=[], comorbidades=[], medicacoes_em_uso=[]
    )

    proposta = motor.classificar(ficha, historico, [])

    assert proposta.alertas == []
    assert "dispensada pelo supervisor" in proposta.justificativa


def test_api_com_multiagente_propoe_e_so_grava_apos_aprovacao(
    rag: InMemoryNormativeRagRepository,
) -> None:
    servico = criar_servico(RepositorioEmMemoria(), MotorMultiagente(rag, llm_fake()))
    client = TestClient(criar_app(servico, modo="teste"))

    resposta = client.post(
        "/triagens",
        json={"paciente_token": TOKEN, "queixa_principal": "Dor abdominal há 6 horas", "idade": 40},
    )
    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["proposta"]["cor"] == "AMARELO"
    assert client.get("/fila").json() == []

    aprovacao = client.post(
        f"/triagens/{corpo['triagem_id']}/fila",
        json={"acao": "APROVAR", "responsavel": "enf. Ana"},
    )
    assert aprovacao.status_code == 200, aprovacao.text
    assert len(client.get("/fila").json()) == 1
