"""Portas dos 3 Especialistas de P2 consumidas pelos grafos LangGraph de P3.

Alinhadas à PROPOSTA.md (sem visão/imagens, sem agenda médica, sem ato médico/clinicar),
com foco reforçado na triagem, gestão de medicamentos/estoque e segurança do paciente.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from sentinela.domain.entities import (
    AnaliseMedicamentos,
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    FichaTecnicaTriagem,
    ParecerApoioClinico,
    ParecerSeguranca,
    ResultadoTriagemFila,
)


@runtime_checkable
class TriagemFilaSpecialistPort(Protocol):
    """Especialista 1: Triagem & Fila (LLM + RAG Manchester + MCP Fila -> Proposta HITL)."""

    def triar_e_propor_fila(self, ficha: FichaTecnicaTriagem) -> ResultadoTriagemFila:
        """Extrai sintomas/medicações, classifica risco Manchester e sugere posição na fila."""
        ...


@runtime_checkable
class MedicamentosSpecialistPort(Protocol):
    """Especialista 2: Medicamentos (MCP Estoque + RAG Bulário -> Substituto/Reserva HITL)."""

    def analisar_medicamento(
        self,
        medicamento_prescrito: str,
        *,
        paciente_token: str | None = None,
        alergias_conhecidas: Sequence[str] = (),
        comorbidades: Sequence[str] = (),
        gestante: bool = False,
        idade: int | None = None,
        quantidade: int = 1,
        dias_demanda: int = 30,
    ) -> AnaliseMedicamentos:
        """Verifica estoque, cobertura por faixa etária, substituto em falta e propõe reserva."""
        ...


@runtime_checkable
class SegurancaParecerSpecialistPort(Protocol):
    """Especialista 3: Segurança & Parecer (MCP Histórico + RAG Bulário).

    Não altera classificação de risco nem posição na fila e não clinica.
    """

    def analisar_seguranca_e_parecer(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ResultadoTriagemFila | None = None,
        *,
        medicamento_prescrito: str | None = None,
        substitutos_sugeridos: Sequence[str] = (),
        alergias_status: str = "nao_informado",
    ) -> ParecerSeguranca:
        """Cruza triagem, histórico e medicações com diretrizes/bulário e emite alertas/parecer."""
        ...


# ---------------------------------------------------------------------------
# Portas legadas mantidas para compatibilidade de imports durante transição
# ---------------------------------------------------------------------------
@runtime_checkable
class TriagemVisaoSpecialistPort(Protocol):
    """Porta legada (use TriagemFilaSpecialistPort)."""

    def classificar(
        self,
        ficha: FichaTecnicaTriagem,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> ClassificacaoRiscoPreliminar: ...


@runtime_checkable
class HistoricoSegurancaSpecialistPort(Protocol):
    """Porta legada (use SegurancaParecerSpecialistPort)."""

    def analisar_seguranca(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ClassificacaoRiscoPreliminar,
    ) -> AvaliacaoSegurancaHistorico: ...


@runtime_checkable
class ApoioClinicoFilaAgendaSpecialistPort(Protocol):
    """Porta legada (substituída por TriagemFilaSpecialistPort + MedicamentosSpecialistPort)."""

    def consolidar_parecer(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ClassificacaoRiscoPreliminar,
        seguranca: AvaliacaoSegurancaHistorico,
    ) -> ParecerApoioClinico: ...
