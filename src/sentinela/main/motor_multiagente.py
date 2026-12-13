"""Motor clínico da Arquitetura 3 (Supervisor + 3 Especialistas), no contrato `MotorClinico`."""

from __future__ import annotations

from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import ClinicalMcpReadPort
from sentinela.infrastructure.orchestration.multiagente import (
    build_multiagente_prescricao,
    build_multiagente_triagem,
)
from sentinela.infrastructure.orchestration.supervisor import Supervisor
from sentinela.main.motor_langgraph import MotorComEspecialistas


class MotorMultiagente(MotorComEspecialistas):
    """O supervisor aciona o especialista de segurança só quando necessário."""

    def _grafo_triagem(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph:
        return build_multiagente_triagem(
            self._triagem(mcp), self._seguranca(mcp), Supervisor(self._llm, mcp)
        )

    def _grafo_prescricao(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph:
        return build_multiagente_prescricao(
            self._medicamentos(mcp), self._seguranca(mcp), Supervisor(self._llm, mcp)
        )
