"""Base dos motores clínicos da P3 no contrato `MotorClinico`.

Cada chamada monta os especialistas sobre os dados que o `ServicoClinico` já leu, roda o
grafo da fase e devolve só a proposta. Quem aprova e grava continua sendo a API. Cada
arquitetura só define como montar os seus dois grafos.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import ClinicalMcpReadPort, NormativeRagPort
from sentinela.controllers.http.schemas import (
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
)
from sentinela.infrastructure.llm.groq_adapter import StructuredLlmPort
from sentinela.infrastructure.llm.specialists import (
    MedicamentosSpecialist,
    SegurancaParecerSpecialist,
    TriagemFilaSpecialist,
)
from sentinela.main.conversoes_motor import (
    McpLeituraDoServico,
    analise_prescricao_para_api,
    ficha_da_prescricao,
    ficha_para_dominio,
    proposta_fila_para_api,
)


class MotorLangGraph(ABC):
    """Roda o grafo de cada fase e converte a saída para a API."""

    @abstractmethod
    def _grafo_triagem(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph: ...

    @abstractmethod
    def _grafo_prescricao(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph: ...

    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: Sequence[ItemFilaOut]
    ) -> PropostaFilaOut:
        grafo = self._grafo_triagem(McpLeituraDoServico(historico, fila=fila))
        ficha_dominio = ficha_para_dominio(ficha)
        final = grafo.invoke({"ficha": ficha_dominio, "alergias_status": historico.alergias_status})
        return proposta_fila_para_api(ficha_dominio, final["triagem"], final["parecer"])

    def analisar_prescricao(
        self,
        atendimento_id: int,
        medicamento: str,
        historico: HistoricoOut,
        estoque: Sequence[EstoqueItemOut],
    ) -> AnalisePrescricaoOut:
        grafo = self._grafo_prescricao(McpLeituraDoServico(historico, estoque=estoque))
        final = grafo.invoke(
            {
                "ficha": ficha_da_prescricao(historico, medicamento),
                "medicamento_prescrito": medicamento,
                "alergias_status": historico.alergias_status,
            }
        )
        return analise_prescricao_para_api(
            atendimento_id, final["analise_medicamentos"], final["parecer"], estoque
        )


class MotorComEspecialistas(MotorLangGraph):
    """Base das arquiteturas montadas sobre os 3 especialistas da P2."""

    def __init__(self, rag: NormativeRagPort, llm: StructuredLlmPort, *, top_k: int = 5) -> None:
        self._rag = rag
        self._llm = llm
        self._top_k = top_k

    def _triagem(self, mcp: ClinicalMcpReadPort) -> TriagemFilaSpecialist:
        return TriagemFilaSpecialist(self._rag, mcp, self._llm, top_k=self._top_k)

    def _medicamentos(self, mcp: ClinicalMcpReadPort) -> MedicamentosSpecialist:
        return MedicamentosSpecialist(self._rag, mcp, self._llm)

    def _seguranca(self, mcp: ClinicalMcpReadPort) -> SegurancaParecerSpecialist:
        return SegurancaParecerSpecialist(
            self._rag, mcp, self._llm, top_k=min(self._top_k, 3)
        )
