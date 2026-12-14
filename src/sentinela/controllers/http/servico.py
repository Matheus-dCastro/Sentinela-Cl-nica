"""Porta que a camada HTTP usa para falar com o sistema (agentes, ferramentas MCP e banco).

A implementação é `sentinela.main.servico_clinico.ServicoClinico`, que combina um repositório
(banco real ou em memória) e um motor clínico (hoje simulado; depois, o grafo da P3).

O mascaramento de dados pessoais (P1) acontece antes do grafo. Nome e CPF só passam pelo
cadastro e pela busca de pacientes, nunca pelo motor.
"""

from __future__ import annotations

from typing import Annotated, Protocol

from fastapi import Depends, Request

from sentinela.controllers.http.schemas import (
    AdministracaoIn,
    AnalisePrescricaoIn,
    AnalisePrescricaoOut,
    AprovarReservaIn,
    DecisaoFilaIn,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    MotorOut,
    PacienteIn,
    PacienteOut,
    PacienteResumoOut,
    PrescricaoIn,
    PrescricaoOut,
    PrescricaoPendenteOut,
    ReservaDetalheOut,
    ReservaOut,
    TriagemOut,
    TrocaMotorIn,
)


class ErroDeNegocio(Exception):
    """Base dos erros que a API traduz para códigos HTTP."""


class NaoEncontrado(ErroDeNegocio):
    """O recurso pedido não existe (HTTP 404)."""


class EstadoInvalido(ErroDeNegocio):
    """A operação não é permitida no estado atual (HTTP 409)."""


class EntradaInvalida(ErroDeNegocio):
    """Os dados enviados não passam nas regras do sistema (HTTP 422)."""


class ServicoAtendimento(Protocol):
    """Operações das três fases: triagem, prescrição e administração."""

    def cadastrar_paciente(self, paciente: PacienteIn) -> PacienteOut: ...

    def buscar_pacientes(self, termo: str) -> list[PacienteResumoOut]: ...

    def obter_paciente(self, paciente_token: str) -> PacienteResumoOut: ...

    def iniciar_triagem(self, ficha: FichaIn) -> TriagemOut: ...

    def decidir_fila(self, triagem_id: str, decisao: DecisaoFilaIn) -> TriagemOut: ...

    def listar_fila(self) -> list[ItemFilaOut]: ...

    def historico_paciente(self, paciente_token: str) -> HistoricoOut: ...

    def analisar_prescricao(
        self, atendimento_id: int, dados: AnalisePrescricaoIn
    ) -> AnalisePrescricaoOut: ...

    def registrar_prescricao(
        self, atendimento_id: int, prescricao: PrescricaoIn
    ) -> PrescricaoOut: ...

    def prescricoes_sem_reserva(self) -> list[PrescricaoPendenteOut]: ...

    def aprovar_reserva(self, prescricao_id: int, dados: AprovarReservaIn) -> ReservaOut: ...

    def listar_reservas(self, status: str = "reservada") -> list[ReservaDetalheOut]: ...

    def confirmar_administracao(self, reserva_id: int, dados: AdministracaoIn) -> ReservaOut: ...

    def listar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[EstoqueItemOut]: ...

    def prever_estoque(self) -> list[EstoqueItemOut]: ...

    def motor_atual(self) -> MotorOut: ...

    def trocar_motor(self, dados: TrocaMotorIn) -> MotorOut: ...


def _obter_servico(request: Request) -> ServicoAtendimento:
    return request.app.state.servico  # type: ignore[no-any-return]


Servico = Annotated[ServicoAtendimento, Depends(_obter_servico)]
