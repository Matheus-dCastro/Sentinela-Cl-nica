"""Composition Root da P2: monta RAG (pgvector + Colab) + LLM + 3 especialistas (imports lazy)."""

from __future__ import annotations

from dataclasses import dataclass

from sentinela.application.ports import (
    ClinicalMcpReadPort,
    EmbeddingProviderPort,
    MedicamentosSpecialistPort,
    NormativeRagPort,
    SegurancaParecerSpecialistPort,
    TriagemFilaSpecialistPort,
)
from sentinela.domain.entities import (
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
)
from sentinela.infrastructure.llm.groq_adapter import StructuredLlmPort
from sentinela.main.config import SentinelaSettings, load_settings


class NoOpClinicalMcpReadPort(ClinicalMcpReadPort):
    """Substituto somente-leitura seguro enquanto o servidor MCP de P1 não está injetado."""

    def consultar_historico_paciente(self, paciente_token: str) -> HistoricoPaciente:
        return HistoricoPaciente(paciente_token=paciente_token)

    def listar_fila_atendimento(self) -> list[ItemFilaAtendimento]:
        return []

    def verificar_estoque_e_demanda(
        self,
        principio_ativo: str | None = None,
        dias: int = 30,
    ) -> list[ItemEstoqueMedicamento]:
        return []


@dataclass(frozen=True, slots=True)
class P2ClinicalComponents:
    """Pacote dos componentes de P2 prontos para injeção nos grafos LangGraph de P3."""

    rag: NormativeRagPort
    embedding: EmbeddingProviderPort
    triagem: TriagemFilaSpecialistPort
    medicamentos: MedicamentosSpecialistPort
    seguranca: SegurancaParecerSpecialistPort


def build_p2_components(
    settings: SentinelaSettings | None = None,
    mcp_port: ClinicalMcpReadPort | None = None,
    rag_port: NormativeRagPort | None = None,
    embedding_port: EmbeddingProviderPort | None = None,
    llm_port: StructuredLlmPort | None = None,
) -> P2ClinicalComponents:
    """Constrói o pipeline RAG + 3 Especialistas de P2 com inicialização lazy."""
    from sentinela.infrastructure.llm import (
        GroqClinicalAdapter,
        MedicamentosSpecialist,
        SegurancaParecerSpecialist,
        TriagemFilaSpecialist,
    )
    from sentinela.infrastructure.rag import (
        HttpColabEmbeddingAdapter,
        PgVectorNormativeRepository,
    )

    cfg = settings or load_settings()
    embedding = embedding_port or HttpColabEmbeddingAdapter.from_settings(cfg)
    rag = rag_port or PgVectorNormativeRepository(
        cfg.psycopg_dsn,
        embedding,
        table_name=cfg.rag_table_name,
        embedding_dim=cfg.rag_embedding_dim,
    )
    mcp = mcp_port or NoOpClinicalMcpReadPort()
    llm = llm_port or GroqClinicalAdapter(
        api_key=cfg.groq_keys_list,
        model=cfg.groq_model,
        fallback_models=cfg.groq_fallback_models_list,
        timeout_seconds=cfg.groq_timeout_seconds,
    )

    return P2ClinicalComponents(
        rag=rag,
        embedding=embedding,
        triagem=TriagemFilaSpecialist(rag, mcp, llm, top_k=cfg.rag_top_k),
        medicamentos=MedicamentosSpecialist(rag, mcp, llm),
        seguranca=SegurancaParecerSpecialist(rag, mcp, llm),
    )
