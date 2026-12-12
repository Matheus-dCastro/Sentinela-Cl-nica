"""Porta de Visão Computacional / Extração Multimodal (VLM) de documentos clínicos."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from sentinela.domain.entities import ResultadoExtracaoVisao


@runtime_checkable
class ClinicalVisionPort(Protocol):
    """Porta de leitura estruturada de ficha técnica + foto de laudo/receita."""

    def extrair_dados_documento(
        self,
        ficha_xml_isolada: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        ocr_hint: str | None = None,
    ) -> ResultadoExtracaoVisao:
        """Extrai sintomas, CIDs, medicações, dosagens e legibilidade com proteção XML."""
        ...
