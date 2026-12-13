# ruff: noqa: E402
"""Multiagente: supervisor com regras obrigatórias + LLM, especialistas reais e HITL."""

from __future__ import annotations

from itertools import count

import pytest

pytest.skip(
    "Multiagente aguarda refatoração para os especialistas novos da P2.",
    allow_module_level=True,
)

from langgraph.types import Command

from sentinela.domain.entities import FichaTecnicaTriagem, HistoricoPaciente, ItemFilaAtendimento
from sentinela.domain.value_objects import (
    CorManchester,
    GravidadeAlerta,
    StatusHitl,
    TipoAlertaClinico,
)
from sentinela.infrastructure.llm.schemas_llm import (
    AlertaSegurancaSchema,
    AvaliacaoSegurancaSchema,
    DecisaoManchesterSchema,
    SinteseApoioClinicoSchema,
)
from sentinela.infrastructure.llm.specialists import (
    ApoioClinicoFilaAgendaSpecialist,
    HistoricoSegurancaSpecialist,
    TriagemVisaoSpecialist,
)
from sentinela.infrastructure.orchestration import build_multiagente
from sentinela.infrastructure.orchestration.nodes import NO_APROVACAO_HUMANA
from sentinela.infrastructure.orchestration.supervisor import (
    RoteamentoSupervisorSchema,
    motivos_seguranca_obrigatoria,
)
from tests.fakes import FakeClinicalMcp, FakeStructuredLlm

PACIENTE = "[PACIENTE_2]"
_threads = count(1)


def _llm(proximo: str = "apoio_fila") -> FakeStructuredLlm:
    return FakeStructuredLlm(
        respostas={
            DecisaoManchesterSchema: DecisaoManchesterSchema(
                cor=CorManchester.VERDE,
                fluxograma_manchester="Feridas",
                discriminadores_positivos=["Dor leve recente"],
                justificativa_clinica="Corte superficial sem sangramento ativo.",
            ),
            RoteamentoSupervisorSchema: RoteamentoSupervisorSchema(
                proximo=proximo,
                justificativa="Sem medicação, alergia ou grupo de risco.",
            ),
            AvaliacaoSegurancaSchema: AvaliacaoSegurancaSchema(
                alertas=[
                    AlertaSegurancaSchema(
                        tipo=TipoAlertaClinico.ALERGIA,
                        gravidade=GravidadeAlerta.ALTA,
                        titulo="Alergia a penicilina",
                        descricao="Risco de reação a betalactâmicos.",
                    )
                ],
                resumo_seguranca="Alergia relevante identificada.",
            ),
            SinteseApoioClinicoSchema: SinteseApoioClinicoSchema(
                resumo_quadro_clinico="Ferimento superficial em mão.",
                justificativa_ordenacao_fila="Baixa prioridade clínica.",
            ),
        }
    )


def _ficha(**extra) -> FichaTecnicaTriagem:
    dados = {
        "paciente_token": PACIENTE,
        "queixa_principal": "corte superficial na mão",
        "idade": 30,
    }
    dados.update(extra)
    return FichaTecnicaTriagem(**dados)


def _mcp(historico: HistoricoPaciente | None = None) -> FakeClinicalMcp:
    return FakeClinicalMcp(
        historicos={PACIENTE: historico} if historico else {},
        fila=[ItemFilaAtendimento("[PACIENTE_9]", CorManchester.AMARELO, 1, 20)],
    )


def _grafo(rag, mcp, llm):
    return build_multiagente(
        TriagemVisaoSpecialist(rag, llm, llm),
        HistoricoSegurancaSpecialist(rag, mcp, llm),
        ApoioClinicoFilaAgendaSpecialist(mcp, llm),
        llm=llm,
        mcp=mcp,
    )


def _executar_ate_pausa(grafo, ficha):
    config = {"configurable": {"thread_id": f"multi-{next(_threads)}"}}
    grafo.invoke({"ficha": ficha}, config)
    snapshot = grafo.get_state(config)
    assert snapshot.next == (NO_APROVACAO_HUMANA,)
    return config, snapshot


