"""Workflow fixo de ponta a ponta com especialistas reais, RAG em memória e LLM/MCP falsos."""

from __future__ import annotations

from itertools import count

import pytest
from langgraph.types import Command
from pydantic import ValidationError

from sentinela.domain.entities import FichaTecnicaTriagem, HistoricoPaciente, ItemFilaAtendimento
from sentinela.domain.value_objects import (
    CorManchester,
    GravidadeAlerta,
    SinaisVitais,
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
from sentinela.infrastructure.orchestration import AcaoHitl, DecisaoHitl, build_workflow_fixo
from sentinela.infrastructure.orchestration.nodes import NO_APROVACAO_HUMANA
from sentinela.infrastructure.rag.chunking import carregar_chunks_normativos
from sentinela.infrastructure.rag.colab_client import DeterministicHashEmbeddingAdapter
from sentinela.infrastructure.rag.pgvector_repository import InMemoryNormativeRagRepository
from sentinela.main.config import PROJECT_ROOT
from tests.fakes import FakeClinicalMcp, FakeStructuredLlm

PACIENTE = "[PACIENTE_1]"
_threads = count(1)


@pytest.fixture(scope="session")
def rag() -> InMemoryNormativeRagRepository:
    embedding = DeterministicHashEmbeddingAdapter()
    repo = InMemoryNormativeRagRepository(embedding)
    chunks = carregar_chunks_normativos(PROJECT_ROOT / "data" / "normas")
    repo.upsert_chunks(chunks, embedding.embed_documents([c.conteudo for c in chunks]))
    return repo


@pytest.fixture
def mcp() -> FakeClinicalMcp:
    return FakeClinicalMcp(
        historicos={
            PACIENTE: HistoricoPaciente(
                paciente_token=PACIENTE,
                alergias=("dipirona",),
                comorbidades=("hipertensão",),
                medicacoes_em_uso=("losartana",),
            )
        },
        fila=[
            ItemFilaAtendimento("[PACIENTE_9]", CorManchester.VERMELHO, 1, 5),
            ItemFilaAtendimento("[PACIENTE_8]", CorManchester.VERDE, 2, 40),
        ],
    )


def _llm(risco_reclassificado: CorManchester | None = None) -> FakeStructuredLlm:
    return FakeStructuredLlm(
        respostas={
            DecisaoManchesterSchema: DecisaoManchesterSchema(
                cor=CorManchester.LARANJA,
                fluxograma_manchester="Dor torácica",
                discriminadores_positivos=["Dor precordial"],
                justificativa_clinica="Dor torácica típica com sudorese.",
            ),
            AvaliacaoSegurancaSchema: AvaliacaoSegurancaSchema(
                alertas=[
                    AlertaSegurancaSchema(
                        tipo=TipoAlertaClinico.ALERGIA,
                        gravidade=GravidadeAlerta.CRITICA,
                        titulo="Alergia a dipirona",
                        descricao="Paciente com alergia registrada a dipirona.",
                        conduta_recomendada="Não administrar dipirona.",
                    )
                ],
                risco_reclassificado=risco_reclassificado,
                motivo_reclassificacao="Instabilidade" if risco_reclassificado else None,
                resumo_seguranca="Alergia crítica identificada.",
            ),
            SinteseApoioClinicoSchema: SinteseApoioClinicoSchema(
                resumo_quadro_clinico="Dor torácica em hipertenso alérgico a dipirona.",
                recomendacoes_conduta=["ECG imediato"],
                justificativa_ordenacao_fila="Risco cardiovascular elevado.",
            ),
        }
    )


def _grafo(rag, mcp, llm):
    return build_workflow_fixo(
        TriagemVisaoSpecialist(rag, llm, llm),
        HistoricoSegurancaSpecialist(rag, mcp, llm),
        ApoioClinicoFilaAgendaSpecialist(mcp, llm),
    )


def _ficha() -> FichaTecnicaTriagem:
    return FichaTecnicaTriagem(
        paciente_token=PACIENTE,
        queixa_principal="dor no peito com sudorese",
        idade=58,
        sexo="M",
        sinais_vitais=SinaisVitais(pas_mmhg=160, pad_mmhg=100, fc_bpm=110, spo2_percent=95),
        alergias_relatadas_triagem=("dipirona",),
    )


def _config() -> dict:
    return {"configurable": {"thread_id": f"teste-{next(_threads)}"}}


def _iniciar(grafo, config):
    grafo.invoke({"ficha": _ficha()}, config)
    snapshot = grafo.get_state(config)
    assert snapshot.next == (NO_APROVACAO_HUMANA,)
    return snapshot.interrupts[0].value


def test_executa_especialistas_em_ordem_e_pausa_para_aprovacao(rag, mcp):
    llm = _llm()
    grafo = _grafo(rag, mcp, llm)
    config = _config()

    proposta = _iniciar(grafo, config)

    assert llm.chamadas == [
        "DecisaoManchesterSchema",
        "AvaliacaoSegurancaSchema",
        "SinteseApoioClinicoSchema",
    ]
    assert proposta["cor_final"] == "LARANJA"
    assert proposta["tempo_alvo_minutos"] == 10
    assert proposta["posicao_sugerida"] == 2
    assert [a["titulo"] for a in proposta["alertas_criticos"]] == ["Alergia a dipirona"]
    assert proposta["erro_validacao"] is None

    valores = grafo.get_state(config).values
    assert valores["status_hitl"] == StatusHitl.PENDENTE_APROVACAO
    assert "decisao_hitl" not in valores


def test_reclassificacao_de_seguranca_eleva_cor_final(rag, mcp):
    grafo = _grafo(rag, mcp, _llm(risco_reclassificado=CorManchester.VERMELHO))

    proposta = _iniciar(grafo, _config())

    assert proposta["cor_final"] == "VERMELHO"
    assert proposta["requer_atendimento_imediato"] is True
    assert proposta["posicao_sugerida"] == 1


@pytest.mark.parametrize(
    ("decisao", "status", "posicao_final"),
    [
        ({"acao": "APROVAR", "responsavel": "enf-01"}, StatusHitl.APROVADO, 2),
        (
            {"acao": "REORDENAR", "posicao_manual": 1, "responsavel": "enf-01"},
            StatusHitl.REORDENADO_MANUALMENTE,
            1,
        ),
        ({"acao": "REJEITAR", "responsavel": "med-02"}, StatusHitl.REJEITADO, None),
    ],
)
def test_retomada_registra_decisao_humana(rag, mcp, decisao, status, posicao_final):
    grafo = _grafo(rag, mcp, _llm())
    config = _config()
    _iniciar(grafo, config)

    final = grafo.invoke(Command(resume=decisao), config)

    assert grafo.get_state(config).next == ()
    assert final["status_hitl"] == status
    assert final["decisao_hitl"].responsavel == decisao["responsavel"]
    if posicao_final is None:
        assert final["proposta_fila_final"] is None
    else:
        assert final["proposta_fila_final"].posicao_sugerida == posicao_final
    # A proposta original do especialista é preservada para auditoria.
    assert final["parecer"].proposta_fila.posicao_sugerida == 2


def test_decisao_invalida_reapresenta_proposta_com_erro(rag, mcp):
    grafo = _grafo(rag, mcp, _llm())
    config = _config()
    _iniciar(grafo, config)

    grafo.invoke(Command(resume={"acao": "REORDENAR", "responsavel": "enf-01"}), config)

    snapshot = grafo.get_state(config)
    assert snapshot.next == (NO_APROVACAO_HUMANA,)
    assert "posicao_manual" in snapshot.interrupts[-1].value["erro_validacao"]

    final = grafo.invoke(
        Command(resume={"acao": "REORDENAR", "posicao_manual": 1, "responsavel": "enf-01"}),
        config,
    )
    assert final["status_hitl"] == StatusHitl.REORDENADO_MANUALMENTE


def test_threads_sao_independentes(rag, mcp):
    grafo = _grafo(rag, mcp, _llm())
    config_a, config_b = _config(), _config()
    _iniciar(grafo, config_a)
    _iniciar(grafo, config_b)

    grafo.invoke(Command(resume={"acao": "APROVAR", "responsavel": "enf-01"}), config_a)

    assert grafo.get_state(config_a).next == ()
    assert grafo.get_state(config_b).next == (NO_APROVACAO_HUMANA,)


@pytest.mark.parametrize(
    "dados",
    [
        {"acao": "REORDENAR", "responsavel": "enf-01"},
        {"acao": "APROVAR", "posicao_manual": 3, "responsavel": "enf-01"},
        {"acao": "APROVAR", "responsavel": ""},
        {"acao": "REORDENAR", "posicao_manual": 0, "responsavel": "enf-01"},
        {"acao": "IGNORAR", "responsavel": "enf-01"},
    ],
)
def test_decisao_hitl_rejeita_entradas_invalidas(dados):
    with pytest.raises(ValidationError):
        DecisaoHitl.model_validate(dados)


def test_decisao_hitl_mapeia_status():
    assert DecisaoHitl(acao=AcaoHitl.APROVAR, responsavel="x").status_hitl == StatusHitl.APROVADO
