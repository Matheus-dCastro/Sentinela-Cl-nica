"""Formato das respostas das ferramentas MCP (vira o `structuredContent`)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class HistoricoResposta(BaseModel):
    paciente_token: str
    alergias_status: Literal["nao_informado", "nega", "possui"]
    alergias: list[str]
    comorbidades: list[str]
    medicacoes_em_uso: list[str]
    atendimentos_previos: list[str]
    gestante: bool
    idoso_ou_vulneravel: bool


class ItemEstoque(BaseModel):
    medicamento_id: int
    principio_ativo: str
    apresentacao: str
    quantidade_estoque: int
    disponivel: int
    estoque_minimo: int
    abaixo_do_minimo: bool
    consumo_por_faixa: dict[str, int]
    media_diaria: float
    dias_de_cobertura: float | None


class Prescricao(BaseModel):
    medicamento: str
    posologia: str = ""


class RegistroResposta(BaseModel):
    atendimento_id: int | None
    prescricao_ids: list[int]


class ItemFila(BaseModel):
    atendimento_id: int
    paciente_token: str
    cor: str
    posicao: int
    tempo_espera_minutos: int
    vulnerabilidade: str


class FilaResposta(BaseModel):
    fila: list[ItemFila]


class ReservaResposta(BaseModel):
    reserva_id: int
    status: Literal["reservada", "administrada", "cancelada"]


class EstoqueResposta(BaseModel):
    periodo_dias: int
    medicamentos: list[ItemEstoque]
