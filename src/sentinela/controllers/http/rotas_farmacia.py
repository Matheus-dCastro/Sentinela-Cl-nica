"""Rotas das fases 2 e 3: prescrição, reserva, administração e estoque."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from sentinela.controllers.http.schemas import (
    AdministracaoIn,
    AnalisePrescricaoIn,
    AnalisePrescricaoOut,
    AprovarReservaIn,
    ErroOut,
    EstoqueItemOut,
    PrescricaoIn,
    PrescricaoOut,
    PrescricaoPendenteOut,
    ReservaDetalheOut,
    ReservaOut,
    StatusReserva,
)
from sentinela.controllers.http.servico import Servico

router = APIRouter(tags=["farmácia"])

_ERROS = {404: {"model": ErroOut}, 409: {"model": ErroOut}, 422: {"model": ErroOut}}


@router.post(
    "/atendimentos/{atendimento_id}/prescricao/analise",
    response_model=AnalisePrescricaoOut,
    responses=_ERROS,
)
def analisar_prescricao(
    atendimento_id: int, dados: AnalisePrescricaoIn, servico: Servico
) -> AnalisePrescricaoOut:
    """Mostra alertas, estoque e a reserva proposta antes de o médico confirmar. Não grava."""
    return servico.analisar_prescricao(atendimento_id, dados)


@router.post(
    "/atendimentos/{atendimento_id}/prescricao",
    response_model=PrescricaoOut,
    status_code=201,
    responses=_ERROS,
)
def registrar_prescricao(
    atendimento_id: int, prescricao: PrescricaoIn, servico: Servico
) -> PrescricaoOut:
    """Grava a prescrição confirmada pelo médico. O paciente sai da fila."""
    return servico.registrar_prescricao(atendimento_id, prescricao)


@router.get("/prescricoes/sem-reserva", response_model=list[PrescricaoPendenteOut])
def prescricoes_sem_reserva(servico: Servico) -> list[PrescricaoPendenteOut]:
    """Prescrições que a farmácia ainda precisa tratar (aba do farmacêutico)."""
    return servico.prescricoes_sem_reserva()


@router.get(
    "/prescricoes/{prescricao_id}/analise",
    response_model=AnalisePrescricaoOut,
    responses=_ERROS,
)
def analisar_reserva(prescricao_id: int, servico: Servico) -> AnalisePrescricaoOut:
    """Alertas, substitutos e reserva proposta de uma prescrição aguardando a farmácia."""
    return servico.analisar_reserva(prescricao_id)


@router.get("/reservas", response_model=list[ReservaDetalheOut])
def listar_reservas(
    servico: Servico, status: StatusReserva = "reservada"
) -> list[ReservaDetalheOut]:
    """Reservas por status. O padrão, `reservada`, é o que aguarda administração."""
    return servico.listar_reservas(status)


@router.post(
    "/prescricoes/{prescricao_id}/reserva",
    response_model=ReservaOut,
    status_code=201,
    responses=_ERROS,
)
def aprovar_reserva(prescricao_id: int, dados: AprovarReservaIn, servico: Servico) -> ReservaOut:
    """Aprovação humana: cria a reserva. O estoque físico ainda não diminui."""
    return servico.aprovar_reserva(prescricao_id, dados)


@router.post(
    "/reservas/{reserva_id}/administracao",
    response_model=ReservaOut,
    responses=_ERROS,
)
def confirmar_administracao(
    reserva_id: int, dados: AdministracaoIn, servico: Servico
) -> ReservaOut:
    """Tomou: baixa o estoque. Não tomou (`tomou=false`): cancela a reserva."""
    return servico.confirmar_administracao(reserva_id, dados)


@router.get("/estoque", response_model=list[EstoqueItemOut], responses=_ERROS)
def listar_estoque(
    servico: Servico,
    principio_ativo: str | None = None,
    dias: Annotated[int, Query(ge=1, le=365)] = 30,
) -> list[EstoqueItemOut]:
    """Estoque e consumo por faixa etária, sem a previsão (que consulta a IA)."""
    return servico.listar_estoque(principio_ativo, dias)


@router.get("/estoque/previsao", response_model=list[EstoqueItemOut], responses=_ERROS)
def prever_estoque(servico: Servico) -> list[EstoqueItemOut]:
    """Estoque com a previsão do agente de medicamentos para quando cada item acaba."""
    return servico.prever_estoque()
