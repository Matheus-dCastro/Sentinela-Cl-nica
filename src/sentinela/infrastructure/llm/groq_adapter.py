"""Adaptador LLM oficial via Groq API (OpenAI-compatible Chat Completions).

Cumpre estritamente:
- Inicialização lazy de `httpx.Client` (zero efeito colateral em tempo de importação);
- Suporte a múltiplas chaves Groq (`GROQ_API_KEY` / `GROQ_API_KEYS`) com rotação e
  fallback automático em erros de cota/rate-limit (429), autenticação (401/403) ou rede;
- Saída estruturada validada via Pydantic v2 JSON Schema (`json_schema` com fallback
  para `json_object`);
- `GroqChatModel` (`BaseChatModel` do LangChain) com `bind_tools` e `with_structured_output`
  para o Agente Único sem dependências externas extras.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Sequence
from typing import Any, Protocol, TypeVar, runtime_checkable

import httpx
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, Field, PrivateAttr, ValidationError

from sentinela.application.ports.vision_llm_ports import ClinicalVisionPort
from sentinela.domain.entities import ResultadoExtracaoVisao
from sentinela.domain.exceptions import ExtracaoVisaoError
from sentinela.infrastructure.llm.schemas_llm import ExtracaoVisaoSchema
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    garantir_bloco_ficha_isolada,
    isolar_ocr_documento_xml,
)

T = TypeVar("T", bound=BaseModel)

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_FALLBACK_MODELS: tuple[str, ...] = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b")
DEFAULT_GROQ_GUARDRAIL_MODEL = "openai/gpt-oss-20b"
_RETRY_SECONDS_RE = re.compile(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s)", re.IGNORECASE)

ALLOWED_IMAGE_MIME_TYPES: frozenset[str] = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
    }
)

_VISION_EXTRACTION_SYSTEM_INSTRUCTION = (
    "Você é um especialista médico em leitura de documentos clínicos "
    "(receituários, laudos, exames e encaminhamentos de triagem hospitalar).\n"
    "Extraia com rigor técnico:\n"
    "- sintomas_identificados: sinais e sintomas objetivos relatados ou descritos no documento;\n"
    "- cids_identificados: códigos CID-10/CID-11 explicitamente visíveis (não invente códigos);\n"
    "- medicacoes_citadas: fármacos identificados "
    "(priorizando denominação genérica/DCB quando legível);\n"
    "- dosagens_citadas: concentrações, doses, frequência e via correspondentes;\n"
    "- texto_transcrito: transcrição fiel apenas do que estiver legível na ficha/documento;\n"
    "- nivel_legibilidade: ALTA, PARCIAL, BAIXA ou AUSENTE (quando não houver imagem);\n"
    "- observacoes_visao: ressalvas sobre trechos ambíguos ou ausentes.\n\n"
    f"{XML_SECURITY_SYSTEM_GUARDRAIL}"
)


@runtime_checkable
class StructuredLlmPort(Protocol):
    """Porta de geração estruturada tipada consumida pelos Especialistas e Guardrail."""

    def generate_structured(
        self,
        system_instruction: str,
        prompt: str,
        schema_cls: type[T],
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> T:
        """Executa inferência estruturada validando o retorno contra `schema_cls`."""
        ...


def normalizar_chaves_groq(api_key: str | Sequence[str] = "") -> tuple[str, ...]:
    """Extrai chaves Groq únicas preservando a ordem a partir de string ou sequência."""
    bruto = [api_key] if isinstance(api_key, str) else list(api_key)
    vistos: dict[str, None] = {}
    for item in bruto:
        for parte in str(item).replace("\n", ",").split(","):
            limpa = parte.strip()
            if limpa:
                vistos.setdefault(limpa, None)
    return tuple(vistos.keys())


def _extrair_json_bruto(conteudo: str) -> str:
    texto = conteudo.strip()
    if texto.startswith("```"):
        linhas = texto.splitlines()
        if linhas and linhas[0].startswith("```"):
            linhas = linhas[1:]
        if linhas and linhas[-1].strip() == "```":
            linhas = linhas[:-1]
        texto = "\n".join(linhas).strip()
    return texto


class GroqClinicalAdapter(ClinicalVisionPort, StructuredLlmPort):
    """Adaptador LLM estruturado via Groq API com rotação automática entre múltiplas chaves."""

    def __init__(
        self,
        api_key: str | Sequence[str] = "",
        model: str = DEFAULT_GROQ_MODEL,
        *,
        fallback_models: Sequence[str] = DEFAULT_GROQ_FALLBACK_MODELS,
        timeout_seconds: float = 60.0,
        base_url: str = GROQ_CHAT_COMPLETIONS_URL,
        client: httpx.Client | None = None,
    ) -> None:
        self._keys = normalizar_chaves_groq(api_key)
        modelos_brutos = normalizar_chaves_groq([model, *fallback_models])
        self._models = modelos_brutos or (DEFAULT_GROQ_MODEL,)
        self._model = self._models[0]
        self._timeout_seconds = float(timeout_seconds)
        self._base_url = base_url.strip() or GROQ_CHAT_COMPLETIONS_URL
        self._client = client
        self._owns_client = client is None
        self._lock = threading.Lock()
        self._key_index = 0

    @property
    def model(self) -> str:
        """Nome do modelo Groq configurado neste adaptador."""
        return self._model

    @property
    def keys(self) -> tuple[str, ...]:
        """Chaves Groq configuradas para rotação/fallback."""
        return self._keys

    def _get_client(self) -> httpx.Client:
        if not self._keys:
            raise ExtracaoVisaoError(
                "GROQ_API_KEY ausente ou vazia. "
                "Configure ao menos uma chave Groq no ambiente (.env)."
            )
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout_seconds)
        return self._client

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def _ordem_chaves(self) -> list[tuple[int, str]]:
        with self._lock:
            inicio = self._key_index % len(self._keys)
        total = len(self._keys)
        return [
            ((inicio + offset) % total, self._keys[(inicio + offset) % total])
            for offset in range(total)
        ]

    def _avancar_chave(self, indice_falho: int) -> None:
        with self._lock:
            self._key_index = (indice_falho + 1) % len(self._keys)

    def post_chat_completion(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Envia payload para a Groq API com rotação de chaves e fallback entre modelos."""
        client = self._get_client()
        erros: list[str] = []
        menor_espera: float | None = None

        for tentativa in range(3):
            erros.clear()
            menor_espera = None
            for modelo_atual in self._models:
                payload_modelo = {**payload, "model": modelo_atual}
                for idx, chave in self._ordem_chaves():
                    try:
                        response = client.post(
                            self._base_url,
                            headers={
                                "Authorization": f"Bearer {chave}",
                                "Content-Type": "application/json",
                            },
                            json=payload_modelo,
                        )
                    except httpx.HTTPError as exc:
                        erros.append(f"{modelo_atual}/chave[{idx}] rede/timeout: {exc}")
                        self._avancar_chave(idx)
                        continue

                    if response.status_code == 200:
                        try:
                            data = response.json()
                        except ValueError as exc:
                            raise ExtracaoVisaoError(
                                f"Resposta JSON inválida da Groq API: {exc}"
                            ) from exc
                        if not isinstance(data, dict):
                            raise ExtracaoVisaoError("Payload inesperado retornado pela Groq API.")
                        return data

                    detalhe = response.text[:400]
                    if response.status_code == 429:
                        espera = self._extrair_espera_segundos(response, detalhe)
                        if espera is not None and (menor_espera is None or espera < menor_espera):
                            menor_espera = espera
                        erros.append(f"{modelo_atual}/chave[{idx}] HTTP 429: {detalhe}")
                        self._avancar_chave(idx)
                        continue

                    if response.status_code == 400 and "json_validate_failed" in detalhe:
                        erros.append(
                            f"{modelo_atual}/chave[{idx}] HTTP 400: {detalhe}"
                        )
                        break

                    if response.status_code in (401, 403) or response.status_code >= 500:
                        erros.append(
                            f"{modelo_atual}/chave[{idx}] HTTP {response.status_code}: {detalhe}"
                        )
                        self._avancar_chave(idx)
                        continue

                    raise ExtracaoVisaoError(
                        f"Groq API rejeitou a requisição (HTTP {response.status_code}, "
                        f"modelo={modelo_atual}): {detalhe}"
                    )

            if tentativa < 2 and menor_espera is not None and 0 < menor_espera <= 25.0:
                time.sleep(max(menor_espera, 1.0) + 0.5)
                continue
            break

        raise ExtracaoVisaoError(
            f"Todas as combinações ({len(self._models)} modelo(s) × {len(self._keys)} chave(s)) "
            f"Groq falharam: " + " | ".join(erros)
        )

    @staticmethod
    def _extrair_espera_segundos(response: httpx.Response, detalhe: str) -> float | None:
        headers = getattr(response, "headers", None) or {}
        retry_after = headers.get("retry-after")
        if retry_after:
            try:
                return float(retry_after)
            except ValueError:
                pass
        match = _RETRY_SECONDS_RE.search(detalhe)
        if not match:
            return None
        valor = float(match.group(1))
        return valor / 1000.0 if match.group(2).lower() == "ms" else valor

    def generate_structured(
        self,
        system_instruction: str,
        prompt: str,
        schema_cls: type[T],
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> T:
        """Executa inferência estruturada via Groq e valida contra `schema_cls`."""
        texto_prompt = prompt.strip()
        if not texto_prompt:
            raise ExtracaoVisaoError("O prompt enviado ao modelo não pode ser vazio.")
        if image_bytes is not None:
            if len(image_bytes) == 0:
                raise ExtracaoVisaoError("Bytes de imagem vazios recebidos.")
            mime_normalizado = mime_type.strip().lower()
            if mime_normalizado not in ALLOWED_IMAGE_MIME_TYPES:
                raise ExtracaoVisaoError(f"MIME type '{mime_type}' inválido ou não permitido.")

        texto_prompt = self._compactar_prompt_rag(texto_prompt, max_chars=6000)
        schema_dict = schema_cls.model_json_schema()
        mensagens = [
            {"role": "system", "content": system_instruction.strip()},
            {"role": "user", "content": texto_prompt},
        ]

        payload_schema: dict[str, Any] = {
            "model": self._model,
            "messages": mensagens,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_cls.__name__,
                    "schema": schema_dict,
                },
            },
        }

        try:
            data = self.post_chat_completion(payload_schema)
        except ExtracaoVisaoError as exc:
            msg_erro = str(exc)
            if "HTTP 413" in msg_erro:
                prompt_compacto = self._compactar_prompt_rag(texto_prompt, max_chars=4000)
                payload_schema["messages"] = [
                    {"role": "system", "content": system_instruction.strip()},
                    {"role": "user", "content": prompt_compacto},
                ]
                try:
                    data = self.post_chat_completion(payload_schema)
                except ExtracaoVisaoError as exc_retry:
                    if "HTTP 400" not in str(exc_retry):
                        raise
                    data = self._fallback_json_object(
                        system_instruction, prompt_compacto, schema_dict
                    )
            elif "HTTP 400" in msg_erro:
                data = self._fallback_json_object(
                    system_instruction, texto_prompt, schema_dict
                )
            else:
                raise

        raw_content = self._extrair_conteudo_mensagem(data)
        raw_json = _extrair_json_bruto(raw_content)
        try:
            return schema_cls.model_validate_json(raw_json)
        except ValidationError as exc:
            reparo_prompt = (
                f"{texto_prompt}\n\n"
                f"Corrija o JSON anterior para incluir todos os campos obrigatórios de "
                f"{schema_cls.__name__}. Erro de validação: {exc}\n"
                f"JSON anterior:\n{raw_json}"
            )
            data_reparo = self._fallback_json_object(
                system_instruction,
                self._compactar_prompt_rag(reparo_prompt, max_chars=6500),
                schema_dict,
            )
            raw_reparo = _extrair_json_bruto(self._extrair_conteudo_mensagem(data_reparo))
            try:
                return schema_cls.model_validate_json(raw_reparo)
            except ValidationError as exc_final:
                raise ExtracaoVisaoError(
                    f"Payload JSON retornado pelo Groq não respeita {schema_cls.__name__}: "
                    f"{exc_final}"
                ) from exc_final

    def _fallback_json_object(
        self,
        system_instruction: str,
        texto_prompt: str,
        schema_dict: dict[str, Any],
    ) -> dict[str, Any]:
        mensagens_fallback = [
            {
                "role": "system",
                "content": (
                    f"{system_instruction.strip()}\n\n"
                    "Responda EXCLUSIVAMENTE com um objeto JSON válido "
                    "(sem repetir a definição do schema, apenas os campos preenchidos) "
                    "conforme este JSON Schema:\n"
                    f"{json.dumps(schema_dict, ensure_ascii=False)}"
                ),
            },
            {"role": "user", "content": texto_prompt},
        ]
        return self.post_chat_completion(
            {
                "model": self._model,
                "messages": mensagens_fallback,
                "temperature": 0,
                "response_format": {"type": "json_object"},
            }
        )

    @staticmethod
    def _compactar_prompt_rag(prompt: str, *, max_chars: int = 6000) -> str:
        """Remove trechos RAG de menor prioridade mantendo a ficha e o topo do RAG intactos."""
        if len(prompt) <= max_chars:
            return prompt
        trecho_re = re.compile(
            r"\n?\s*<trecho_normativo\b[^>]*>.*?</trecho_normativo>", re.DOTALL
        )
        atual = prompt
        matches = list(trecho_re.finditer(atual))
        while len(atual) > max_chars and len(matches) > 1:
            ultimo = matches.pop()
            atual = atual[: ultimo.start()] + atual[ultimo.end() :]
        if len(atual) > max_chars and matches:
            excesso = len(atual) - max_chars
            unico = matches[0]
            corpo = atual[unico.start() : unico.end()]
            if len(corpo) > excesso + 200:
                fim_tag = corpo.rfind("</trecho_normativo>")
                if fim_tag != -1:
                    novo_corpo = (
                        corpo[: max(120, fim_tag - excesso - 4)] + "...\n  </trecho_normativo>"
                    )
                    atual = atual[: unico.start()] + novo_corpo + atual[unico.end() :]
        return atual

    @staticmethod
    def _extrair_conteudo_mensagem(data: dict[str, Any]) -> str:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ExtracaoVisaoError("Resposta da Groq API sem 'choices'.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ExtracaoVisaoError("Resposta da Groq API sem conteúdo textual.")
        return content

    def extrair_dados_documento(
        self,
        ficha_xml_isolada: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        ocr_hint: str | None = None,
    ) -> ResultadoExtracaoVisao:
        """Extrai sintomas, CIDs, medicações e dosagens com proteção XML."""
        bloco_ficha = garantir_bloco_ficha_isolada(ficha_xml_isolada)
        bloco_ocr = isolar_ocr_documento_xml(ocr_hint)
        status_imagem = "PRESENTE" if image_bytes is not None else "AUSENTE"

        prompt = (
            "Analise os dados clínicos isolados abaixo e extraia rigorosamente os elementos "
            "legíveis do documento/ficha.\n"
            f"Status da imagem anexada: {status_imagem}.\n"
            "Se não houver imagem anexada, defina nivel_legibilidade='AUSENTE' e extraia "
            "apenas os sintomas e medicações informados na ficha técnica.\n\n"
            f"{bloco_ficha}\n\n"
            f"{bloco_ocr}"
        )

        schema = self.generate_structured(
            system_instruction=_VISION_EXTRACTION_SYSTEM_INSTRUCTION,
            prompt=prompt,
            schema_cls=ExtracaoVisaoSchema,
            image_bytes=image_bytes,
            mime_type=mime_type,
        )
        return schema.to_domain()


def _mensagens_para_openai(messages: Sequence[BaseMessage]) -> list[dict[str, Any]]:
    """Converte mensagens LangChain para o formato Chat Completions da Groq API."""
    convertidas: list[dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            convertidas.append({"role": "system", "content": str(msg.content)})
        elif isinstance(msg, HumanMessage):
            convertidas.append({"role": "user", "content": str(msg.content)})
        elif isinstance(msg, AIMessage):
            item: dict[str, Any] = {"role": "assistant", "content": str(msg.content or "")}
            if msg.tool_calls:
                item["tool_calls"] = [
                    {
                        "id": str(tc.get("id") or f"call_{idx}"),
                        "type": "function",
                        "function": {
                            "name": str(tc["name"]),
                            "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                        },
                    }
                    for idx, tc in enumerate(msg.tool_calls)
                ]
            convertidas.append(item)
        elif isinstance(msg, ToolMessage):
            convertidas.append(
                {
                    "role": "tool",
                    "tool_call_id": str(msg.tool_call_id),
                    "content": str(msg.content),
                }
            )
        else:
            convertidas.append({"role": "user", "content": str(msg.content)})
    return convertidas


class GroqChatModel(BaseChatModel):
    """`BaseChatModel` LangChain sobre `GroqClinicalAdapter` com suporte a `bind_tools`."""

    model: str = Field(default=DEFAULT_GROQ_MODEL)
    fallback_models: tuple[str, ...] = Field(default=DEFAULT_GROQ_FALLBACK_MODELS)
    api_keys: tuple[str, ...] = Field(default_factory=tuple)
    temperature: float = Field(default=0.0)
    timeout_seconds: float = Field(default=60.0)
    bound_tools: list[dict[str, Any]] = Field(default_factory=list)
    tool_choice: Any = Field(default=None)

    _adapter: GroqClinicalAdapter | None = PrivateAttr(default=None)

    def _get_adapter(self) -> GroqClinicalAdapter:
        if self._adapter is None:
            self._adapter = GroqClinicalAdapter(
                self.api_keys,
                self.model,
                fallback_models=self.fallback_models,
                timeout_seconds=self.timeout_seconds,
            )
        return self._adapter

    @property
    def _llm_type(self) -> str:
        return "groq-chat-model"

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | BaseTool | Any],
        *,
        tool_choice: str | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> GroqChatModel:
        openai_tools = [convert_to_openai_tool(t) for t in tools]
        escolha: Any = tool_choice
        if isinstance(tool_choice, str) and tool_choice not in ("auto", "none", "required"):
            escolha = {"type": "function", "function": {"name": tool_choice}}
        return self.model_copy(
            update={"bound_tools": openai_tools, "tool_choice": escolha}
        )

    def with_structured_output(
        self,
        schema: type[T],
        **kwargs: Any,
    ) -> Runnable[Any, T]:
        adapter = self._get_adapter()

        def _invocar(entrada: Any) -> T:
            if isinstance(entrada, Sequence) and not isinstance(entrada, (str, bytes)):
                msgs = list(entrada)
            elif hasattr(entrada, "to_messages"):
                msgs = list(entrada.to_messages())
            else:
                msgs = [HumanMessage(content=str(entrada))]

            sistema = (
                "\n\n".join(
                    str(m.content)
                    for m in msgs
                    if isinstance(m, SystemMessage) and str(m.content).strip()
                )
                or "Retorne JSON estruturado válido."
            )
            prompt = "\n\n".join(
                str(m.content)
                for m in msgs
                if not isinstance(m, SystemMessage) and str(m.content).strip()
            )
            return adapter.generate_structured(sistema, prompt, schema)

        return RunnableLambda(_invocar)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": _mensagens_para_openai(messages),
            "temperature": self.temperature,
        }
        if stop:
            payload["stop"] = stop
        if self.bound_tools:
            payload["tools"] = self.bound_tools
            if self.tool_choice is not None:
                payload["tool_choice"] = self.tool_choice

        data = self._get_adapter().post_chat_completion(payload)
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ExtracaoVisaoError("Resposta da Groq API sem 'choices' no chat.")
        msg = choices[0].get("message") or {}
        conteudo = str(msg.get("content") or "")

        tool_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except ValueError:
                args = {}
            tool_calls.append(
                {
                    "name": str(fn.get("name") or ""),
                    "args": args,
                    "id": str(tc.get("id") or f"call_{idx}"),
                    "type": "tool_call",
                }
            )

        ai_msg = AIMessage(content=conteudo, tool_calls=tool_calls)
        return ChatResult(generations=[ChatGeneration(message=ai_msg)])
