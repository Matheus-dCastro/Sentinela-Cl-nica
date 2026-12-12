"""Adaptadores clientes para o Worker Stateless no Google Colab Pro e Fake Offline Determinístico.

Implementa:
- HttpColabEmbeddingAdapter (EmbeddingProviderPort via HTTPS + X-API-Key para BAAI/bge-m3 1024d)
- HttpColabVisionPreprocessAdapter (ColabVisionPreprocessPort via HTTPS + X-API-Key)
- DeterministicHashEmbeddingAdapter (EmbeddingProviderPort 1024d L2 puro Python para testes)
"""

from __future__ import annotations

import base64
import hashlib
import math
import re
import unicodedata
from typing import TYPE_CHECKING

import httpx

from sentinela.application.ports.rag_ports import (
    ColabVisionPreprocessPort,
    EmbeddingProviderPort,
)
from sentinela.domain.exceptions import (
    ColabWorkerIndisponivelError,
    ConsultaRagInvalidaError,
)

if TYPE_CHECKING:
    from sentinela.main.config import SentinelaSettings

# Aliases semânticos compatíveis com contratos externos e testes.
ValidacaoClinicaError = ConsultaRagInvalidaError
WorkerColabIndisponivelError = ColabWorkerIndisponivelError

_STOPWORDS_PT = frozenset(
    {
        "de",
        "da",
        "do",
        "das",
        "dos",
        "em",
        "na",
        "no",
        "nas",
        "nos",
        "para",
        "por",
        "com",
        "sem",
        "uma",
        "uns",
        "umas",
        "que",
        "como",
        "mais",
        "ou",
        "ao",
        "aos",
        "as",
        "os",
        "se",
        "colecao",
        "escopo",
        "tema",
        "arquivo",
        "secao",
    }
)


