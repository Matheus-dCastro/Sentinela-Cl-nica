"""Orquestrador e CLI de ingestão normativa (Markdown -> BAAI/bge-m3 -> pgvector / InMemory)."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from sentinela.application.ports.rag_ports import EmbeddingProviderPort
from sentinela.domain.value_objects.triagem import ColecaoNormativa
from sentinela.infrastructure.rag.chunking import carregar_chunks_normativos
from sentinela.infrastructure.rag.colab_client import (
    DeterministicHashEmbeddingAdapter,
    HttpColabEmbeddingAdapter,
)
from sentinela.infrastructure.rag.pgvector_repository import (
    InMemoryNormativeRagRepository,
    PgVectorNormativeRepository,
)
from sentinela.main.config import load_settings

NormativeWritableRepository = PgVectorNormativeRepository | InMemoryNormativeRagRepository


@dataclass(frozen=True, slots=True)
class IngestaoRagStats:
    """Estatísticas consolidadas de uma execução de ingestão da base normativa."""

    total_chunks: int
    chunks_manchester: int
    chunks_bulario: int
    arquivos_processados: tuple[str, ...]
    embedding_model: str
    recriado: bool


def executar_ingestao_normativa(
    repository: NormativeWritableRepository,
    embedding_provider: EmbeddingProviderPort,
    *,
    normas_dir: Path | None = None,
    recriar: bool = False,
    batch_size: int = 32,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
    embedding_model: str = "BAAI/bge-m3",
) -> IngestaoRagStats:
    """Executa o pipeline completo de chunking, vetorização em lotes e upsert vetorial."""
    if batch_size < 1:
        raise ValueError("batch_size deve ser maior ou igual a 1.")

    diretorio_alvo = normas_dir if normas_dir is not None else load_settings().normas_dir
    chunks = carregar_chunks_normativos(
        diretorio_alvo,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )

    repository.ensure_schema()
    if recriar:
        repository.clear_collection(None)

    for inicio in range(0, len(chunks), batch_size):
        lote_chunks = chunks[inicio : inicio + batch_size]
        lote_textos = [c.conteudo for c in lote_chunks]
        lote_vetores = embedding_provider.embed_documents(lote_textos)
        repository.upsert_chunks(
            lote_chunks,
            lote_vetores,
            embedding_model=embedding_model,
        )

    qtd_manchester = sum(
        1 for c in chunks if c.colecao == ColecaoNormativa.MANCHESTER
    )
    qtd_bulario = sum(
        1 for c in chunks if c.colecao == ColecaoNormativa.BULARIO_DIRETRIZES
    )
    arquivos = tuple(sorted({f"{c.colecao.value}/{c.arquivo}" for c in chunks}))

    return IngestaoRagStats(
        total_chunks=len(chunks),
        chunks_manchester=qtd_manchester,
        chunks_bulario=qtd_bulario,
        arquivos_processados=arquivos,
        embedding_model=embedding_model,
        recriado=recriar,
    )


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m sentinela.infrastructure.rag.ingest",
        description="Ingestão da base normativa (Manchester + Bulário) no PostgreSQL/pgvector.",
    )
    parser.add_argument(
        "--recriar",
        action="store_true",
        help="Limpa os registros anteriores antes de reindexar todos os chunks.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=32,
        help="Tamanho do lote enviado ao provedor de embeddings (padrão: 32).",
    )
    parser.add_argument(
        "--normas-dir",
        type=Path,
        default=None,
        help="Caminho opcional para o diretório data/normas.",
    )
    parser.add_argument(
        "--offline-hash",
        action="store_true",
        help="Usa DeterministicHashEmbeddingAdapter local em vez do Worker Colab.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada CLI (`python -m sentinela.infrastructure.rag.ingest --recriar`)."""
    args = _build_cli_parser().parse_args(argv)
    settings = load_settings()

    if args.offline_hash:
        embedder: EmbeddingProviderPort = DeterministicHashEmbeddingAdapter(
            dim=settings.rag_embedding_dim
        )
        modelo_nome = f"deterministic-hash-{settings.rag_embedding_dim}d"
    else:
        embedder = HttpColabEmbeddingAdapter.from_settings(
            settings,
            batch_size=args.batch_size,
        )
        modelo_nome = settings.rag_embedding_model

    repository = PgVectorNormativeRepository(
        dsn=settings.psycopg_dsn,
        embedding_provider=embedder,
        table_name=settings.rag_table_name,
        embedding_dim=settings.rag_embedding_dim,
    )

    try:
        stats = executar_ingestao_normativa(
            repository=repository,
            embedding_provider=embedder,
            normas_dir=args.normas_dir or settings.normas_dir,
            recriar=args.recriar,
            batch_size=args.batch_size,
            chunk_size=settings.rag_chunk_size,
            chunk_overlap=settings.rag_chunk_overlap,
            embedding_model=modelo_nome,
        )
    finally:
        if isinstance(embedder, HttpColabEmbeddingAdapter):
            embedder.close()

    print(json.dumps(asdict(stats), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
