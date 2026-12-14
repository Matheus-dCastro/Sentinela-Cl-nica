"""Monta a API HTTP com o repositório e o motor escolhidos.

Dois modos:
- simulado: repositório em memória + motor de regras mínimas. Não precisa de banco nem
  de chave de LLM, por isso roda sem o guardrail.
- real: Postgres da P1 (mesma configuração do servidor MCP) + guardrail de entrada da P1
  + as 3 arquiteturas da P3 (com o RAG da P2 e o Groq), começando pela da variável
  MOTOR e trocáveis com a API no ar (`PUT /motor`). Com MOTOR=simulado, só o simulado.

Nos dois modos, o motor recebe os dados sem nome e CPF (ver `ServicoClinico`).

Executar (a partir da raiz, com o ambiente ativo):
    uvicorn sentinela.main.api_factory:criar_app_simulado --factory --reload
    uvicorn sentinela.main.api_factory:criar_app_real --factory
"""

from __future__ import annotations

from functools import partial

from fastapi import FastAPI

from sentinela.application.ports import NormativeRagPort
from sentinela.controllers.http.app import criar_app
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.config import SentinelaSettings, load_settings
from sentinela.main.motor_clinico import MotorClinico
from sentinela.main.motor_selecionavel import MotorSelecionavel
from sentinela.main.motor_simulado import MotorSimulado
from sentinela.main.servico_clinico import (
    PrevisorEstoque,
    Repositorio,
    ServicoClinico,
    VerificadorEntrada,
)


class ConfiguracaoIncompleta(RuntimeError):
    """O motor escolhido precisa de configurações que não estão no `.env`."""


def criar_servico(
    repositorio: Repositorio,
    motor: MotorClinico | None = None,
    verificador: VerificadorEntrada | None = None,
    previsor: PrevisorEstoque | None = None,
) -> ServicoClinico:
    motor = motor or MotorSelecionavel({"simulado": MotorSimulado()}, "simulado")
    return ServicoClinico(repositorio, motor, verificador, previsor)


def criar_motores(
    settings: SentinelaSettings, rag: NormativeRagPort | None = None
) -> MotorSelecionavel:
    """As 3 arquiteturas, começando pela da variável MOTOR. `rag` substitui o RAG real.

    Todas compartilham o mesmo RAG e o mesmo LLM. Falha na subida, e não na primeira
    triagem, quando falta configuração.
    """
    if settings.motor == "simulado":
        return MotorSelecionavel({"simulado": MotorSimulado()}, "simulado")

    faltando = [] if settings.groq_keys_list else ["GROQ_API_KEY"]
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

    from sentinela.infrastructure.llm.groq_adapter import GroqClinicalAdapter
    from sentinela.main.motor_agente_unico import MotorAgenteUnico, criar_modelo_groq
    from sentinela.main.motor_multiagente import MotorMultiagente
    from sentinela.main.motor_workflow_fixo import MotorWorkflowFixo

    llm = GroqClinicalAdapter(
        settings.groq_keys_list,
        settings.groq_model,
        fallback_models=settings.groq_fallback_models_list,
        timeout_seconds=settings.groq_timeout_seconds,
    )
    modelo = criar_modelo_groq(
        settings.groq_keys_list,
        settings.groq_model,
        fallback_models=settings.groq_fallback_models_list,
        timeout_seconds=settings.groq_timeout_seconds,
    )
    top_k = settings.rag_top_k
    motores: dict[str, MotorClinico] = {
        "workflow_fixo": MotorWorkflowFixo(rag, llm, top_k=top_k),
        "multiagente": MotorMultiagente(rag, llm, top_k=top_k),
        "agente_unico": MotorAgenteUnico(rag, modelo, top_k=top_k),
    }
    return MotorSelecionavel(motores, settings.motor)


def criar_previsor(settings: SentinelaSettings) -> PrevisorEstoque | None:
    """Previsão de estoque pelo agente de medicamentos. Só precisa da chave do Groq."""
    if not settings.groq_keys_list:
        return None

    from sentinela.infrastructure.llm import MedicamentosSpecialist
    from sentinela.infrastructure.llm.groq_adapter import GroqClinicalAdapter

    llm = GroqClinicalAdapter(
        settings.groq_keys_list,
        settings.groq_model,
        fallback_models=settings.groq_fallback_models_list,
        timeout_seconds=settings.groq_timeout_seconds,
    )
    return partial(MedicamentosSpecialist.prever_duracao_estoque, llm)


def criar_app_simulado() -> FastAPI:
    """API com dados em memória, incluindo uma fila de demonstração."""
    repositorio = RepositorioEmMemoria(com_fila_demo=True)
    return criar_app(criar_servico(repositorio), modo="simulado")


def criar_app_real() -> FastAPI:
    """API sobre o Postgres da P1, com as arquiteturas e a conexão das configurações."""
    from sentinela.infrastructure.db.repository import RepositorioClinico
    from sentinela.infrastructure.security import verificar_injecao

    settings = load_settings()
    motores = criar_motores(settings)
    repositorio = RepositorioClinico(settings.psycopg_dsn)
    servico = criar_servico(
        repositorio, motores, verificador=verificar_injecao, previsor=criar_previsor(settings)
    )
    return criar_app(servico, modo="real")
