"""Implementações falsas das Portas externas para testes offline (sem MCP, Gemini ou Colab)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field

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


class FakeChatComFerramentas(BaseChatModel):
    """Modelo de chat falso com chamada de ferramentas: devolve as mensagens na ordem dada.

    `respostas` alimenta o agente; `vereditos` alimenta `with_structured_output` (reflexão).
    Registra as mensagens recebidas e o `tool_choice` de cada chamada.
    """

    respostas: list[AIMessage] = Field(default_factory=list)
    vereditos: list[BaseModel] = Field(default_factory=list)
    recebidas: list[list[BaseMessage]] = Field(default_factory=list)
    escolhas: list[Any] = Field(default_factory=list)
    revisoes: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-chat-ferramentas"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recebidas.append(list(messages))
        if not self.respostas:
            raise AssertionError("Sem resposta fake para o agente.")
        return ChatResult(generations=[ChatGeneration(message=self.respostas.pop(0))])

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any
    ) -> Runnable[Any, BaseMessage]:
        def chamar(mensagens: list[BaseMessage]) -> BaseMessage:
            self.escolhas.append(tool_choice)
            return self.invoke(mensagens)

        return RunnableLambda(chamar)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Runnable[Any, Any]:
        def revisar(mensagens: list[BaseMessage]) -> Any:
            self.revisoes.append(list(mensagens))
            if not self.vereditos:
                raise AssertionError("Sem veredito fake para a reflexão.")
            return self.vereditos.pop(0)

        return RunnableLambda(revisar)
