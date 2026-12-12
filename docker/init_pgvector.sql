-- =============================================================================
-- Sentinela Clínica — Inicialização PostgreSQL + pgvector (P2: Base Normativa RAG)
-- Modelo de Embedding: BAAI/bge-m3 (1024 dimensões, vetores L2-normalizados)
-- Compatível com container local pgvector/pgvector:pg17 e Neon / Supabase.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS rag_normative_chunks (
    chunk_id TEXT PRIMARY KEY,
    colecao TEXT NOT NULL CHECK (colecao IN ('manchester', 'bulario_diretrizes')),
    arquivo TEXT NOT NULL,
    escopo_ou_tema TEXT NOT NULL,
    secao TEXT NOT NULL DEFAULT '',
    chunk_index INTEGER NOT NULL DEFAULT 0,
    conteudo TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    embedding vector(1024) NOT NULL,
    embedding_model TEXT NOT NULL DEFAULT 'BAAI/bge-m3',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Índices B-Tree e GIN para pré-filtragem SQL determinística antes da busca vetorial
CREATE INDEX IF NOT EXISTS idx_rag_chunks_colecao_escopo
    ON rag_normative_chunks (colecao, escopo_ou_tema);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_arquivo
    ON rag_normative_chunks (arquivo);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_metadata_gin
    ON rag_normative_chunks USING GIN (metadata);

-- Índice HNSW de similaridade de cosseno para vetores 1024d (BAAI/bge-m3)
CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding_hnsw
    ON rag_normative_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
