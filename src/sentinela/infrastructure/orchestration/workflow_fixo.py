"""Arquitetura 1: Workflow de Fluxo Fixo (execução linear obrigatória + HITL)."""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import (
    ApoioClinicoFilaAgendaSpecialistPort,
    HistoricoSegurancaSpecialistPort,
    TriagemVisaoSpecialistPort,
)
from sentinela.infrastructure.orchestration.checkpoint import criar_checkpointer_memoria
from sentinela.infrastructure.orchestration.nodes import (
    NO_APOIO_FILA,
    NO_APROVACAO_HUMANA,
    NO_SEGURANCA,
    NO_TRIAGEM,
    NosEspecialistas,
    no_aprovacao_humana,
)
from sentinela.infrastructure.orchestration.state import TriagemState


def build_workflow_fixo(
    triagem: TriagemVisaoSpecialistPort,
    seguranca: HistoricoSegurancaSpecialistPort,
    apoio: ApoioClinicoFilaAgendaSpecialistPort,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    """Monta o grafo: triagem -> segurança -> apoio/fila -> aprovação humana.

    O checkpointer guarda o estado durante a pausa do HITL. Por padrão fica em memória,
    com a allowlist de tipos da triagem; para persistir entre processos, injete um
    checkpointer Postgres configurado com `criar_serializador()`.
    """
    nos = NosEspecialistas(triagem=triagem, seguranca=seguranca, apoio=apoio)

    grafo = StateGraph(TriagemState)
    grafo.add_node(NO_TRIAGEM, nos.no_triagem)
    grafo.add_node(NO_SEGURANCA, nos.no_seguranca)
    grafo.add_node(NO_APOIO_FILA, nos.no_apoio_fila)
    grafo.add_node(NO_APROVACAO_HUMANA, no_aprovacao_humana)

    grafo.add_edge(START, NO_TRIAGEM)
    grafo.add_edge(NO_TRIAGEM, NO_SEGURANCA)
    grafo.add_edge(NO_SEGURANCA, NO_APOIO_FILA)
    grafo.add_edge(NO_APOIO_FILA, NO_APROVACAO_HUMANA)
    grafo.add_edge(NO_APROVACAO_HUMANA, END)

    return grafo.compile(checkpointer=checkpointer or criar_checkpointer_memoria())
