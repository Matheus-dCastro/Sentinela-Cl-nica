"""Monta a API HTTP com o repositório e o motor escolhidos.

Dois modos:
- simulado: repositório em memória + motor de regras mínimas. Não precisa de banco.
- real: Postgres da P1 (mesma configuração do servidor MCP) + motor simulado,
  até o grafo da P3 ficar pronto.

Executar (a partir da raiz, com o ambiente ativo):
    uvicorn sentinela.main.api_factory:criar_app_simulado --factory --reload
    uvicorn sentinela.main.api_factory:criar_app_real --factory
"""

from __future__ import annotations

from fastapi import FastAPI

from sentinela.controllers.http.app import criar_app
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.main.config import load_settings
from sentinela.main.motor_clinico import MotorClinico
from sentinela.main.motor_simulado import MotorSimulado
from sentinela.main.servico_clinico import Repositorio, ServicoClinico


def criar_servico(repositorio: Repositorio, motor: MotorClinico | None = None) -> ServicoClinico:
    return ServicoClinico(repositorio, motor or MotorSimulado())


def criar_app_simulado() -> FastAPI:
    """API com dados em memória, incluindo uma fila de demonstração."""
    repositorio = RepositorioEmMemoria(com_fila_demo=True)
    return criar_app(criar_servico(repositorio), modo="simulado")


def criar_app_real() -> FastAPI:
    """API sobre o Postgres da P1, com a conexão das configurações do projeto."""
    from sentinela.infrastructure.db.repository import RepositorioClinico

    repositorio = RepositorioClinico(load_settings().psycopg_dsn)
    return criar_app(criar_servico(repositorio), modo="real")
