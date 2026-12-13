"""Arquitetura agêntica em uso: consultar e trocar sem reiniciar a API."""

from __future__ import annotations

from fastapi import APIRouter

from sentinela.controllers.http.schemas import ErroOut, MotorOut, TrocaMotorIn
from sentinela.controllers.http.servico import Servico

router = APIRouter(tags=["motor"])


@router.get("/motor", response_model=MotorOut)
def motor_atual(servico: Servico) -> MotorOut:
    """Arquitetura atual e as que a API montou na subida."""
    return servico.motor_atual()


@router.put("/motor", response_model=MotorOut, responses={422: {"model": ErroOut}})
def trocar_motor(dados: TrocaMotorIn, servico: Servico) -> MotorOut:
    """Troca a arquitetura das próximas triagens e análises, para todos os usuários."""
    return servico.trocar_motor(dados)
