"""Exportação das Entidades puras do domínio clínico e normativo."""

from sentinela.domain.entities.clinico import (
    AlertaSegurancaClinica,
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ItemFilaAtendimento,
    ParecerApoioClinico,
    PropostaAgendamento,
    PropostaFila,
    ResultadoExtracaoVisao,
    SlotAgendaMedica,
    TrechoNormativo,
)

__all__ = [
    "AlertaSegurancaClinica",
    "AvaliacaoSegurancaHistorico",
    "ClassificacaoRiscoPreliminar",
    "FichaTecnicaTriagem",
    "HistoricoPaciente",
    "ItemFilaAtendimento",
    "ParecerApoioClinico",
    "PropostaAgendamento",
    "PropostaFila",
    "ResultadoExtracaoVisao",
    "SlotAgendaMedica",
    "TrechoNormativo",
]
