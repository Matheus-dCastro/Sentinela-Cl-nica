"""Porta do "cérebro clínico": o que a API pede à IA (grafo da P3) e ao motor de demonstração.

O motor só decide e sugere. Quem grava no banco é o `ServicoClinico`, depois da aprovação
humana. O motor nunca recebe nome nem CPF, só o código do paciente e dados clínicos.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from sentinela.controllers.http.schemas import (
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
)


class MotorClinico(Protocol):
    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: Sequence[ItemFilaOut]
    ) -> PropostaFilaOut:
        """Classifica o risco (Manchester) e sugere a posição na fila."""
        ...

    def analisar_prescricao(
        self,
        atendimento_id: int,
        medicamento: str,
        historico: HistoricoOut,
        estoque: Sequence[EstoqueItemOut],
    ) -> AnalisePrescricaoOut:
        """Cruza histórico e estoque; sugere alertas, substituto e reserva."""
        ...
