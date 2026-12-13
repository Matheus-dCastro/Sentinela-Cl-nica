"""Motor que repassa as chamadas para a arquitetura escolhida, trocável com a API no ar.

Guarda as arquiteturas montadas na subida (cada uma só guarda o RAG e o LLM; o grafo é
montado a cada chamada). A troca vale para as próximas chamadas e para todos os usuários:
uma análise que já começou termina na arquitetura em que começou.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sentinela.controllers.http.schemas import (
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
)
from sentinela.main.motor_clinico import MotorClinico


class MotorSelecionavel:
    """`MotorClinico` que delega à arquitetura atual, entre as montadas."""

    def __init__(self, motores: Mapping[str, MotorClinico], inicial: str) -> None:
        if inicial not in motores:
            raise ValueError(f"Motor inicial {inicial!r} não está entre {sorted(motores)}.")
        self._motores = dict(motores)
        self._atual = inicial

    @property
    def atual(self) -> str:
        return self._atual

    @property
    def opcoes(self) -> list[str]:
        return list(self._motores)

    def selecionar(self, nome: str) -> None:
        """Troca a arquitetura das próximas chamadas. `KeyError` se não foi montada."""
        if nome not in self._motores:
            raise KeyError(nome)
        self._atual = nome

    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: Sequence[ItemFilaOut]
    ) -> PropostaFilaOut:
        return self._motores[self._atual].classificar(ficha, historico, fila)

    def analisar_prescricao(
        self,
        atendimento_id: int,
        medicamento: str,
        historico: HistoricoOut,
        estoque: Sequence[EstoqueItemOut],
    ) -> AnalisePrescricaoOut:
        return self._motores[self._atual].analisar_prescricao(
            atendimento_id, medicamento, historico, estoque
        )
