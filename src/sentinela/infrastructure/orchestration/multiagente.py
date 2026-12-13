"""Arquitetura 3: Sistema Multiagente (Supervisor + 3 Especialistas).

Mesmas duas fases do workflow fixo, mas o supervisor aciona o especialista de segurança
só quando ele é necessário, evitando chamadas redundantes em casos simples.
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
    no_medicamentos,
    no_seguranca_prescricao,
    no_seguranca_triagem,
    no_triagem_fila,
)
from sentinela.infrastructure.orchestration.supervisor import (
    NO_SUPERVISOR,
    EstadoPrescricaoMultiagente,
    EstadoTriagemMultiagente,
    Supervisor,
    rotear_apos_supervisor,
)


def build_multiagente_triagem(
    triagem: TriagemFilaSpecialistPort,
    seguranca: SegurancaParecerSpecialistPort,
    supervisor: Supervisor,
) -> CompiledStateGraph:
    """Fase 1: triagem & fila -> supervisor -> (segurança & parecer)?"""
    grafo = StateGraph(EstadoTriagemMultiagente)
    grafo.add_node(NO_TRIAGEM_FILA, no_triagem_fila(triagem))
    grafo.add_node(NO_SUPERVISOR, supervisor.no_triagem)
    grafo.add_node(NO_SEGURANCA_TRIAGEM, no_seguranca_triagem(seguranca))

    grafo.add_edge(START, NO_TRIAGEM_FILA)
    grafo.add_edge(NO_TRIAGEM_FILA, NO_SUPERVISOR)
    grafo.add_conditional_edges(
        NO_SUPERVISOR,
        rotear_apos_supervisor,
        {NO_SEGURANCA_TRIAGEM: NO_SEGURANCA_TRIAGEM, END: END},
    )
    grafo.add_edge(NO_SEGURANCA_TRIAGEM, END)
    return grafo.compile()


def build_multiagente_prescricao(
    medicamentos: MedicamentosSpecialistPort,
    seguranca: SegurancaParecerSpecialistPort,
    supervisor: Supervisor,
) -> CompiledStateGraph:
    """Fase 2: medicamentos -> supervisor -> (segurança da prescrição)?"""
    grafo = StateGraph(EstadoPrescricaoMultiagente)
    grafo.add_node(NO_MEDICAMENTOS, no_medicamentos(medicamentos))
    grafo.add_node(NO_SUPERVISOR, supervisor.no_prescricao)
    grafo.add_node(NO_SEGURANCA_PRESCRICAO, no_seguranca_prescricao(seguranca))

    grafo.add_edge(START, NO_MEDICAMENTOS)
    grafo.add_edge(NO_MEDICAMENTOS, NO_SUPERVISOR)
    grafo.add_conditional_edges(
        NO_SUPERVISOR,
        rotear_apos_supervisor,
        {NO_SEGURANCA_PRESCRICAO: NO_SEGURANCA_PRESCRICAO, END: END},
    )
    grafo.add_edge(NO_SEGURANCA_PRESCRICAO, END)
    return grafo.compile()
