"""Motor clínico da Arquitetura 2 (Agente Único, ReAct + Reflexão), no contrato `MotorClinico`."""

from __future__ import annotations

from collections.abc import Sequence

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


def criar_modelo_groq(
    api_keys: str | Sequence[str],
    modelo: str,
    *,
    fallback_models: str | Sequence[str] = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b"),
    timeout_seconds: float = 60.0,
) -> BaseChatModel:
    """Modelo de chat Groq com chamada de ferramentas nativa e fallback de chaves/modelos."""
    from sentinela.infrastructure.llm.groq_adapter import GroqChatModel, normalizar_chaves_groq

    return GroqChatModel(
        model=modelo,
        fallback_models=normalizar_chaves_groq(fallback_models),
        api_keys=normalizar_chaves_groq(api_keys),
        temperature=0.0,
        timeout_seconds=timeout_seconds,
    )