class HttpColabEmbeddingAdapter(EmbeddingProviderPort):
    """Cliente HTTP síncrono (lazy) para vetorização BAAI/bge-m3 no Worker Google Colab Pro."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        *,
        timeout_seconds: float = 90.0,
        expected_dim: int = 1024,
        batch_size: int = 32,
        client: httpx.Client | None = None,
    ) -> None:
        if expected_dim <= 0:
            raise ValueError("expected_dim deve ser positivo.")
        if batch_size <= 0:
            raise ValueError("batch_size deve ser maior ou igual a 1.")
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key = (api_key or "").strip()
        self._timeout_seconds = float(timeout_seconds)
        self._expected_dim = expected_dim
        self._batch_size = batch_size
        self._client = client
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls,
        settings: SentinelaSettings,
        *,
        batch_size: int = 32,
        client: httpx.Client | None = None,
    ) -> HttpColabEmbeddingAdapter:
        """Constrói o adaptador a partir de SentinelaSettings sem efeitos colaterais."""
        return cls(
            base_url=settings.colab_worker_url,
            api_key=settings.colab_api_key,
            timeout_seconds=settings.colab_timeout_seconds,
            expected_dim=settings.rag_embedding_dim,
            batch_size=batch_size,
            client=client,
        )

    def _get_client(self) -> httpx.Client:
        if not self._base_url:
            raise ColabWorkerIndisponivelError(
                "COLAB_WORKER_URL ausente. Inicie o notebook sentinela_colab_worker.ipynb "
                "na porta 8010 e configure a URL pública HTTPS no arquivo .env."
            )
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout_seconds)
        return self._client

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["X-API-Key"] = self._api_key
        return headers

    def close(self) -> None:
        """Fecha o httpx.Client interno caso tenha sido criado pelo próprio adaptador."""
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def health_check(self) -> dict[str, object]:
        """Consulta GET {base_url}/health validando autenticação e disponibilidade."""
        client = self._get_client()
        url = f"{self._base_url}/health"
        try:
            response = client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ColabWorkerIndisponivelError(
                f"Falha de rede/timeout ao contatar Worker Colab em {url}: {exc}"
            ) from exc

        self._validar_status_http(response, endpoint="/health")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ColabWorkerIndisponivelError(
                "Resposta JSON inválida recebida de GET /health no Worker Colab."
            ) from exc

        if not isinstance(payload, dict):
            raise ColabWorkerIndisponivelError(
                "Payload inesperado em GET /health do Worker Colab."
            )
        return payload

    def embed_query(self, text: str) -> list[float]:
        """Vetoriza uma consulta única em vetor 1024d normalizado."""
        if not isinstance(text, str) or not text.strip():
            raise ConsultaRagInvalidaError(
                "A consulta clínica para vetorização não pode ser vazia."
            )
        vetores = self._embed_batch([text.strip()])
        return vetores[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vetoriza documentos/chunks em lotes configuráveis (batch_size=32 por padrão)."""
        if not texts:
            return []

        textos_limpos: list[str] = []
        for idx, txt in enumerate(texts):
            if not isinstance(txt, str) or not txt.strip():
                raise ConsultaRagInvalidaError(
                    f"Texto vazio ou inválido encontrado na posição {idx} do lote de embeddings."
                )
            textos_limpos.append(txt.strip())

        todos_vetores: list[list[float]] = []
        for inicio in range(0, len(textos_limpos), self._batch_size):
            fatia = textos_limpos[inicio : inicio + self._batch_size]
            todos_vetores.extend(self._embed_batch(fatia))
        return todos_vetores

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        client = self._get_client()
        url = f"{self._base_url}/embed"
        try:
            response = client.post(
                url,
                headers=self._headers(),
                json={"texts": batch, "normalize": True},
            )
        except httpx.HTTPError as exc:
            raise ColabWorkerIndisponivelError(
                f"Erro de comunicação/timeout com POST {url}: {exc}"
            ) from exc

        self._validar_status_http(response, endpoint="/embed")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ColabWorkerIndisponivelError(
                "Resposta não-JSON retornada por POST /embed do Worker Colab."
            ) from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("embeddings"), list):
            raise ColabWorkerIndisponivelError(
                "Campo 'embeddings' ausente ou inválido na resposta do Worker Colab."
            )

        raw_embeddings = payload["embeddings"]
        if len(raw_embeddings) != len(batch):
            raise ColabWorkerIndisponivelError(
                f"Quantidade de vetores retornada ({len(raw_embeddings)}) difere "
                f"do lote enviado ({len(batch)})."
            )

        vetores: list[list[float]] = []
        for idx, vec in enumerate(raw_embeddings):
            if not isinstance(vec, list) or len(vec) != self._expected_dim:
                dim_obtida = len(vec) if isinstance(vec, list) else "inválida"
                raise ColabWorkerIndisponivelError(
                    f"Dimensão inválida no vetor {idx}: esperado {self._expected_dim}, "
                    f"recebido {dim_obtida}."
                )
            vetores.append([float(v) for v in vec])
        return vetores

    @staticmethod
    def _validar_status_http(response: httpx.Response, *, endpoint: str) -> None:
        status = response.status_code
        if status in (401, 403):
            raise ColabWorkerIndisponivelError(
                f"Falha de autenticação ({status}) em {endpoint} no Worker Colab. "
                "Verifique COLAB_API_KEY."
            )
        if status >= 500:
            raise ColabWorkerIndisponivelError(
                f"Erro interno ({status}) no Worker Colab em {endpoint}."
            )
        if status >= 400:
            raise ColabWorkerIndisponivelError(
                f"Requisição rejeitada ({status}) pelo Worker Colab em {endpoint}."
            )


