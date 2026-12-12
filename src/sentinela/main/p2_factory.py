"""Composition Root da P2: monta RAG + VLM + 3 especialistas (imports lazy)."""

from __future__ import annotations

from dataclasses import dataclass

from sentinela.application.ports import (
    ClinicalMcpReadPort,
    EmbeddingProviderPort,
    NormativeRagPort,
)
from sentinela.domain.entities import HistoricoPaciente, ItemFilaAtendimento, SlotAgendaMedica
from sentinela.main.config import SentinelaSettings, load_settings


class NoOpClinicalMcpReadPort:
    """Substituto seguro enquanto o servidor MCP de P1 não está injetado."""

    def consultar_historico_paciente(self, paciente_token: str) -> HistoricoPaciente:
        return HistoricoPaciente(paciente_token=paciente_token)

    def consultar_agenda_medica(
        self, especialidade: str | None = None, urgencia: str | None = None
    ) -> list[SlotAgendaMedica]:
        return []

    def listar_fila_atendimento(self) -> list[ItemFilaAtendimento]:
        return []


@dataclass(frozen=True)
class P2ClinicalComponents:
    rag: NormativeRagPort
    embedding: EmbeddingProviderPort
    triagem: object
    seguranca: object
    apoio: object


def build_p2_components(
    settings: SentinelaSettings | None = None,
    mcp_port: ClinicalMcpReadPort | None = None,
    rag_port: NormativeRagPort | None = None,
    embedding_port: EmbeddingProviderPort | None = None,
) -> P2ClinicalComponents:
    from sentinela.infrastructure.llm import (
        ApoioClinicoFilaAgendaSpecialist,
        GeminiClinicalAdapter,
        HistoricoSegurancaSpecialist,
        TriagemVisaoSpecialist,
    )
    from sentinela.infrastructure.rag import (
        HttpColabEmbeddingAdapter,
        HttpColabVisionPreprocessAdapter,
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
    gemini = GeminiClinicalAdapter(api_key=cfg.google_api_key, model=cfg.gemini_model)
    pre = (
        HttpColabVisionPreprocessAdapter.from_settings(cfg)
        if cfg.colab_enable_vision_preprocess
        else None
    )
    return P2ClinicalComponents(
        rag=rag,
        embedding=embedding,
        triagem=TriagemVisaoSpecialist(rag, gemini, gemini, pre, top_k=cfg.rag_top_k),
        seguranca=HistoricoSegurancaSpecialist(rag, mcp, gemini),
        apoio=ApoioClinicoFilaAgendaSpecialist(mcp, gemini),
    )
