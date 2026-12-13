"""Motor clínico da Arquitetura 1 (Workflow de Fluxo Fixo), no contrato `MotorClinico`."""

from __future__ import annotations

from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import ClinicalMcpReadPort
from sentinela.infrastructure.orchestration.workflow_fixo import (
    build_workflow_fixo_prescricao,
    build_workflow_fixo_triagem,
)
from sentinela.main.motor_langgraph import MotorComEspecialistas


class MotorWorkflowFixo(MotorComEspecialistas):
    """Roda sempre os dois especialistas de cada fase, em ordem fixa."""

    def _grafo_triagem(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph:
        return build_workflow_fixo_triagem(self._triagem(mcp), self._seguranca(mcp))

    def _grafo_prescricao(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph:
        return build_workflow_fixo_prescricao(self._medicamentos(mcp), self._seguranca(mcp))
