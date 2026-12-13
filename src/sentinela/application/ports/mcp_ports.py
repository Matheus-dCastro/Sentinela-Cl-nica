"""Porta de leitura determinística das ferramentas MCP (implementadas por P1)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from sentinela.domain.entities import (
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
)


@runtime_checkable
class ClinicalMcpReadPort(Protocol):
    """Contrato somente-leitura consumido pelos Especialistas de P2.

    Nota arquitetural (PROPOSTA.md §4): os especialistas NUNCA executam escrita
    autônoma no histórico, na fila ou na farmácia; apenas leem o estado via MCP e
    preparam propostas sujeitas ao interrupt() de Human-in-the-Loop (HITL)
    orquestrado por P3.
    """

    def consultar_historico_paciente(self, paciente_token: str) -> HistoricoPaciente:
        """Busca alergias, comorbidades, medicações em uso e atendimentos prévios."""
        ...

    def listar_fila_atendimento(self) -> list[ItemFilaAtendimento]:
        """Lê o estado atual da fila de espera da unidade."""
        ...

    def verificar_estoque_e_demanda(
        self,
        principio_ativo: str | None = None,
        dias: int = 30,
    ) -> list[ItemEstoqueMedicamento]:
        """Consulta estoque disponível, consumo por faixa etária e dias de cobertura."""
        ...
