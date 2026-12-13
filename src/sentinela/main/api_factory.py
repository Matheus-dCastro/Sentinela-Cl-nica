"""Monta a API HTTP com o repositório e o motor escolhidos.

Dois modos:
- simulado: repositório em memória + motor de regras mínimas. Não precisa de banco nem
  de chave de LLM, por isso roda sem o guardrail.
- real: Postgres da P1 (mesma configuração do servidor MCP) + guardrail de entrada da P1
  + o motor da variável MOTOR: uma das 3 arquiteturas da P3 (com o RAG da P2 e o Gemini)
  ou o simulado.

Nos dois modos, o motor recebe os dados sem nome e CPF (ver `ServicoClinico`).

Executar (a partir da raiz, com o ambiente ativo):
    uvicorn sentinela.main.api_factory:criar_app_simulado --factory --reload
    uvicorn sentinela.main.api_factory:criar_app_real --factory
"""

from __future__ import annotations

from fastapi import FastAPI

from sentinela.application.ports import NormativeRagPort
from sentinela.controllers.http.app import criar_app
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.config import SentinelaSettings, load_settings
from sentinela.main.motor_clinico import MotorClinico
from sentinela.main.motor_simulado import MotorSimulado
from sentinela.main.servico_clinico import Repositorio, ServicoClinico, VerificadorEntrada


class ConfiguracaoIncompleta(RuntimeError):
    """O motor escolhido precisa de configurações que não estão no `.env`."""


def criar_servico(
    repositorio: Repositorio,
    motor: MotorClinico | None = None,
    verificador: VerificadorEntrada | None = None,
) -> ServicoClinico:
    return ServicoClinico(repositorio, motor or MotorSimulado(), verificador)


def criar_motor(settings: SentinelaSettings, rag: NormativeRagPort | None = None) -> MotorClinico:
    """O motor da variável MOTOR. `rag` substitui o RAG real (pgvector + Colab).

    Falha na subida, e não na primeira triagem, quando falta configuração.
    """
    if settings.motor == "simulado":
        return MotorSimulado()

    faltando = [] if settings.google_api_key else ["GOOGLE_API_KEY"]
    if rag is None and not settings.colab_worker_url:
        faltando.append("COLAB_WORKER_URL")
    if faltando:
        raise ConfiguracaoIncompleta(
            f"MOTOR={settings.motor} precisa de {' e '.join(faltando)} no .env. "
            "Para subir sem IA, use MOTOR=simulado."
        )

    if rag is None:
        from sentinela.main.p2_factory import build_p2_components

        rag = build_p2_components(settings).rag

    if settings.motor == "agente_unico":
        from sentinela.main.motor_agente_unico import MotorAgenteUnico, criar_modelo_gemini

        modelo = criar_modelo_gemini(settings.google_api_key, settings.gemini_model)
        return MotorAgenteUnico(rag, modelo, top_k=settings.rag_top_k)

    from sentinela.infrastructure.llm.gemini_adapter import GeminiClinicalAdapter

    llm = GeminiClinicalAdapter(settings.google_api_key, settings.gemini_model)
    if settings.motor == "workflow_fixo":
        from sentinela.main.motor_workflow_fixo import MotorWorkflowFixo

        return MotorWorkflowFixo(rag, llm, top_k=settings.rag_top_k)

    from sentinela.main.motor_multiagente import MotorMultiagente

    return MotorMultiagente(rag, llm, top_k=settings.rag_top_k)


def criar_app_simulado() -> FastAPI:
    """API com dados em memória, incluindo uma fila de demonstração."""
    repositorio = RepositorioEmMemoria(com_fila_demo=True)
    return criar_app(criar_servico(repositorio), modo="simulado")


def criar_app_real() -> FastAPI:
    """API sobre o Postgres da P1, com o motor e a conexão das configurações do projeto."""
    from sentinela.infrastructure.db.repository import RepositorioClinico
    from sentinela.infrastructure.security import verificar_injecao

    settings = load_settings()
    motor = criar_motor(settings)
    repositorio = RepositorioClinico(settings.psycopg_dsn)
    servico = criar_servico(repositorio, motor, verificador=verificar_injecao)
    return criar_app(servico, modo=f"real ({settings.motor})")
