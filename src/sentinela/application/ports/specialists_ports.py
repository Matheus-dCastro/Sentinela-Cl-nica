"""Portas dos 3 Especialistas Clínicos de P2 consumidas pelos grafos LangGraph de P3."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from sentinela.domain.entities import (
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    FichaTecnicaTriagem,
    ParecerApoioClinico,
)


@runtime_checkable
class TriagemVisaoSpecialistPort(Protocol):
    """Especialista 1: Triagem & Visão (VLM + RAG Protocolo de Manchester)."""

    def classificar(
        self,
        ficha: FichaTecnicaTriagem,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> ClassificacaoRiscoPreliminar:
        """Extrai contexto multimodal e classifica cor/prioridade pelo Protocolo de Manchester."""
        ...


@runtime_checkable
class HistoricoSegurancaSpecialistPort(Protocol):
    """Especialista 2: Histórico & Segurança Clínica (MCP Histórico + RAG Bulário/Diretrizes)."""

    def analisar_seguranca(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ClassificacaoRiscoPreliminar,
    ) -> AvaliacaoSegurancaHistorico:
        """Cruza sintomas e medicações com histórico do paciente e bulário normativo."""
        ...


@runtime_checkable
class ApoioClinicoFilaAgendaSpecialistPort(Protocol):
    """Especialista 3: Apoio Clínico, Agenda & Fila (MCP Fila/Agenda -> Proposta HITL)."""

    def consolidar_parecer(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ClassificacaoRiscoPreliminar,
        seguranca: AvaliacaoSegurancaHistorico,
    ) -> ParecerApoioClinico:
        """Consolida parecer médico e propõe ordenação de fila e agendamento para HITL."""
        ...
