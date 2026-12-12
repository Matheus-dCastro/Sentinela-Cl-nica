"""Adaptador Multimodal VLM/LLM oficial sobre `google-genai` (Interactions API).

Cumpre estritamente:
- Inicialização lazy de `genai.Client` (zero efeito colateral em tempo de importação);
- Modelo padrão `gemini-4-hydrogen` e bloqueio de modelos legados depreciados;
- Processamento de imagens estritamente em memória RAM (base64 UTF-8) + `store=False` (LGPD);
- Saída estruturada validada via Pydantic v2 JSON Schema.
"""

from __future__ import annotations

import base64
from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ValidationError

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

ALLOWED_IMAGE_MIME_TYPES: frozenset[str] = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
    }
)

_DEPRECATED_MODEL_PREFIXES: tuple[str, ...] = (
    "gemini-1.0",
    "gemini-1.5",
    "gemini-2.0",
    "gemini-2.5",
)

_VISION_EXTRACTION_SYSTEM_INSTRUCTION = (
    "Você é um especialista médico em leitura multimodal de documentos clínicos "
    "(receituários, laudos, exames e encaminhamentos de triagem hospitalar).\n"
    "Extraia com rigor técnico:\n"
    "- sintomas_identificados: sinais e sintomas objetivos relatados ou descritos no documento;\n"
    "- cids_identificados: códigos CID-10/CID-11 explicitamente visíveis (não invente códigos);\n"
    "- medicacoes_citadas: fármacos identificados (priorizando denominação genérica/DCB quando legível);\n"
    "- dosagens_citadas: concentrações, doses, frequência e via correspondentes;\n"
    "- texto_transcrito: transcrição fiel apenas do que estiver legível na imagem;\n"
    "- nivel_legibilidade: ALTA (totalmente legível), PARCIAL (trechos com rasura/caligrafia difícil), "
    "BAIXA (quase ilegível/borrada) ou AUSENTE (sem imagem anexada);\n"
    "- observacoes_visao: ressalvas sobre trechos ambíguos ou ilegíveis (NUNCA adivinhe doses borradas).\n\n"
    f"{XML_SECURITY_SYSTEM_GUARDRAIL}"
)


@runtime_checkable
class StructuredLlmPort(Protocol):
    """Porta de geração estruturada tipada (texto ou multimodal) consumida pelos Especialistas."""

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


