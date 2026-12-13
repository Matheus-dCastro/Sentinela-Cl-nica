"""Fábrica do aplicativo FastAPI: registra as rotas e traduz erros de negócio em HTTP."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from sentinela.controllers.http import rotas_farmacia, rotas_motor, rotas_triagem
from sentinela.controllers.http.servico import (
    EntradaInvalida,
    EstadoInvalido,
    NaoEncontrado,
    ServicoAtendimento,
)


def criar_app(servico: ServicoAtendimento, *, modo: str = "real") -> FastAPI:
    """Monta a API sobre o serviço informado. `modo` aparece em /health ("simulado" ou "real")."""
    app = FastAPI(title="Sentinela Clínica", version="0.1.0")
    app.state.servico = servico

    app.include_router(rotas_triagem.router)
    app.include_router(rotas_farmacia.router)
    app.include_router(rotas_motor.router)

    @app.exception_handler(NaoEncontrado)
    async def _nao_encontrado(_: Request, erro: NaoEncontrado) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detalhe": str(erro)})

    @app.exception_handler(EstadoInvalido)
    async def _estado_invalido(_: Request, erro: EstadoInvalido) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detalhe": str(erro)})

    @app.exception_handler(EntradaInvalida)
    async def _entrada_invalida(_: Request, erro: EntradaInvalida) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detalhe": str(erro)})

    @app.get("/health", tags=["infra"])
    def health() -> dict[str, str]:
        return {"status": "ok", "modo": modo, "motor": servico.motor_atual().atual}

    return app
