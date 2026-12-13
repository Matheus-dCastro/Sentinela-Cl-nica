"""Estado compartilhado dos grafos LangGraph e contratos de pausa/retomada do HITL."""

from __future__ import annotations

import operator
from enum import StrEnum
from typing import Annotated, Literal, Required, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sentinela.domain.entities import (
    AlertaSegurancaClinica,
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ParecerApoioClinico,
    PropostaFila,
)
from sentinela.domain.value_objects import CorManchester, GravidadeAlerta, StatusHitl


class AcaoHitl(StrEnum):
    """Ações que o profissional pode tomar diante da proposta de fila."""

    APROVAR = "APROVAR"
    REORDENAR = "REORDENAR"
    REJEITAR = "REJEITAR"


_STATUS_POR_ACAO: dict[AcaoHitl, StatusHitl] = {
    AcaoHitl.APROVAR: StatusHitl.APROVADO,
    AcaoHitl.REORDENAR: StatusHitl.REORDENADO_MANUALMENTE,
    AcaoHitl.REJEITAR: StatusHitl.REJEITADO,
}


class DecisaoHitl(BaseModel):
    """Resposta do enfermeiro/médico usada para retomar o grafo pausado no `interrupt()`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    acao: AcaoHitl
    posicao_manual: int | None = Field(
        default=None,
        ge=1,
        description="Nova posição na fila (obrigatória somente quando acao=REORDENAR).",
    )
    responsavel: str = Field(min_length=1, description="Identificação do profissional.")
    observacao: str = ""

    @model_validator(mode="after")
    def _validar_posicao(self) -> DecisaoHitl:
        if self.acao == AcaoHitl.REORDENAR and self.posicao_manual is None:
            raise ValueError("REORDENAR exige posicao_manual.")
        if self.acao != AcaoHitl.REORDENAR and self.posicao_manual is not None:
            raise ValueError("posicao_manual só é aceita quando acao=REORDENAR.")
        return self

    @property
    def status_hitl(self) -> StatusHitl:
        return _STATUS_POR_ACAO[self.acao]


class AlertaHitl(BaseModel):
    """Alerta crítico resumido para exibição na tela de aprovação."""

    tipo: str
    gravidade: GravidadeAlerta
    titulo: str
    descricao: str
    conduta_recomendada: str = ""

    @classmethod
    def from_domain(cls, alerta: AlertaSegurancaClinica) -> AlertaHitl:
        return cls(
            tipo=alerta.tipo.value,
            gravidade=alerta.gravidade,
            titulo=alerta.titulo,
            descricao=alerta.descricao,
            conduta_recomendada=alerta.conduta_recomendada,
        )


class PropostaHitl(BaseModel):
    """Payload enviado no `interrupt()` para o profissional aprovar, reordenar ou rejeitar."""

    paciente_token: str
    cor_final: CorManchester
    tempo_alvo_minutos: int
    posicao_sugerida: int
    requer_atendimento_imediato: bool
    justificativa_ordenacao: str
    resumo_quadro_clinico: str
    alertas_criticos: list[AlertaHitl] = Field(default_factory=list)
    recomendacoes_conduta: list[str] = Field(default_factory=list)
    erro_validacao: str | None = Field(
        default=None,
        description="Preenchido quando a decisão anterior foi inválida e precisa ser reenviada.",
    )

    @classmethod
    def from_parecer(cls, parecer: ParecerApoioClinico) -> PropostaHitl:
        proposta = parecer.proposta_fila
        return cls(
            paciente_token=parecer.paciente_token,
            cor_final=parecer.cor_final,
            tempo_alvo_minutos=parecer.tempo_alvo_minutos,
            posicao_sugerida=proposta.posicao_sugerida,
            requer_atendimento_imediato=proposta.requer_atendimento_imediato,
            justificativa_ordenacao=proposta.justificativa_ordenacao,
            resumo_quadro_clinico=parecer.resumo_quadro_clinico,
            alertas_criticos=[AlertaHitl.from_domain(a) for a in parecer.alertas_criticos],
            recomendacoes_conduta=list(parecer.recomendacoes_conduta),
        )


class RegistroRoteamento(BaseModel):
    """Uma decisão do supervisor: para qual etapa seguir, quem decidiu e por quê."""

    model_config = ConfigDict(frozen=True)

    destino: str
    origem: Literal["regra", "llm"]
    motivo: str


class TriagemState(TypedDict, total=False):
    """Estado que percorre os nós do grafo, acumulando o resultado de cada etapa."""

    # Entrada (a ficha chega já anonimizada).
    ficha: Required[FichaTecnicaTriagem]
    image_bytes: bytes | None
    mime_type: str

    # Saídas dos especialistas.
    classificacao: ClassificacaoRiscoPreliminar
    seguranca: AvaliacaoSegurancaHistorico
    parecer: ParecerApoioClinico

    # Multiagente: histórico do paciente lido pelo supervisor e trilha das decisões de rota.
    historico: HistoricoPaciente
    roteamento: Annotated[list[RegistroRoteamento], operator.add]

    # Human-in-the-Loop.
    decisao_hitl: DecisaoHitl
    status_hitl: StatusHitl
    proposta_fila_final: PropostaFila | None
