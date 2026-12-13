"""Implementações falsas das Portas externas para testes offline (sem MCP, Gemini ou Colab)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel

from sentinela.domain.entities import (
    HistoricoPaciente,
    ItemFilaAtendimento,
    ResultadoExtracaoVisao,
    SlotAgendaMedica,
)

T = TypeVar("T", bound=BaseModel)


@dataclass
class FakeClinicalMcp:
    """Substitui o servidor MCP (P1) com histórico e fila em memória. Agenda fora do escopo."""

    historicos: dict[str, HistoricoPaciente] = field(default_factory=dict)
    fila: list[ItemFilaAtendimento] = field(default_factory=list)

    def consultar_historico_paciente(self, paciente_token: str) -> HistoricoPaciente:
        return self.historicos.get(paciente_token, HistoricoPaciente(paciente_token=paciente_token))

    def consultar_agenda_medica(
        self, especialidade: str | None = None, urgencia: str | None = None
    ) -> list[SlotAgendaMedica]:
        return []

    def listar_fila_atendimento(self) -> list[ItemFilaAtendimento]:
        return list(self.fila)


@dataclass
class FakeStructuredLlm:
    """LLM/VLM falso: devolve uma resposta fixa por schema e registra as chamadas."""

    respostas: dict[type[BaseModel], BaseModel] = field(default_factory=dict)
    extracao_visao: ResultadoExtracaoVisao = field(default_factory=ResultadoExtracaoVisao)
    chamadas: list[str] = field(default_factory=list)

    def generate_structured(
        self,
        system_instruction: str,
        prompt: str,
        schema_cls: type[T],
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> T:
        self.chamadas.append(schema_cls.__name__)
        try:
            resposta = self.respostas[schema_cls]
        except KeyError as exc:
            raise AssertionError(f"Sem resposta fake para {schema_cls.__name__}") from exc
        return schema_cls.model_validate(resposta.model_dump())

    def extrair_dados_documento(
        self,
        ficha_xml_isolada: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        ocr_hint: str | None = None,
    ) -> ResultadoExtracaoVisao:
        self.chamadas.append("extrair_dados_documento")
        return self.extracao_visao
