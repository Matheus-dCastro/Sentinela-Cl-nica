"""Testes unitários do pipeline RAG de P2 (chunking, Colab client, ingestão e pré-filtragem)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import httpx
import pytest

from sentinela.domain.exceptions import (
    ColabWorkerIndisponivelError,
    ConsultaRagInvalidaError,
    IndiceRagNaoInicializadoError,
)
from sentinela.domain.value_objects import (
    ColecaoNormativa,
    EscopoManchester,
    TemaBulario,
)
from sentinela.infrastructure.rag import (
    DeterministicHashEmbeddingAdapter,
    HttpColabEmbeddingAdapter,
    InMemoryNormativeRagRepository,
    carregar_chunks_normativos,
    executar_ingestao_normativa,
    formatar_contexto_rag,
    fragmentar_documento_markdown,
)
from sentinela.main.config import PROJECT_ROOT

NORMAS_DIR: Path = PROJECT_ROOT / "data" / "normas"


def test_chunking_carrega_normas_reais_com_prefixo_e_idempotencia() -> None:
    chunks_a = carregar_chunks_normativos(NORMAS_DIR)
    chunks_b = carregar_chunks_normativos(NORMAS_DIR)

    assert len(chunks_a) > 20
    assert [c.chunk_id for c in chunks_a] == [c.chunk_id for c in chunks_b]

    colecoes = {c.colecao for c in chunks_a}
    assert colecoes == {ColecaoNormativa.MANCHESTER, ColecaoNormativa.BULARIO_DIRETRIZES}

    for chunk in chunks_a:
        assert chunk.conteudo.startswith("[Coleção:")
        assert chunk.secao
        assert chunk.arquivo.endswith(".md")


def test_chunking_preserva_cabecalho_de_tabela_em_subchunks() -> None:
    linhas = "\n".join(
        f"| Medicamento {i} | Dose {i} mg | Observação longa para forçar quebra {i} |"
        for i in range(40)
    )
    md = (
        "# Tabela Teste\n\n## Antimicrobianos\n\n"
        f"| Fármaco | Dose | Obs |\n| --- | --- | --- |\n{linhas}\n"
    )

    chunks = fragmentar_documento_markdown(
        md,
        colecao=ColecaoNormativa.BULARIO_DIRETRIZES,
        arquivo="monografias_e_antimicrobianos_ubs_upa.md",
        chunk_size=350,
        chunk_overlap=80,
    )
    assert len(chunks) >= 2
    for chunk in chunks:
        assert "| Fármaco | Dose | Obs |" in chunk.conteudo
        assert "| --- | --- | --- |" in chunk.conteudo


def test_deterministic_hash_embedder_dimensao_e_norma_unitaria() -> None:
    embedder = DeterministicHashEmbeddingAdapter(dim=1024)
    vec = embedder.embed_query("dor torácica aguda SpO2 88%")
    assert len(vec) == 1024
    norma = math.sqrt(sum(v * v for v in vec))
    assert math.isclose(norma, 1.0, rel_tol=1e-6)

    with pytest.raises(ConsultaRagInvalidaError):
        embedder.embed_query("   ")


def test_http_colab_adapter_health_embed_e_autenticacao() -> None:
    headers_recebidos: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        headers_recebidos.append(request.headers.get("X-API-Key"))
        if request.headers.get("X-API-Key") != "segredo-p2":
            return httpx.Response(401, json={"detail": "unauthorized"})
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "model": "BAAI/bge-m3", "dim": 1024})
        if request.url.path == "/embed":
            body = json.loads(request.content.decode("utf-8"))
            qtd = len(body["texts"])
            return httpx.Response(
                200,
                json={
                    "embeddings": [[0.1] * 1024 for _ in range(qtd)],
                    "model": "BAAI/bge-m3",
                    "dim": 1024,
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = HttpColabEmbeddingAdapter(
        base_url="https://colab.exemplo.dev",
        api_key="segredo-p2",
        batch_size=2,
        client=client,
    )

    health = adapter.health_check()
    assert health["status"] == "ok"

    vetores = adapter.embed_documents(["texto 1", "texto 2", "texto 3"])
    assert len(vetores) == 3
    assert all(len(v) == 1024 for v in vetores)
    assert all(h == "segredo-p2" for h in headers_recebidos)

    adapter_invalido = HttpColabEmbeddingAdapter(
        base_url="https://colab.exemplo.dev",
        api_key="errada",
        client=client,
    )
    with pytest.raises(ColabWorkerIndisponivelError):
        adapter_invalido.health_check()


def test_ingestao_e_prefiltragem_estrita_no_repositorio_normativo() -> None:
    embedder = DeterministicHashEmbeddingAdapter(dim=1024)
    repo = InMemoryNormativeRagRepository(embedder, embedding_dim=1024)

    with pytest.raises(IndiceRagNaoInicializadoError):
        repo.buscar_protocolo_manchester("dor torácica")

    stats = executar_ingestao_normativa(
        repository=repo,
        embedding_provider=embedder,
        normas_dir=NORMAS_DIR,
        recriar=True,
        batch_size=64,
        embedding_model="deterministic-hash-1024d",
    )
    assert stats.total_chunks == stats.chunks_manchester + stats.chunks_bulario
    assert stats.chunks_manchester > 0
    assert stats.chunks_bulario > 0

    trechos_manchester = repo.buscar_protocolo_manchester(
        "gestante sangramento vaginal dor abdominal intensa",
        escopo=EscopoManchester.OBSTETRICIA,
        k=5,
        incluir_geral=True,
    )
    assert trechos_manchester
    assert all(t.colecao == ColecaoNormativa.MANCHESTER for t in trechos_manchester)
    assert all(
        t.escopo_ou_tema in (EscopoManchester.OBSTETRICIA.value, EscopoManchester.GERAL.value)
        for t in trechos_manchester
    )

    trechos_alergia = repo.buscar_diretrizes_bulario(
        "alergia penicilina amoxicilina reação cruzada",
        tema=TemaBulario.ALERGIAS_REACOES_CRUZADAS,
        k=4,
    )
    assert trechos_alergia
    assert all(t.colecao == ColecaoNormativa.BULARIO_DIRETRIZES for t in trechos_alergia)
    assert all(
        t.escopo_ou_tema == TemaBulario.ALERGIAS_REACOES_CRUZADAS.value
        for t in trechos_alergia
    )

    contexto = formatar_contexto_rag(trechos_alergia)
    assert "[1] Fonte:" in contexto
