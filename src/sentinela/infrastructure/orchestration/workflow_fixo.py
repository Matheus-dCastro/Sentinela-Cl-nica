"""Arquitetura 1: Workflow de Fluxo Fixo (execução linear obrigatória, sem desvios).

Ordem da PROPOSTA.md: Triagem -> RAG Manchester -> Fila -> Histórico/Segurança/Parecer ->
Prescrição médica -> Estoque -> Checagem de segurança da prescrição.

Como a prescrição é feita pelo médico entre as duas partes, o fluxo vira dois grafos: um
por fase. Cada grafo roda até a proposta e termina; a aprovação humana fica com a API.
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import (
    MedicamentosSpecialistPort,
    SegurancaParecerSpecialistPort,
    TriagemFilaSpecialistPort,
)
from sentinela.infrastructure.orchestration.fases import (
    NO_MEDICAMENTOS,
    NO_SEGURANCA_PRESCRICAO,
    NO_SEGURANCA_TRIAGEM,
    NO_TRIAGEM_FILA,
    EstadoPrescricao,
    EstadoTriagem,
    no_medicamentos,
    no_seguranca_prescricao,
    no_seguranca_triagem,
    no_triagem_fila,
)


def build_workflow_fixo_triagem(
    triagem: TriagemFilaSpecialistPort,
    seguranca: SegurancaParecerSpecialistPort,
) -> CompiledStateGraph:
    """Fase 1: triagem & fila -> segurança & parecer."""
    grafo = StateGraph(EstadoTriagem)
    grafo.add_node(NO_TRIAGEM_FILA, no_triagem_fila(triagem))
    grafo.add_node(NO_SEGURANCA_TRIAGEM, no_seguranca_triagem(seguranca))
    grafo.add_edge(START, NO_TRIAGEM_FILA)
    grafo.add_edge(NO_TRIAGEM_FILA, NO_SEGURANCA_TRIAGEM)
    grafo.add_edge(NO_SEGURANCA_TRIAGEM, END)
    return grafo.compile()


def build_workflow_fixo_prescricao(
    medicamentos: MedicamentosSpecialistPort,
    seguranca: SegurancaParecerSpecialistPort,
) -> CompiledStateGraph:
    """Fase 2: medicamentos (estoque/substituto/reserva) -> segurança da prescrição."""
    grafo = StateGraph(EstadoPrescricao)
    grafo.add_node(NO_MEDICAMENTOS, no_medicamentos(medicamentos))
    grafo.add_node(NO_SEGURANCA_PRESCRICAO, no_seguranca_prescricao(seguranca))
    grafo.add_edge(START, NO_MEDICAMENTOS)
    grafo.add_edge(NO_MEDICAMENTOS, NO_SEGURANCA_PRESCRICAO)
    grafo.add_edge(NO_SEGURANCA_PRESCRICAO, END)
    return grafo.compile()
