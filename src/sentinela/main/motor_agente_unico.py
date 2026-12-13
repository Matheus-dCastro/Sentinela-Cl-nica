"""Motor clínico da Arquitetura 2 (Agente Único, ReAct + Reflexão), no contrato `MotorClinico`."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langgraph.graph.state import CompiledStateGraph

from sentinela.application.ports import ClinicalMcpReadPort, NormativeRagPort
from sentinela.infrastructure.orchestration.agente_unico import (
    build_agente_unico_prescricao,
    build_agente_unico_triagem,
)
from sentinela.main.motor_langgraph import MotorLangGraph


class MotorAgenteUnico(MotorLangGraph):
    """Um só modelo com chamada de ferramentas nativa decide o que consultar."""

    def __init__(
        self,
        rag: NormativeRagPort,
        modelo: BaseChatModel,
        *,
        max_passos: int = 8,
        max_reflexoes: int = 2,
        top_k: int = 5,
    ) -> None:
        self._rag = rag
        self._modelo = modelo
        self._opcoes = {"max_passos": max_passos, "max_reflexoes": max_reflexoes, "top_k": top_k}

    def _grafo_triagem(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph:
        return build_agente_unico_triagem(self._modelo, mcp, self._rag, **self._opcoes)

    def _grafo_prescricao(self, mcp: ClinicalMcpReadPort) -> CompiledStateGraph:
        return build_agente_unico_prescricao(self._modelo, mcp, self._rag, **self._opcoes)


def criar_modelo_gemini(api_key: str, modelo: str) -> BaseChatModel:
    """Modelo de chat com chamada de ferramentas nativa, o mesmo do `.env` das outras."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(model=modelo, google_api_key=api_key, temperature=0)
