"""Objetos de valor (Value Objects) puros do domínio clínico (zero dependências externas)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CorManchester(StrEnum):
    """Classificação oficial de 5 cores do Sistema Manchester de Classificação de Risco."""

    VERMELHO = "VERMELHO"
    LARANJA = "LARANJA"
    AMARELO = "AMARELO"
    VERDE = "VERDE"
    AZUL = "AZUL"

    @property
    def prioridade_numerica(self) -> int:
        """Prioridade crescente de gravidade (1 = mais grave / imediato, 5 = não urgente)."""
        mapa = {
            CorManchester.VERMELHO: 1,
            CorManchester.LARANJA: 2,
            CorManchester.AMARELO: 3,
            CorManchester.VERDE: 4,
            CorManchester.AZUL: 5,
        }
        return mapa[self]

    def tempo_alvo_minutos(self, *, obstetricia: bool = False) -> int:
        """Retorna o tempo-alvo máximo em minutos (respeitando regra obstétrica)."""
        if obstetricia:
            mapa_obst = {
                CorManchester.VERMELHO: 0,
                CorManchester.LARANJA: 15,
                CorManchester.AMARELO: 30,
                CorManchester.VERDE: 120,
                CorManchester.AZUL: 240,
            }
            return mapa_obst[self]
        mapa_padrao = {
            CorManchester.VERMELHO: 0,
            CorManchester.LARANJA: 10,
            CorManchester.AMARELO: 60,
            CorManchester.VERDE: 120,
            CorManchester.AZUL: 240,
        }
        return mapa_padrao[self]


class ColecaoNormativa(StrEnum):
    """Coleções isoladas da base normativa RAG."""

    MANCHESTER = "manchester"
    BULARIO_DIRETRIZES = "bulario_diretrizes"


class EscopoManchester(StrEnum):
    """Escopo populacional dos fluxogramas do Protocolo de Manchester."""

    ADULTO = "adulto"
    PEDIATRIA = "pediatria"
    OBSTETRICIA = "obstetricia"
    GERAL = "geral"


class TemaBulario(StrEnum):
    """Temas clínicos da coleção de Bulário e Diretrizes."""

    INTERACOES = "interacoes"
    ALERGIAS_REACOES_CRUZADAS = "alergias_reacoes_cruzadas"
    CONTRAINDICACOES_GRUPOS_RISCO = "contraindicacoes_grupos_risco"
    MONOGRAFIAS_ANTIMICROBIANOS = "monografias_antimicrobianos"


class NivelLegibilidade(StrEnum):
    """Grau de legibilidade da foto de laudo, receita ou encaminhamento médico."""

    ALTA = "ALTA"
    PARCIAL = "PARCIAL"
    BAIXA = "BAIXA"
    AUSENTE = "AUSENTE"


class GravidadeAlerta(StrEnum):
    """Severidade de um alerta clínico emitido pelo Especialista de Segurança."""

    CRITICA = "CRITICA"
    ALTA = "ALTA"
    MODERADA = "MODERADA"
    BAIXA = "BAIXA"


class TipoAlertaClinico(StrEnum):
    """Categoria do alerta de segurança clínica."""

    ALERGIA = "ALERGIA"
    REACAO_CRUZADA = "REACAO_CRUZADA"
    INTERACAO_MEDICAMENTOSA = "INTERACAO_MEDICAMENTOSA"
    CONTRAINDICACAO_COMORBIDADE = "CONTRAINDICACAO_COMORBIDADE"
    GRUPO_RISCO = "GRUPO_RISCO"
    SINAL_VITAL_CRITICO = "SINAL_VITAL_CRITICO"


class StatusHitl(StrEnum):
    """Estado de aprovação humana obrigatória (Human-in-the-Loop)."""

    PENDENTE_APROVACAO = "PENDENTE_APROVACAO"
    APROVADO = "APROVADO"
    REORDENADO_MANUALMENTE = "REORDENADO_MANUALMENTE"
    REJEITADO = "REJEITADO"


@dataclass(frozen=True, slots=True)
class SinaisVitais:
    """Parâmetros objetivos aferidos na triagem de enfermagem."""

    pas_mmhg: int | None = None
    pad_mmhg: int | None = None
    fc_bpm: int | None = None
    fr_irpm: int | None = None
    temperatura_c: float | None = None
    spo2_percent: float | None = None
    glicemia_mg_dl: float | None = None
    glasgow: int | None = None
    eva_dor: int | None = None
