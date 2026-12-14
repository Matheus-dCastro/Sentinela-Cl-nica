"""Contrato HTTP da API: corpos de entrada e saída das rotas.

Os modelos são independentes das entidades de domínio de propósito: o domínio ainda está
sendo ajustado ao escopo novo e a API não deve quebrar a cada ajuste. Os campos de histórico,
fila, estoque e reserva seguem as respostas do servidor MCP da P1 (`infrastructure/mcp`).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Cor = Literal["VERMELHO", "LARANJA", "AMARELO", "VERDE", "AZUL"]
TipoAlerta = Literal[
    "ALERGIA",
    "REACAO_CRUZADA",
    "INTERACAO_MEDICAMENTOSA",
    "CONTRAINDICACAO_COMORBIDADE",
    "GRUPO_RISCO",
    "SINAL_VITAL_CRITICO",
]
Gravidade = Literal["CRITICA", "ALTA", "MODERADA", "BAIXA"]
StatusTriagem = Literal["aguardando_aprovacao_fila", "fila_aprovada", "fila_rejeitada"]
StatusReserva = Literal["reservada", "administrada", "cancelada"]
StatusAlergias = Literal["nao_informado", "nega", "possui"]

# Código do paciente no banco (o mesmo padrão validado pelas ferramentas MCP).
TokenPaciente = Annotated[str, StringConstraints(pattern=r"^PAC-\d{4,}$")]


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# -------------------------------------------------------------------------- Pacientes
class PacienteIn(_Modelo):
    """Cadastro feito pelo profissional. Nome e CPF ficam só no banco e nunca vão à IA."""

    nome: str = Field(min_length=1, max_length=200)
    cpf: str | None = Field(default=None, max_length=20)
    data_nascimento: date | None = None
    sexo: Literal["F", "M"] | None = None


class PacienteOut(_Modelo):
    paciente_token: str


class PacienteResumoOut(_Modelo):
    paciente_token: str
    nome: str
    data_nascimento: date | None = None


# --------------------------------------------------------------------------- Triagem
class SinaisVitaisIn(_Modelo):
    pas_mmhg: int | None = Field(default=None, ge=0, le=300)
    pad_mmhg: int | None = Field(default=None, ge=0, le=200)
    fc_bpm: int | None = Field(default=None, ge=0, le=300)
    fr_irpm: int | None = Field(default=None, ge=0, le=100)
    temperatura_c: float | None = Field(default=None, ge=25, le=45)
    spo2_percent: float | None = Field(default=None, ge=0, le=100)
    glicemia_mg_dl: int | None = Field(default=None, ge=0, le=1500)
    glasgow: int | None = Field(default=None, ge=3, le=15)
    eva_dor: int | None = Field(default=None, ge=0, le=10)


class FichaIn(_Modelo):
    """Ficha de triagem preenchida pelo enfermeiro, para um paciente já cadastrado."""

    paciente_token: TokenPaciente
    queixa_principal: str = Field(min_length=1, max_length=2000)
    idade: int | None = Field(default=None, ge=0, le=130)
    sexo: Literal["F", "M"] | None = None
    gestante_ou_puerpera: bool = False
    semanas_gestacao: int | None = Field(default=None, ge=1, le=45)
    observacoes_enfermagem: str = Field(default="", max_length=2000)
    sinais_vitais: SinaisVitaisIn | None = None
    medicacoes_relatadas: list[str] = Field(default_factory=list)
    alergias_relatadas_triagem: list[str] = Field(default_factory=list)
    nega_alergias: bool = False
    comorbidades_relatadas: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _coerencia(self) -> FichaIn:
        if self.semanas_gestacao is not None and not self.gestante_ou_puerpera:
            raise ValueError("semanas_gestacao só vale com gestante_ou_puerpera=true.")
        if self.nega_alergias and self.alergias_relatadas_triagem:
            raise ValueError("nega_alergias não pode vir junto com alergias relatadas.")
        return self


class AlertaOut(_Modelo):
    tipo: TipoAlerta
    gravidade: Gravidade
    titulo: str
    descricao: str = ""
    medicamentos_envolvidos: list[str] = Field(default_factory=list)
    conduta_recomendada: str = ""


class PropostaFilaOut(_Modelo):
    paciente_token: str
    cor: Cor
    tempo_alvo_minutos: int
    posicao_sugerida: int
    paciente_vulneravel: bool
    vulnerabilidade: str = ""
    justificativa: str
    alertas: list[AlertaOut] = Field(default_factory=list)


class TriagemOut(_Modelo):
    triagem_id: str
    status: StatusTriagem
    proposta: PropostaFilaOut
    atendimento_id: int | None = None
    posicao_final: int | None = None


class DecisaoFilaIn(_Modelo):
    """Decisão do profissional sobre a proposta de fila (HITL)."""

    acao: Literal["APROVAR", "REORDENAR", "REJEITAR"]
    posicao_manual: int | None = Field(default=None, ge=1)
    responsavel: str = Field(min_length=1, max_length=120)
    observacao: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def _validar_posicao(self) -> DecisaoFilaIn:
        if self.acao == "REORDENAR" and self.posicao_manual is None:
            raise ValueError("REORDENAR exige posicao_manual.")
        if self.acao != "REORDENAR" and self.posicao_manual is not None:
            raise ValueError("posicao_manual só é aceita quando acao=REORDENAR.")
        return self


class ItemFilaOut(_Modelo):
    atendimento_id: int
    posicao: int
    paciente_token: str
    cor: Cor
    tempo_espera_minutos: int
    vulnerabilidade: str = ""


class HistoricoOut(_Modelo):
    paciente_token: str
    alergias_status: StatusAlergias = "nao_informado"
    alergias: list[str] = Field(default_factory=list)
    comorbidades: list[str] = Field(default_factory=list)
    medicacoes_em_uso: list[str] = Field(default_factory=list)
    atendimentos_previos: list[str] = Field(default_factory=list)
    gestante: bool = False
    idoso_ou_vulneravel: bool = False


# --------------------------------------------------------------- Prescrição e farmácia
class EstoqueItemOut(_Modelo):
    medicamento_id: int
    principio_ativo: str
    apresentacao: str
    quantidade_estoque: int
    reservado: int
    disponivel: int
    estoque_minimo: int
    abaixo_do_minimo: bool
    consumo_por_faixa: dict[str, int] = Field(default_factory=dict)
    media_diaria: float = 0.0
    dias_de_cobertura: float | None = None


class AnalisePrescricaoIn(_Modelo):
    """Medicamento que o médico pretende prescrever. A análise não grava nada."""

    paciente_token: TokenPaciente
    medicamento: str = Field(min_length=1, max_length=120)


class ReservaPropostaOut(_Modelo):
    medicamento_id: int
    medicamento: str
    quantidade: int
    motivo: str
    requer_aprovacao_humana: bool = True


class AnalisePrescricaoOut(_Modelo):
    atendimento_id: int
    medicamento_prescrito: str
    estoque_do_prescrito: EstoqueItemOut | None = None
    alertas: list[AlertaOut] = Field(default_factory=list)
    substitutos_sugeridos: list[str] = Field(default_factory=list)
    reserva_proposta: ReservaPropostaOut | None = None
    parecer: str = ""


class PrescricaoIn(_Modelo):
    """Prescrição confirmada pelo médico. Gravá-la tira o paciente da fila."""

    paciente_token: TokenPaciente
    medicamento: str = Field(min_length=1, max_length=120)
    posologia: str = Field(default="", max_length=500)
    prescrito_por: str = Field(min_length=1, max_length=120)
    indicacoes_medicas: str = Field(default="", max_length=2000)


class PrescricaoOut(_Modelo):
    prescricao_id: int
    atendimento_id: int
    medicamento: str
    medicamento_id: int | None = None


class PrescricaoPendenteOut(_Modelo):
    """Prescrição que a farmácia ainda não tratou."""

    prescricao_id: int
    atendimento_id: int
    paciente_token: str
    medicamento: str
    posologia: str = ""
    prescrito_por: str
    medicamento_id: int | None = None
    criado_em: datetime


class ReservaDetalheOut(_Modelo):
    reserva_id: int
    prescricao_id: int
    paciente_token: str
    medicamento_id: int
    medicamento: str
    apresentacao: str
    quantidade: int
    status: StatusReserva
    aprovado_por: str
    medicamento_prescrito: str
    posologia: str = ""
    criado_em: datetime


class AprovarReservaIn(_Modelo):
    """Aprovação humana da reserva. O medicamento pode diferir do prescrito (substituição)."""

    medicamento_id: int = Field(ge=1)
    quantidade: int = Field(default=1, ge=1, le=10000)
    aprovado_por: str = Field(min_length=1, max_length=120)


class AdministracaoIn(_Modelo):
    enfermeiro: str = Field(min_length=1, max_length=120)
    tomou: bool = True


class ReservaOut(_Modelo):
    reserva_id: int
    status: StatusReserva


class ErroOut(_Modelo):
    detalhe: str


# ------------------------------------------------------------- Arquitetura agêntica
class MotorOut(_Modelo):
    """Arquitetura que analisa as próximas triagens e prescrições, e as disponíveis."""

    atual: str
    opcoes: list[str]


class TrocaMotorIn(_Modelo):
    motor: str = Field(min_length=1, max_length=40)
