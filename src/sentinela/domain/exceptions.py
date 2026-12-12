"""Exceções puras do domínio clínico e normativo (zero dependências externas)."""

from __future__ import annotations


class SentinelaDomainError(Exception):
    """Exceção base de domínio do Sentinela Clínica."""


class ValidacaoClinicaError(SentinelaDomainError, ValueError):
    """Lançada quando uma consulta RAG ou entrada clínica possui valor inválido/vazio."""


class IndiceRagNaoInicializadoError(SentinelaDomainError):
    """Lançada quando o repositório vetorial (pgvector) ainda não possui chunks indexados."""


class WorkerColabIndisponivelError(SentinelaDomainError):
    """Lançada quando o worker pesado no Google Colab está inacessível ou falha autenticação."""


class ExtracaoVisaoError(SentinelaDomainError):
    """Lançada quando a leitura multimodal (VLM/OCR) falha ou retorna payload inválido."""


class FerramentaMcpError(SentinelaDomainError):
    """Lançada quando uma consulta determinística ao servidor MCP falha."""


class ViolacaoHitlError(SentinelaDomainError):
    """Lançada se algum componente tentar gravar fila/agenda sem aprovação humana explícita."""


# Aliases de compatibilidade semântica
ConsultaRagInvalidaError = ValidacaoClinicaError
ColabWorkerIndisponivelError = WorkerColabIndisponivelError
ExtracaoVisaoClinicaError = ExtracaoVisaoError
