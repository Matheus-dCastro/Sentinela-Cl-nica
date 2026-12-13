"""Rotas da fase 1: pacientes, triagem, proposta de fila e decisão humana (HITL)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from sentinela.controllers.http.schemas import (
    DecisaoFilaIn,
    ErroOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PacienteIn,
    PacienteOut,
    PacienteResumoOut,
    TriagemOut,
)
from sentinela.controllers.http.servico import Servico

router = APIRouter(tags=["triagem"])

_ERROS = {404: {"model": ErroOut}, 409: {"model": ErroOut}, 422: {"model": ErroOut}}


@router.post("/pacientes", response_model=PacienteOut, status_code=201, responses=_ERROS)
def cadastrar_paciente(paciente: PacienteIn, servico: Servico) -> PacienteOut:
    """Cadastra o paciente (ou devolve o código se o CPF já existe). Só a tela vê nome e CPF."""
    return servico.cadastrar_paciente(paciente)


@router.get("/pacientes", response_model=list[PacienteResumoOut])
def buscar_pacientes(
    busca: Annotated[str, Query(min_length=1, max_length=100)], servico: Servico
) -> list[PacienteResumoOut]:
    """Procura por CPF ou parte do nome."""
    return servico.buscar_pacientes(busca)


@router.get("/pacientes/{paciente_token}", response_model=PacienteResumoOut, responses=_ERROS)
def obter_paciente(paciente_token: str, servico: Servico) -> PacienteResumoOut:
    """Nome do paciente a partir do código, para a tela mostrar a fila. Nunca vai para a IA."""
    return servico.obter_paciente(paciente_token)


@router.post("/triagens", response_model=TriagemOut, status_code=201, responses=_ERROS)
def iniciar_triagem(ficha: FichaIn, servico: Servico) -> TriagemOut:
    """Recebe a ficha e devolve a classificação e a posição sugerida. Não grava nada."""
    return servico.iniciar_triagem(ficha)


@router.post("/triagens/{triagem_id}/fila", response_model=TriagemOut, responses=_ERROS)
def decidir_fila(triagem_id: str, decisao: DecisaoFilaIn, servico: Servico) -> TriagemOut:
    """Aprova, reordena ou rejeita a proposta. Só aqui a triagem e a fila são gravadas."""
    return servico.decidir_fila(triagem_id, decisao)


@router.get("/fila", response_model=list[ItemFilaOut])
def listar_fila(servico: Servico) -> list[ItemFilaOut]:
    return servico.listar_fila()


@router.get("/pacientes/{paciente_token}/historico", response_model=HistoricoOut, responses=_ERROS)
def historico_paciente(paciente_token: str, servico: Servico) -> HistoricoOut:
    return servico.historico_paciente(paciente_token)
