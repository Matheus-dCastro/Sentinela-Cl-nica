"""Motor clínico da Arquitetura 1 (Workflow de Fluxo Fixo), no contrato `MotorClinico`.

Substitui o `MotorSimulado` no `ServicoClinico`: cada chamada roda o grafo da fase
correspondente e devolve só a proposta. Quem aprova e grava continua sendo a API.
"""

from __future__ import annotations

from collections.abc import Sequence

from sentinela.application.ports import ClinicalMcpReadPort, NormativeRagPort
from sentinela.controllers.http.schemas import (
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
)
from sentinela.infrastructure.llm.gemini_adapter import StructuredLlmPort
from sentinela.infrastructure.llm.specialists import (
    MedicamentosSpecialist,
    SegurancaParecerSpecialist,
    TriagemFilaSpecialist,
)
from sentinela.infrastructure.orchestration.workflow_fixo import (
    build_workflow_fixo_prescricao,
    build_workflow_fixo_triagem,
)
from sentinela.main.conversoes_motor import (
    McpLeituraDoServico,
    analise_prescricao_para_api,
    ficha_da_prescricao,
    ficha_para_dominio,
    proposta_fila_para_api,
)


class MotorWorkflowFixo:
    """`MotorClinico` que executa o workflow fixo sobre os 3 especialistas da P2."""

    def __init__(self, rag: NormativeRagPort, llm: StructuredLlmPort, *, top_k: int = 5) -> None:
        self._rag = rag
        self._llm = llm
        self._top_k = top_k

    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: Sequence[ItemFilaOut]
    ) -> PropostaFilaOut:
        mcp = McpLeituraDoServico(historico, fila=fila)
        grafo = build_workflow_fixo_triagem(
            TriagemFilaSpecialist(self._rag, mcp, self._llm, top_k=self._top_k),
            self._seguranca(mcp),
        )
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
        mcp = McpLeituraDoServico(historico, estoque=estoque)
        grafo = build_workflow_fixo_prescricao(
            MedicamentosSpecialist(self._rag, mcp, self._llm),
            self._seguranca(mcp),
        )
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

    def _seguranca(self, mcp: ClinicalMcpReadPort) -> SegurancaParecerSpecialist:
        return SegurancaParecerSpecialist(self._rag, mcp, self._llm)