class HttpColabVisionPreprocessAdapter(ColabVisionPreprocessPort):
    """Cliente HTTP síncrono (lazy) para pré-processamento visual e OCR auxiliar no Colab."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        *,
        timeout_seconds: float = 90.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key = (api_key or "").strip()
        self._timeout_seconds = float(timeout_seconds)
        self._client = client
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls,
        settings: SentinelaSettings,
        *,
        client: httpx.Client | None = None,
    ) -> HttpColabVisionPreprocessAdapter:
        """Constrói o adaptador de visão a partir de SentinelaSettings."""
        return cls(
            base_url=settings.colab_worker_url,
            api_key=settings.colab_api_key,
            timeout_seconds=settings.colab_timeout_seconds,
            client=client,
        )

    def _get_client(self) -> httpx.Client:
        if not self._base_url:
            raise ColabWorkerIndisponivelError(
                "COLAB_WORKER_URL ausente para pré-processamento visual no Worker Colab."
            )
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout_seconds)
        return self._client

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["X-API-Key"] = self._api_key
        return headers

    def close(self) -> None:
        """Fecha o httpx.Client interno se gerenciado por esta instância."""
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def preprocess_or_ocr(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
    ) -> dict[str, object]:
        """Envia imagem em base64 para POST /vision/preprocess no Worker Colab."""
        if not isinstance(image_bytes, (bytes, bytearray)) or len(image_bytes) == 0:
            raise ConsultaRagInvalidaError(
                "Os bytes da imagem clínica não podem ser vazios."
            )

        client = self._get_client()
        url = f"{self._base_url}/vision/preprocess"
        encoded_b64 = base64.b64encode(bytes(image_bytes)).decode("ascii")

        try:
            response = client.post(
                url,
                headers=self._headers(),
                json={
                    "image_base64": encoded_b64,
                    "mime_type": mime_type or "image/jpeg",
                },
            )
        except httpx.HTTPError as exc:
            raise ColabWorkerIndisponivelError(
                f"Falha de rede/timeout em POST {url}: {exc}"
            ) from exc

        HttpColabEmbeddingAdapter._validar_status_http(
            response, endpoint="/vision/preprocess"
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ColabWorkerIndisponivelError(
                "Resposta JSON inválida em POST /vision/preprocess do Worker Colab."
            ) from exc

        if not isinstance(payload, dict):
            raise ColabWorkerIndisponivelError(
                "Payload inválido retornado por POST /vision/preprocess."
            )
        return payload


class DeterministicHashEmbeddingAdapter(EmbeddingProviderPort):
    """Embedder lexical determinístico (tokens + character 3-grams) em 1024d L2-normalizado.

    Projetado para testes unitários 100% offline sem dependência de rede, PyTorch ou GPU.
    """

    def __init__(self, dim: int = 1024) -> None:
        if dim <= 0:
            raise ValueError("A dimensão do embedding deve ser positiva.")
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def health_check(self) -> dict[str, object]:
        """Retorna status determinístico offline."""
        return {
            "status": "ok",
            "model": f"deterministic-hash-{self._dim}d",
            "dim": self._dim,
            "device": "cpu",
            "offline": True,
        }

    def embed_query(self, text: str) -> list[float]:
        """Vetoriza consulta única usando feature hashing assinado + normalização L2."""
        if not isinstance(text, str) or not text.strip():
            raise ConsultaRagInvalidaError(
                "O texto da consulta para embedding não pode ser vazio."
            )
        return self._vetorizar_texto(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vetoriza lista de documentos de forma determinística."""
        if not texts:
            return []
        resultado: list[list[float]] = []
        for idx, txt in enumerate(texts):
            if not isinstance(txt, str) or not txt.strip():
                raise ConsultaRagInvalidaError(
                    f"Texto vazio na posição {idx} durante embed_documents."
                )
            resultado.append(self._vetorizar_texto(txt))
        return resultado

    def _vetorizar_texto(self, text: str) -> list[float]:
        # Ignora a linha de prefixo contextual padrão caso presente para focar no léxico clínico,
        # mas mantém os termos do cabeçalho com peso reduzido para desempate contextual.
        nfkd = unicodedata.normalize("NFKD", text)
        limpo = "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()

        vetor = [0.0] * self._dim
        tokens = re.findall(r"[a-z0-9]{2,}", limpo)
        tokens_relevantes = [t for t in tokens if t not in _STOPWORDS_PT] or tokens

        # 1. Unigramas de palavras relevantes (peso principal)
        for tok in tokens_relevantes:
            self._acumular_feature(vetor, f"tok:{tok}", peso=2.5)
            # 2. Character 3-grams internos (tolerância morfológica: ex. gestante/gestacao)
            padded = f"<{tok}>"
            if len(padded) >= 3:
                for i in range(len(padded) - 2):
                    trigram = padded[i : i + 3]
                    self._acumular_feature(vetor, f"g3:{trigram}", peso=0.45)

        # 3. Bigramas de palavras relevantes adjacentes
        for i in range(len(tokens_relevantes) - 1):
            bigrama = f"bi:{tokens_relevantes[i]}_{tokens_relevantes[i + 1]}"
            self._acumular_feature(vetor, bigrama, peso=1.5)

        norma = math.sqrt(sum(v * v for v in vetor))
        if norma > 0.0:
            return [v / norma for v in vetor]

        vetor[0] = 1.0
        return vetor

    def _acumular_feature(self, vetor: list[float], feature: str, *, peso: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        valor = int.from_bytes(digest, byteorder="little", signed=False)
        indice = valor % self._dim
        sinal = 1.0 if ((valor >> 32) & 1) == 0 else -1.0
        vetor[indice] += sinal * peso
