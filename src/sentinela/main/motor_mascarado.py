"""Motor que mascara nome e CPF antes da IA e devolve os dados reais para a tela.

Envolve qualquer `MotorClinico` (simulado ou uma das três arquiteturas) sem que ele saiba:
a ficha, o histórico e a fila chegam com `[PACIENTE_1]`/`[CPF_1]` no lugar dos dados, e a
proposta ou análise volta com os nomes restaurados, para o profissional ler.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel

from sentinela.controllers.http.schemas import (
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
)
from sentinela.infrastructure.security import mascarar_entrada, restaurar_dados
from sentinela.main.motor_clinico import MotorClinico

M = TypeVar("M", bound=BaseModel)

_TOKEN = re.compile(r"\[(PACIENTE|CPF)_\d+\]")
# Campos que identificam registros; nunca são texto livre.
_INTOCAVEIS = frozenset({"paciente_token"})


class Mascara:
    """Mascara vários textos de um paciente com um só mapa token -> dado real.

    `mascarar_entrada` numera os tokens a cada chamada; aqui a numeração é única para
    todos os textos, para o mesmo nome virar sempre o mesmo token e a restauração
    ser exata.
    """

    def __init__(self, nomes: Sequence[str]) -> None:
        self._nomes = [n for n in nomes if n and n.strip()]
        self.mapa: dict[str, str] = {}

    def texto(self, texto: str) -> str:
        if not texto:
            return texto
        mascarado, local = mascarar_entrada(texto, self._nomes)
        return _TOKEN.sub(lambda m: self._token(m.group(1), local.get(m.group())), mascarado)

    def modelo(self, modelo: M) -> M:
        return type(modelo).model_validate(_mapear(modelo.model_dump(), self.texto))

    def restaurar(self, modelo: M) -> M:
        def restaurar(texto: str) -> str:
            return restaurar_dados(texto, self.mapa)

        return type(modelo).model_validate(_mapear(modelo.model_dump(), restaurar))

    def _token(self, tipo: str, original: str | None) -> str:
        if original is None:  # o texto já trazia algo com cara de token
            return f"[{tipo}]"
        for token, valor in self.mapa.items():
            if valor == original:
                return token
        novo = f"[{tipo}_{sum(t.startswith(f'[{tipo}_') for t in self.mapa) + 1}]"
        self.mapa[novo] = original
        return novo


def _mapear(valor: Any, funcao: Callable[[str], str]) -> Any:
    if isinstance(valor, str):
        return funcao(valor)
    if isinstance(valor, list):
        return [_mapear(v, funcao) for v in valor]
    if isinstance(valor, dict):
        return {k: v if k in _INTOCAVEIS else _mapear(v, funcao) for k, v in valor.items()}
    return valor


class MotorMascarado:
    """`MotorClinico` que protege nome e CPF; `nome_de` busca o nome pelo código."""

    def __init__(self, motor: MotorClinico, nome_de: Callable[[str], str]) -> None:
        self._motor = motor
        self._nome_de = nome_de

    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: list[ItemFilaOut]
    ) -> PropostaFilaOut:
        mascara = Mascara([self._nome_de(ficha.paciente_token)])
        proposta = self._motor.classificar(
            mascara.modelo(ficha), mascara.modelo(historico), self._fila(fila)
        )
        return mascara.restaurar(proposta)

    def analisar_prescricao(
        self,
        atendimento_id: int,
        medicamento: str,
        historico: HistoricoOut,
        estoque: list[EstoqueItemOut],
    ) -> AnalisePrescricaoOut:
        mascara = Mascara([self._nome_de(historico.paciente_token)])
        analise = self._motor.analisar_prescricao(
            atendimento_id, mascara.texto(medicamento), mascara.modelo(historico), estoque
        )
        return mascara.restaurar(analise)

    def _fila(self, fila: list[ItemFilaOut]) -> list[ItemFilaOut]:
        # Cada item é de outro paciente: mascara com o nome dele. A resposta não
        # fala dos outros pacientes, então esse mapa não precisa ser restaurado.
        return [Mascara([self._nome_de(item.paciente_token)]).modelo(item) for item in fila]
