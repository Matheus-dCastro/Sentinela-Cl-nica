"""Implementações falsas das Portas externas para testes offline (sem MCP, Gemini ou Colab)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel

from sentinela.domain.entities import (
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
)

T = TypeVar("T", bound=BaseModel)


@dataclass
class FakeClinicalMcp:
    """Substitui a leitura do servidor MCP (P1): histórico, fila e estoque em memória."""

    historicos: dict[str, HistoricoPaciente] = field(default_factory=dict)
    fila: list[ItemFilaAtendimento] = field(default_factory=list)
    estoque: list[ItemEstoqueMedicamento] = field(default_factory=list)

    def consultar_historico_paciente(self, paciente_token: str) -> HistoricoPaciente:
        return self.historicos.get(paciente_token, HistoricoPaciente(paciente_token=paciente_token))

    def listar_fila_atendimento(self) -> list[ItemFilaAtendimento]:
        return list(self.fila)

    def verificar_estoque_e_demanda(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[ItemEstoqueMedicamento]:
        if not principio_ativo:
            return list(self.estoque)
        chave = principio_ativo.casefold()
        return [i for i in self.estoque if i.principio_ativo.casefold() == chave]


@dataclass
class FakeStructuredLlm:
    """LLM falso: devolve uma resposta fixa por schema e registra as chamadas e os prompts."""

    respostas: dict[type[BaseModel], BaseModel] = field(default_factory=dict)
    chamadas: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)

    def generate_structured(
        self,
        system_instruction: str,
        prompt: str,
        schema_cls: type[T],
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> T:
        self.chamadas.append(schema_cls.__name__)
        self.prompts.append(prompt)
        try:
            resposta = self.respostas[schema_cls]
        except KeyError as exc:
            raise AssertionError(f"Sem resposta fake para {schema_cls.__name__}") from exc
        return schema_cls.model_validate(resposta.model_dump())
