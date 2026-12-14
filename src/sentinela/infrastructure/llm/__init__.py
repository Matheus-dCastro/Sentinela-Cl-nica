"""Adaptador LLM (Groq) e os 3 Especialistas de P2 (Triagem & Fila, Medicamentos, Segurança)."""

from __future__ import annotations

from sentinela.infrastructure.llm.groq_adapter import (
    ALLOWED_IMAGE_MIME_TYPES,
    DEFAULT_GROQ_GUARDRAIL_MODEL,
    DEFAULT_GROQ_MODEL,
    GroqChatModel,
    GroqClinicalAdapter,
    StructuredLlmPort,
)
from sentinela.infrastructure.llm.schemas_llm import (
    AlertaSegurancaSchema,
    AnaliseMedicamentosSchema,
    DecisaoTriagemFilaSchema,
    ExtracaoTriagemSchema,
    ParecerSegurancaSchema,
)
from sentinela.infrastructure.llm.specialists import (
    MedicamentosSpecialist,
    SegurancaParecerSpecialist,
    TriagemFilaSpecialist,
    calcular_posicao_fila_sugerida,
)
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    formatar_contexto_normativo_xml,
    isolar_estoque_farmacia_xml,
    isolar_extracao_triagem_xml,
    isolar_ficha_tecnica_xml,
    isolar_fila_mcp_xml,
    isolar_historico_paciente_xml,
    isolar_resultado_triagem_xml,
    sanitizar_texto_para_xml,
)

__all__ = [
    "ALLOWED_IMAGE_MIME_TYPES",
    "AlertaSegurancaSchema",
    "AnaliseMedicamentosSchema",
    "DEFAULT_GROQ_GUARDRAIL_MODEL",
    "DEFAULT_GROQ_MODEL",
    "DecisaoTriagemFilaSchema",
    "ExtracaoTriagemSchema",
    "GroqChatModel",
    "GroqClinicalAdapter",
    "MedicamentosSpecialist",
    "ParecerSegurancaSchema",
    "SegurancaParecerSpecialist",
    "StructuredLlmPort",
    "TriagemFilaSpecialist",
    "XML_SECURITY_SYSTEM_GUARDRAIL",
    "calcular_posicao_fila_sugerida",
    "formatar_contexto_normativo_xml",
    "isolar_estoque_farmacia_xml",
    "isolar_extracao_triagem_xml",
    "isolar_ficha_tecnica_xml",
    "isolar_fila_mcp_xml",
    "isolar_historico_paciente_xml",
    "isolar_resultado_triagem_xml",
    "sanitizar_texto_para_xml",
]