class GeminiClinicalAdapter(ClinicalVisionPort, StructuredLlmPort):
    """Adaptador unificado VLM + LLM estruturado via Gemini Interactions API (`google-genai`)."""

    def __init__(
        self,
        api_key: str = "",
        model: str = "gemini-4-hydrogen",
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or "gemini-4-hydrogen"
        self._client = client

        modelo_lower = self._model.lower()
        if any(modelo_lower.startswith(prefix) for prefix in _DEPRECATED_MODEL_PREFIXES):
            raise ExtracaoVisaoError(
                f"Modelo '{self._model}' é depreciado e proibido. Utilize 'gemini-4-hydrogen'."
            )

    @property
    def model(self) -> str:
        """Nome do modelo Gemini configurado neste adaptador."""
        return self._model

    def _get_client(self) -> Any:
        """Instancia `genai.Client` sob demanda (lazy) validando `GOOGLE_API_KEY`."""
        if self._client is not None:
            return self._client

        if not self._api_key:
            raise ExtracaoVisaoError(
                "GOOGLE_API_KEY ausente ou vazia. Configure a chave da Gemini API no ambiente (.env) "
                "antes de acionar o GeminiClinicalAdapter."
            )

        try:
            from google import genai
        except ImportError as exc:
            raise ExtracaoVisaoError(
                "Pacote oficial 'google-genai' não está instalado no ambiente."
            ) from exc

        self._client = genai.Client(api_key=self._api_key)
        return self._client

    @staticmethod
    def _build_input_blocks(
        prompt: str,
        image_bytes: bytes | None,
        mime_type: str,
    ) -> str | list[dict[str, str]]:
        """Constrói o payload de entrada (texto puro ou blocos multimodais em RAM base64)."""
        texto_prompt = prompt.strip()
        if not texto_prompt:
            raise ExtracaoVisaoError("O prompt enviado ao modelo não pode ser vazio.")

        if image_bytes is None:
            return texto_prompt

        if len(image_bytes) == 0:
            raise ExtracaoVisaoError(
                "Bytes de imagem vazios recebidos; envie um buffer válido ou None."
            )

        mime_normalizado = mime_type.strip().lower()
        if mime_normalizado not in ALLOWED_IMAGE_MIME_TYPES:
            permitidos = ", ".join(sorted(ALLOWED_IMAGE_MIME_TYPES))
            raise ExtracaoVisaoError(
                f"MIME type '{mime_type}' inválido ou não permitido. Permitidos: {permitidos}."
            )

        # Codificação estritamente em memória RAM (conformidade LGPD: zero escrita em disco).
        b64_str = base64.b64encode(image_bytes).decode("utf-8")
        return [
            {"type": "text", "text": texto_prompt},
            {"type": "image", "data": b64_str, "mime_type": mime_normalizado},
        ]

    @staticmethod
    def _extract_output_text(interaction: Any) -> str:
        """Extrai o JSON textual retornado pela Interactions API de forma resiliente."""
        output_text = getattr(interaction, "output_text", None)
        if isinstance(output_text, str) and output_text.strip():
            return output_text.strip()

        outputs = getattr(interaction, "outputs", None)
        if isinstance(outputs, (list, tuple)):
            partes: list[str] = []
            for bloco in outputs:
                texto = (
                    bloco.get("text")
                    if isinstance(bloco, dict)
                    else getattr(bloco, "text", None)
                )
                if isinstance(texto, str) and texto.strip():
                    partes.append(texto.strip())
            if partes:
                return "\n".join(partes)

        raise ExtracaoVisaoError(
            "A resposta da Gemini Interactions API não retornou conteúdo textual estruturado."
        )

    def generate_structured(
        self,
        system_instruction: str,
        prompt: str,
        schema_cls: type[T],
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> T:
        """Chama `client.interactions.create(..., store=False)` e valida com Pydantic v2."""
        input_blocks = self._build_input_blocks(
            prompt=prompt,
            image_bytes=image_bytes,
            mime_type=mime_type,
        )
        client = self._get_client()

        try:
            interaction = client.interactions.create(
                model=self._model,
                system_instruction=system_instruction,
                input=input_blocks,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema_cls.model_json_schema(),
                },
                store=False,  # Privacidade LGPD: nao retem dados clinicos no servidor
            )
        except ExtracaoVisaoError:
            raise
        except Exception as exc:
            raise ExtracaoVisaoError(
                f"Falha na chamada à Gemini Interactions API (modelo={self._model}): {exc}"
            ) from exc

        raw_json = self._extract_output_text(interaction)
        try:
            return schema_cls.model_validate_json(raw_json)
        except ValidationError as exc:
            raise ExtracaoVisaoError(
                f"Payload JSON retornado pelo modelo não respeita {schema_cls.__name__}: {exc}"
            ) from exc

    def extrair_dados_documento(
        self,
        ficha_xml_isolada: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        ocr_hint: str | None = None,
    ) -> ResultadoExtracaoVisao:
        """Extrai sintomas, CIDs, medicações, dosagens e legibilidade com proteção XML."""
        bloco_ficha = garantir_bloco_ficha_isolada(ficha_xml_isolada)
        bloco_ocr = isolar_ocr_documento_xml(ocr_hint)
        status_imagem = "PRESENTE" if image_bytes is not None else "AUSENTE"

        prompt = (
            "Analise os dados clínicos isolados abaixo e, caso haja imagem anexada, "
            "extraia rigorosamente os elementos visuais legíveis do documento médico.\n"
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
