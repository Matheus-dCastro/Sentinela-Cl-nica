"""Repositórios vetoriais normativos (PostgreSQL + pgvector e In-Memory para testes isolados).

Garante pré-filtragem estrita por coleção ('manchester' vs 'bulario_diretrizes') e por
escopo/tema antes do cálculo de similaridade de cosseno em vetores de 1024 dimensões.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Sequence
from typing import Any

import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.rows import dict_row

from sentinela.application.ports.rag_ports import (
    EmbeddingProviderPort,
    NormativeRagPort,
)
from sentinela.domain.entities.clinico import TrechoNormativo
from sentinela.domain.exceptions import (
    ConsultaRagInvalidaError,
    IndiceRagNaoInicializadoError,
)
from sentinela.domain.value_objects.triagem import (
    ColecaoNormativa,
    EscopoManchester,
    TemaBulario,
)
from sentinela.infrastructure.rag.chunking import DocumentoNormativoChunk

# Alias semântico compatível com contratos de validação clínica.
ValidacaoClinicaError = ConsultaRagInvalidaError

_SAFE_IDENTIFIER_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _normalizar_psycopg_dsn(dsn: str) -> str:
    """Normaliza DSN SQLAlchemy ('postgresql+psycopg://') para DSN nativo do psycopg v3."""
    limpo = (dsn or "").strip()
    if limpo.startswith("postgresql+psycopg://"):
        return "postgresql://" + limpo.removeprefix("postgresql+psycopg://")
    if limpo.startswith("postgres://"):
        return "postgresql://" + limpo.removeprefix("postgres://")
    return limpo


def _validar_parametros_busca(consulta: str, k: int) -> str:
    """Valida texto não vazio e k >= 1, lançando ConsultaRagInvalidaError caso inválido."""
    if not isinstance(consulta, str) or not consulta.strip():
        raise ConsultaRagInvalidaError(
            "A consulta normativa RAG não pode ser vazia ou conter apenas espaços."
        )
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        raise ConsultaRagInvalidaError(
            f"O parâmetro k deve ser um inteiro maior ou igual a 1 (recebido: {k!r})."
        )
    return consulta.strip()


def _resolver_escopos_manchester(
    escopo: EscopoManchester | str | None,
    *,
    incluir_geral: bool,
) -> list[str] | None:
    """Monta a lista estrita de escopos aceitos para filtragem do Protocolo de Manchester."""
    if escopo is None:
        return None
    escopo_enum = escopo if isinstance(escopo, EscopoManchester) else EscopoManchester(escopo)
    if incluir_geral and escopo_enum != EscopoManchester.GERAL:
        return [escopo_enum.value, EscopoManchester.GERAL.value]
    return [escopo_enum.value]


def _resolver_tema_bulario(tema: TemaBulario | str | None) -> str | None:
    """Normaliza o filtro opcional de tema da coleção Bulário & Diretrizes."""
    if tema is None:
        return None
    tema_enum = tema if isinstance(tema, TemaBulario) else TemaBulario(tema)
    return tema_enum.value


def _formatar_vetor_pgvector(vetor: Sequence[float]) -> str:
    """Serializa vetor numérico no formato textual literal aceito por `%s::vector`."""
    return "[" + ",".join(f"{float(v):.8f}" for v in vetor) + "]"


class PgVectorNormativeRepository(NormativeRagPort):
    """Repositório normativo apoiado em PostgreSQL + pgvector (psycopg v3)."""

    def __init__(
        self,
        dsn: str,
        embedding_provider: EmbeddingProviderPort,
        *,
        table_name: str = "rag_normative_chunks",
        embedding_dim: int = 1024,
        connection_factory: Callable[[], Any] | None = None,
    ) -> None:
        if not _SAFE_IDENTIFIER_RE.match(table_name):
            raise ValueError(f"Nome de tabela SQL inválido: {table_name!r}")
        if embedding_dim <= 0:
            raise ValueError("embedding_dim deve ser maior que zero.")
        self._dsn = _normalizar_psycopg_dsn(dsn)
        self._embedding_provider = embedding_provider
        self._table_name = table_name
        self._embedding_dim = embedding_dim
        self._connection_factory = connection_factory

    @property
    def table_name(self) -> str:
        return self._table_name

    def _connect(self, *, register_pgvector: bool = True) -> Any:
        if self._connection_factory is not None:
            conn = self._connection_factory()
        else:
            conn = psycopg.connect(self._dsn, row_factory=dict_row)
        if register_pgvector:
            try:
                register_vector(conn)
            except psycopg.Error:
                # Caso a extensão ainda esteja sendo inicializada em ensure_schema().
                conn.rollback()
        return conn

    def ensure_schema(self) -> None:
        """Cria extensão vector, tabela normativa e índices de forma idempotente."""
        tbl = sql.Identifier(self._table_name)
        idx_col_esc = sql.Identifier(f"idx_{self._table_name}_colecao_escopo")
        idx_arq = sql.Identifier(f"idx_{self._table_name}_arquivo")
        idx_meta = sql.Identifier(f"idx_{self._table_name}_metadata_gin")
        idx_hnsw = sql.Identifier(f"idx_{self._table_name}_embedding_hnsw")
        dim_literal = sql.SQL(str(int(self._embedding_dim)))

        with self._connect(register_pgvector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
            conn.commit()
            register_vector(conn)
            with conn.cursor() as cur:
                cur.execute(
                    sql.SQL(
                        """
                        CREATE TABLE IF NOT EXISTS {tbl} (
                            chunk_id TEXT PRIMARY KEY,
                            colecao TEXT NOT NULL CHECK (colecao IN ('manchester', 'bulario_diretrizes')),
                            arquivo TEXT NOT NULL,
                            escopo_ou_tema TEXT NOT NULL,
                            secao TEXT NOT NULL,
                            chunk_index INTEGER NOT NULL DEFAULT 0,
                            conteudo TEXT NOT NULL,
                            metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                            embedding vector({dim}) NOT NULL,
                            embedding_model TEXT NOT NULL DEFAULT 'BAAI/bge-m3',
                            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        """
                    ).format(tbl=tbl, dim=dim_literal)
                )
                cur.execute(
                    sql.SQL(
                        "CREATE INDEX IF NOT EXISTS {idx} ON {tbl} (colecao, escopo_ou_tema);"
                    ).format(idx=idx_col_esc, tbl=tbl)
                )
                cur.execute(
                    sql.SQL(
                        "CREATE INDEX IF NOT EXISTS {idx} ON {tbl} (arquivo);"
                    ).format(idx=idx_arq, tbl=tbl)
                )
                cur.execute(
                    sql.SQL(
                        "CREATE INDEX IF NOT EXISTS {idx} ON {tbl} USING GIN (metadata);"
                    ).format(idx=idx_meta, tbl=tbl)
                )
                cur.execute(
                    sql.SQL(
                        "CREATE INDEX IF NOT EXISTS {idx} ON {tbl} "
                        "USING hnsw (embedding vector_cosine_ops) "
                        "WITH (m = 16, ef_construction = 64);"
                    ).format(idx=idx_hnsw, tbl=tbl)
                )
            conn.commit()

    def upsert_chunks(
        self,
        chunks: Sequence[DocumentoNormativoChunk],
        embeddings: Sequence[Sequence[float]],
        embedding_model: str = "BAAI/bge-m3",
    ) -> int:
        """Insere ou atualiza chunks normativos e seus vetores 1024d de modo idempotente."""
        if len(chunks) != len(embeddings):
            raise ConsultaRagInvalidaError(
                f"Quantidade de chunks ({len(chunks)}) difere da quantidade de "
                f"embeddings ({len(embeddings)})."
            )
        if not chunks:
            return 0

        for idx, vec in enumerate(embeddings):
            if len(vec) != self._embedding_dim:
                raise ConsultaRagInvalidaError(
                    f"Vetor na posição {idx} possui dimensão {len(vec)}, "
                    f"esperado {self._embedding_dim}."
                )

        tbl = sql.Identifier(self._table_name)
        stmt = sql.SQL(
            """
            INSERT INTO {tbl} (
                chunk_id,
                colecao,
                arquivo,
                escopo_ou_tema,
                secao,
                chunk_index,
                conteudo,
                metadata,
                embedding,
                embedding_model,
                updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector, %s, NOW())
            ON CONFLICT (chunk_id) DO UPDATE SET
                colecao = EXCLUDED.colecao,
                arquivo = EXCLUDED.arquivo,
                escopo_ou_tema = EXCLUDED.escopo_ou_tema,
                secao = EXCLUDED.secao,
                chunk_index = EXCLUDED.chunk_index,
                conteudo = EXCLUDED.conteudo,
                metadata = EXCLUDED.metadata,
                embedding = EXCLUDED.embedding,
                embedding_model = EXCLUDED.embedding_model,
                updated_at = NOW();
            """
        ).format(tbl=tbl)

        rows = [
            (
                chunk.chunk_id,
                chunk.colecao.value,
                chunk.arquivo,
                chunk.escopo_ou_tema,
                chunk.secao,
                int(chunk.chunk_index),
                chunk.conteudo,
                json.dumps(chunk.metadata, ensure_ascii=False),
                _formatar_vetor_pgvector(vec),
                embedding_model,
            )
            for chunk, vec in zip(chunks, embeddings, strict=True)
        ]

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(stmt, rows)
            conn.commit()
        return len(rows)

    def clear_collection(self, colecao: ColecaoNormativa | None = None) -> int:
        """Remove todos os chunks (ou apenas os de uma coleção específica)."""
        tbl = sql.Identifier(self._table_name)
        with self._connect() as conn:
            with conn.cursor() as cur:
                if colecao is None:
                    cur.execute(sql.SQL("DELETE FROM {tbl};").format(tbl=tbl))
                else:
                    cur.execute(
                        sql.SQL("DELETE FROM {tbl} WHERE colecao = %s;").format(tbl=tbl),
                        (colecao.value,),
                    )
                removidos = int(cur.rowcount or 0)
            conn.commit()
        return removidos

    def count_chunks(self, colecao: ColecaoNormativa | None = None) -> int:
        """Conta a quantidade de chunks indexados (total ou filtrado por coleção)."""
        tbl = sql.Identifier(self._table_name)
        try:
            with self._connect(register_pgvector=False) as conn:
                with conn.cursor() as cur:
                    if colecao is None:
                        cur.execute(
                            sql.SQL("SELECT COUNT(*) AS total FROM {tbl};").format(tbl=tbl)
                        )
                    else:
                        cur.execute(
                            sql.SQL(
                                "SELECT COUNT(*) AS total FROM {tbl} WHERE colecao = %s;"
                            ).format(tbl=tbl),
                            (colecao.value,),
                        )
                    row = cur.fetchone()
                    if row is None:
                        return 0
                    if isinstance(row, dict):
                        return int(row["total"])
                    return int(row[0])
        except psycopg.errors.UndefinedTable:
            return 0

    def buscar_protocolo_manchester(
        self,
        consulta: str,
        escopo: EscopoManchester | None = None,
        k: int = 5,
        incluir_geral: bool = True,
    ) -> list[TrechoNormativo]:
        """Recupera fluxogramas/discriminadores estritamente da coleção 'manchester'."""
        consulta_limpa = _validar_parametros_busca(consulta, k)
        if self.count_chunks(ColecaoNormativa.MANCHESTER) <= 0:
            raise IndiceRagNaoInicializadoError(
                "A coleção 'manchester' ainda não possui chunks indexados no pgvector. "
                "Execute a ingestão normativa antes de consultar."
            )

        escopos_aceitos = _resolver_escopos_manchester(
            escopo, incluir_geral=incluir_geral
        )
        vetor_str = _formatar_vetor_pgvector(
            self._embedding_provider.embed_query(consulta_limpa)
        )
        tbl = sql.Identifier(self._table_name)

        if escopos_aceitos is None:
            query = sql.SQL(
                """
                SELECT
                    chunk_id,
                    conteudo,
                    colecao,
                    arquivo,
                    escopo_ou_tema,
                    secao,
                    (embedding <=> %s::vector) AS distancia
                FROM {tbl}
                WHERE colecao = 'manchester'
                ORDER BY embedding <=> %s::vector ASC
                LIMIT %s;
                """
            ).format(tbl=tbl)
            params: tuple[Any, ...] = (vetor_str, vetor_str, k)
        else:
            query = sql.SQL(
                """
                SELECT
                    chunk_id,
                    conteudo,
                    colecao,
                    arquivo,
                    escopo_ou_tema,
                    secao,
                    (embedding <=> %s::vector) AS distancia
                FROM {tbl}
                WHERE colecao = 'manchester'
                  AND escopo_ou_tema = ANY(%s)
                ORDER BY embedding <=> %s::vector ASC
                LIMIT %s;
                """
            ).format(tbl=tbl)
            params = (vetor_str, escopos_aceitos, vetor_str, k)

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                rows = cur.fetchall()

        return [self._row_to_trecho(row) for row in rows]

    def buscar_diretrizes_bulario(
        self,
        consulta: str,
        tema: TemaBulario | None = None,
        k: int = 5,
    ) -> list[TrechoNormativo]:
        """Recupera diretrizes farmacológicas estritamente da coleção 'bulario_diretrizes'."""
        consulta_limpa = _validar_parametros_busca(consulta, k)
        if self.count_chunks(ColecaoNormativa.BULARIO_DIRETRIZES) <= 0:
            raise IndiceRagNaoInicializadoError(
                "A coleção 'bulario_diretrizes' ainda não possui chunks indexados no pgvector. "
                "Execute a ingestão normativa antes de consultar."
            )

        tema_valor = _resolver_tema_bulario(tema)
        vetor_str = _formatar_vetor_pgvector(
            self._embedding_provider.embed_query(consulta_limpa)
        )
        tbl = sql.Identifier(self._table_name)

        if tema_valor is None:
            query = sql.SQL(
                """
                SELECT
                    chunk_id,
                    conteudo,
                    colecao,
                    arquivo,
                    escopo_ou_tema,
                    secao,
                    (embedding <=> %s::vector) AS distancia
                FROM {tbl}
                WHERE colecao = 'bulario_diretrizes'
                ORDER BY embedding <=> %s::vector ASC
                LIMIT %s;
                """
            ).format(tbl=tbl)
            params: tuple[Any, ...] = (vetor_str, vetor_str, k)
        else:
            query = sql.SQL(
                """
                SELECT
                    chunk_id,
                    conteudo,
                    colecao,
                    arquivo,
                    escopo_ou_tema,
                    secao,
                    (embedding <=> %s::vector) AS distancia
                FROM {tbl}
                WHERE colecao = 'bulario_diretrizes'
                  AND escopo_ou_tema = %s
                ORDER BY embedding <=> %s::vector ASC
                LIMIT %s;
                """
            ).format(tbl=tbl)
            params = (vetor_str, tema_valor, vetor_str, k)

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                rows = cur.fetchall()

        return [self._row_to_trecho(row) for row in rows]

    @staticmethod
    def _row_to_trecho(row: dict[str, Any]) -> TrechoNormativo:
        distancia = float(row["distancia"])
        score = float(1.0 - distancia)
        return TrechoNormativo(
            chunk_id=str(row["chunk_id"]),
            conteudo=str(row["conteudo"]),
            colecao=ColecaoNormativa(str(row["colecao"])),
            arquivo=str(row["arquivo"]),
            escopo_ou_tema=str(row["escopo_ou_tema"]),
            secao=str(row["secao"]),
            score=score,
        )


def _similaridade_cosseno(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Calcula similaridade de cosseno em Python puro."""
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(dot / (norm_a * norm_b))


class InMemoryNormativeRagRepository(NormativeRagPort):
    """Repositório vetorial normativo em memória para testes unitários 100% isolados."""

    def __init__(
        self,
        embedding_provider: EmbeddingProviderPort,
        *,
        embedding_dim: int = 1024,
    ) -> None:
        if embedding_dim <= 0:
            raise ValueError("embedding_dim deve ser maior que zero.")
        self._embedding_provider = embedding_provider
        self._embedding_dim = embedding_dim
        self._store: dict[str, tuple[DocumentoNormativoChunk, list[float], str]] = {}

    def ensure_schema(self) -> None:
        """No-op idempotente para compatibilidade de interface com PgVectorNormativeRepository."""
        return None

    def upsert_chunks(
        self,
        chunks: Sequence[DocumentoNormativoChunk],
        embeddings: Sequence[Sequence[float]],
        embedding_model: str = "BAAI/bge-m3",
    ) -> int:
        """Armazena chunks e vetores 1024d em memória com semântica de upsert por chunk_id."""
        if len(chunks) != len(embeddings):
            raise ConsultaRagInvalidaError(
                f"Quantidade de chunks ({len(chunks)}) difere da quantidade de "
                f"embeddings ({len(embeddings)})."
            )
        for idx, vec in enumerate(embeddings):
            if len(vec) != self._embedding_dim:
                raise ConsultaRagInvalidaError(
                    f"Dimensão inválida no vetor {idx}: esperado {self._embedding_dim}, "
                    f"recebido {len(vec)}."
                )

        for chunk, vec in zip(chunks, embeddings, strict=True):
            self._store[chunk.chunk_id] = (
                chunk,
                [float(v) for v in vec],
                embedding_model,
            )
        return len(chunks)

    def clear_collection(self, colecao: ColecaoNormativa | None = None) -> int:
        """Remove todos os registros ou apenas os da coleção informada."""
        if colecao is None:
            removidos = len(self._store)
            self._store.clear()
            return removidos

        chaves = [
            cid
            for cid, (chunk, _, _) in self._store.items()
            if chunk.colecao == colecao
        ]
        for cid in chaves:
            del self._store[cid]
        return len(chaves)

    def count_chunks(self, colecao: ColecaoNormativa | None = None) -> int:
        """Retorna a contagem total de chunks ou apenas da coleção informada."""
        if colecao is None:
            return len(self._store)
        return sum(
            1 for chunk, _, _ in self._store.values() if chunk.colecao == colecao
        )

    def buscar_protocolo_manchester(
        self,
        consulta: str,
        escopo: EscopoManchester | None = None,
        k: int = 5,
        incluir_geral: bool = True,
    ) -> list[TrechoNormativo]:
        """Busca vetorial em memória restrita à coleção 'manchester' e ao escopo."""
        consulta_limpa = _validar_parametros_busca(consulta, k)
        if self.count_chunks(ColecaoNormativa.MANCHESTER) <= 0:
            raise IndiceRagNaoInicializadoError(
                "A coleção 'manchester' não está inicializada no repositório em memória."
            )

        escopos_aceitos = _resolver_escopos_manchester(
            escopo, incluir_geral=incluir_geral
        )
        query_vec = self._embedding_provider.embed_query(consulta_limpa)

        candidatos: list[tuple[float, str, DocumentoNormativoChunk]] = []
        for chunk, chunk_vec, _ in self._store.values():
            if chunk.colecao != ColecaoNormativa.MANCHESTER:
                continue
            if escopos_aceitos is not None and chunk.escopo_ou_tema not in escopos_aceitos:
                continue
            score = _similaridade_cosseno(query_vec, chunk_vec)
            candidatos.append((score, chunk.chunk_id, chunk))

        candidatos.sort(key=lambda item: (-item[0], item[1]))
        return [
            chunk.to_trecho_normativo(score=score)
            for score, _, chunk in candidatos[:k]
        ]

    def buscar_diretrizes_bulario(
        self,
        consulta: str,
        tema: TemaBulario | None = None,
        k: int = 5,
    ) -> list[TrechoNormativo]:
        """Busca vetorial em memória restrita à coleção 'bulario_diretrizes' e ao tema."""
        consulta_limpa = _validar_parametros_busca(consulta, k)
        if self.count_chunks(ColecaoNormativa.BULARIO_DIRETRIZES) <= 0:
            raise IndiceRagNaoInicializadoError(
                "A coleção 'bulario_diretrizes' não está inicializada no repositório em memória."
            )

        tema_valor = _resolver_tema_bulario(tema)
        query_vec = self._embedding_provider.embed_query(consulta_limpa)

        candidatos: list[tuple[float, str, DocumentoNormativoChunk]] = []
        for chunk, chunk_vec, _ in self._store.values():
            if chunk.colecao != ColecaoNormativa.BULARIO_DIRETRIZES:
                continue
            if tema_valor is not None and chunk.escopo_ou_tema != tema_valor:
                continue
            score = _similaridade_cosseno(query_vec, chunk_vec)
            candidatos.append((score, chunk.chunk_id, chunk))

        candidatos.sort(key=lambda item: (-item[0], item[1]))
        return [
            chunk.to_trecho_normativo(score=score)
            for score, _, chunk in candidatos[:k]
        ]


def formatar_contexto_rag(trechos: list[TrechoNormativo]) -> str:
    """Formata citações normativas numeradas e auditáveis para injeção em prompts clínicos."""
    if not trechos:
        return ""

    blocos: list[str] = []
    for indice, trecho in enumerate(trechos, start=1):
        sufixo_score = (
            f" | Similaridade: {trecho.score:.3f}"
            if trecho.score is not None
            else ""
        )
        cabecalho = (
            f"[{indice}] Fonte: {trecho.arquivo} | Coleção: {trecho.colecao.value} | "
            f"Escopo/Tema: {trecho.escopo_ou_tema} | Seção: {trecho.secao}{sufixo_score}"
        )
        blocos.append(f"{cabecalho}\n{trecho.conteudo}")
    return "\n\n---\n\n".join(blocos)
