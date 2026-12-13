"""Arquitetura 3: Sistema Multiagente (Supervisor + 3 Especialistas) com HITL."""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import (
    ApoioClinicoFilaAgendaSpecialistPort,
    ClinicalMcpReadPort,
    HistoricoSegurancaSpecialistPort,
    TriagemVisaoSpecialistPort,
)
from sentinela.infrastructure.llm.gemini_adapter import StructuredLlmPort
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
from sentinela.infrastructure.orchestration.supervisor import Supervisor, rotear_apos_supervisor

NO_SUPERVISOR = "supervisor"


def build_multiagente(
    triagem: TriagemVisaoSpecialistPort,
    seguranca: HistoricoSegurancaSpecialistPort,
    apoio: ApoioClinicoFilaAgendaSpecialistPort,
    *,
    llm: StructuredLlmPort,
    mcp: ClinicalMcpReadPort,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    """Monta o grafo: triagem -> supervisor -> (segurança -> supervisor)? -> apoio/fila -> HITL.

    A triagem é sempre a primeira etapa e o apoio/fila sempre a última antes da aprovação
    humana. O supervisor decide apenas se a revisão de segurança acontece.
    """
    nos = NosEspecialistas(triagem=triagem, seguranca=seguranca, apoio=apoio)
    supervisor = Supervisor(llm=llm, mcp=mcp)

    grafo = StateGraph(TriagemState)
    grafo.add_node(NO_TRIAGEM, nos.no_triagem)
    grafo.add_node(NO_SUPERVISOR, supervisor.no_supervisor)
    grafo.add_node(NO_SEGURANCA, nos.no_seguranca)
    grafo.add_node(NO_APOIO_FILA, nos.no_apoio_fila)
    grafo.add_node(NO_APROVACAO_HUMANA, no_aprovacao_humana)

    grafo.add_edge(START, NO_TRIAGEM)
    grafo.add_edge(NO_TRIAGEM, NO_SUPERVISOR)
    grafo.add_conditional_edges(
        NO_SUPERVISOR,
        rotear_apos_supervisor,
        {NO_SEGURANCA: NO_SEGURANCA, NO_APOIO_FILA: NO_APOIO_FILA},
    )
    grafo.add_edge(NO_SEGURANCA, NO_SUPERVISOR)
    grafo.add_edge(NO_APOIO_FILA, NO_APROVACAO_HUMANA)
    grafo.add_edge(NO_APROVACAO_HUMANA, END)

    return grafo.compile(checkpointer=checkpointer or criar_checkpointer_memoria())