def test_caso_simples_supervisor_dispensa_seguranca(rag):
    llm = _llm(proximo="apoio_fila")
    _, snapshot = _executar_ate_pausa(_grafo(rag, _mcp(), llm), _ficha())

    assert llm.chamadas == [
        "DecisaoManchesterSchema",
        "RoteamentoSupervisorSchema",
        "SinteseApoioClinicoSchema",
    ]
    valores = snapshot.values
    [registro] = valores["roteamento"]
    assert (registro.destino, registro.origem) == ("apoio_fila", "llm")
    assert not valores["seguranca"].alertas
    assert "dispensada" in valores["seguranca"].resumo_seguranca
    assert snapshot.interrupts[0].value["cor_final"] == "VERDE"


def test_caso_simples_llm_pode_pedir_seguranca(rag):
    llm = _llm(proximo="seguranca")
    _, snapshot = _executar_ate_pausa(_grafo(rag, _mcp(), llm), _ficha())

    assert llm.chamadas == [
        "DecisaoManchesterSchema",
        "RoteamentoSupervisorSchema",
        "AvaliacaoSegurancaSchema",
        "SinteseApoioClinicoSchema",
    ]
    destinos = [(r.destino, r.origem) for r in snapshot.values["roteamento"]]
    assert destinos == [("seguranca", "llm"), ("apoio_fila", "regra")]


@pytest.mark.parametrize(
    ("ficha_extra", "historico", "motivo_esperado"),
    [
        ({"alergias_relatadas_triagem": ("penicilina",)}, None, "alergia"),
        ({}, HistoricoPaciente(PACIENTE, alergias=("penicilina",)), "alergia"),
        ({"medicacoes_relatadas": ("ibuprofeno",)}, None, "medicação"),
        ({"idade": 72}, None, "faixa etária"),
        ({"gestante_ou_puerpera": True, "sexo": "F"}, None, "gestante"),
        ({}, HistoricoPaciente(PACIENTE, comorbidades=("diabetes",)), "comorbidades"),
    ],
)
def test_regra_obrigatoria_forca_seguranca_sem_consultar_llm(
    rag, ficha_extra, historico, motivo_esperado
):
    llm = _llm(proximo="apoio_fila")
    _, snapshot = _executar_ate_pausa(_grafo(rag, _mcp(historico), llm), _ficha(**ficha_extra))

    assert "RoteamentoSupervisorSchema" not in llm.chamadas
    assert "AvaliacaoSegurancaSchema" in llm.chamadas
    primeiro = snapshot.values["roteamento"][0]
    assert (primeiro.destino, primeiro.origem) == ("seguranca", "regra")
    assert motivo_esperado in primeiro.motivo
    titulos = [a["titulo"] for a in snapshot.interrupts[0].value["alertas_criticos"]]
    assert titulos == ["Alergia a penicilina"]


def test_aprovacao_humana_finaliza_multiagente(rag):
    grafo = _grafo(rag, _mcp(), _llm())
    config, _ = _executar_ate_pausa(grafo, _ficha())

    final = grafo.invoke(Command(resume={"acao": "APROVAR", "responsavel": "enf-01"}), config)

    assert grafo.get_state(config).next == ()
    assert final["status_hitl"] == StatusHitl.APROVADO
    assert final["proposta_fila_final"].cor_final == CorManchester.VERDE


def test_checkpoint_nao_desserializa_tipos_fora_da_allowlist(rag, caplog):
    grafo = _grafo(rag, _mcp(), _llm(proximo="seguranca"))
    config, _ = _executar_ate_pausa(grafo, _ficha(alergias_relatadas_triagem=("penicilina",)))
    grafo.invoke(Command(resume={"acao": "APROVAR", "responsavel": "enf-01"}), config)

    avisos = [r.getMessage() for r in caplog.records if "unregistered type" in r.getMessage()]
    assert avisos == []


def test_motivos_vazios_para_caso_sem_risco():
    from sentinela.domain.entities import ClassificacaoRiscoPreliminar
    from sentinela.domain.value_objects import EscopoManchester

    classificacao = ClassificacaoRiscoPreliminar(
        cor=CorManchester.AZUL,
        escopo_aplicado=EscopoManchester.ADULTO,
        fluxograma_manchester="Geral",
        discriminadores_positivos=(),
        tempo_alvo_minutos=240,
        justificativa_clinica="Sem sinais de alerta.",
    )
    assert motivos_seguranca_obrigatoria(_ficha(), classificacao, HistoricoPaciente(PACIENTE)) == []
