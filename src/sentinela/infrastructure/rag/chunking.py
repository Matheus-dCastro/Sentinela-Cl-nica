"""Chunking estrutural em 2 estágios para documentos normativos Markdown (Manchester e Bulário).

Estágio 1: Divisão estrutural determinística por cabeçalhos Markdown (#, ##, ###, ####).
Estágio 2: Fallback consciente de tamanho (chunk_size=1200, chunk_overlap=180) que preserva
linhas inteiras e reinjeta automaticamente o cabeçalho de tabelas Markdown em sub-chunks.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sentinela.domain.entities.clinico import TrechoNormativo
from sentinela.domain.value_objects.triagem import (
    ColecaoNormativa,
    EscopoManchester,
    TemaBulario,
)

_HEADER_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:\-\|]*-[\s:\-\|]*\|\s*$")


@dataclass(frozen=True, slots=True)
class DocumentoNormativoChunk:
    """Representa um fragmento normativo enriquecido pronto para vetorização e persistência."""

    chunk_id: str
    colecao: ColecaoNormativa
    arquivo: str
    escopo_ou_tema: str
    secao: str
    chunk_index: int
    conteudo: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_trecho_normativo(self, score: float | None = None) -> TrechoNormativo:
        """Converte o chunk de infraestrutura para a entidade pura de domínio."""
        return TrechoNormativo(
            chunk_id=self.chunk_id,
            conteudo=self.conteudo,
            colecao=self.colecao,
            arquivo=self.arquivo,
            escopo_ou_tema=self.escopo_ou_tema,
            secao=self.secao,
            score=score,
        )


@dataclass(frozen=True, slots=True)
class _SecaoMarkdown:
    """Seção intermediária resultante do Estágio 1 (split estrutural por cabeçalhos)."""

    headers: dict[str, str]
    secao_path: str
    corpo: str


def _normalizar_ascii(texto: str) -> str:
    """Remove acentos e converte para minúsculas para inferência determinística de metadados."""
    nfkd = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return sem_acentos.lower()


def _remover_prefixo_numerico(stem: str) -> str:
    """Remove prefixos numéricos opcionais como '01_' ou '02-' do nome do arquivo."""
    return re.sub(r"^\d+[_\-]+", "", stem)


def inferir_escopo_manchester(arquivo: str, secao: str) -> EscopoManchester:
    """Infere o escopo populacional de um chunk da coleção Protocolo de Manchester."""
    stem_norm = _normalizar_ascii(_remover_prefixo_numerico(Path(arquivo).stem))
    secao_norm = _normalizar_ascii(secao)

    if "obstetricia" in stem_norm or "[obstetricia]" in secao_norm:
        return EscopoManchester.OBSTETRICIA
    if "[pediatria]" in secao_norm or "pediatria" in stem_norm:
        return EscopoManchester.PEDIATRIA
    if "[adulto]" in secao_norm or "adulto" in stem_norm:
        return EscopoManchester.ADULTO
    return EscopoManchester.GERAL


def inferir_tema_bulario(arquivo: str, secao: str = "") -> TemaBulario:
    """Infere o tema farmacológico/clínico de um chunk da coleção Bulário & Diretrizes."""
    stem_norm = _normalizar_ascii(_remover_prefixo_numerico(Path(arquivo).stem))
    alvo = f"{stem_norm} {_normalizar_ascii(secao)}"

    if "interacoes" in alvo or "interacao" in alvo:
        return TemaBulario.INTERACOES
    if "alergias" in alvo or "alergia" in alvo or "reacoes_cruzadas" in alvo:
        return TemaBulario.ALERGIAS_REACOES_CRUZADAS
    if "contraindicacoes" in alvo or "contraindicacao" in alvo or "grupos_risco" in alvo:
        return TemaBulario.CONTRAINDICACOES_GRUPOS_RISCO
    if "monografias" in alvo or "antimicrobianos" in alvo:
        return TemaBulario.MONOGRAFIAS_ANTIMICROBIANOS
    return TemaBulario.MONOGRAFIAS_ANTIMICROBIANOS


def _eh_linha_tabela(linha: str) -> bool:
    """Verifica se a linha pertence a uma tabela Markdown (inicia com pipe '|')."""
    stripped = linha.strip()
    return stripped.startswith("|") and stripped.count("|") >= 2


def _eh_separador_tabela(linha: str) -> bool:
    """Verifica se a linha é um separador de cabeçalho de tabela Markdown (| :--- | --- |)."""
    return bool(_TABLE_SEP_RE.match(linha))


def _split_estrutural_headers(markdown_text: str, default_secao: str) -> list[_SecaoMarkdown]:
    """Estágio 1: Divide o documento Markdown nos níveis #, ##, ### e ####."""
    linhas = markdown_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    headers_ativos: dict[str, str] = {}
    buffer_linhas: list[str] = []
    secoes: list[_SecaoMarkdown] = []
    em_bloco_codigo = False

    def _flush_secao() -> None:
        corpo = "\n".join(buffer_linhas).strip()
        buffer_linhas.clear()
        if not corpo:
            return
        ordem = [headers_ativos[k] for k in ("h1", "h2", "h3", "h4") if k in headers_ativos]
        secao_path = " > ".join(ordem) if ordem else default_secao
        secoes.append(
            _SecaoMarkdown(
                headers=dict(headers_ativos),
                secao_path=secao_path,
                corpo=corpo,
            )
        )

    for linha in linhas:
        if _FENCE_RE.match(linha):
            em_bloco_codigo = not em_bloco_codigo
            buffer_linhas.append(linha)
            continue

        if not em_bloco_codigo:
            match = _HEADER_RE.match(linha)
            if match:
                _flush_secao()
                nivel = len(match.group(1))
                titulo = match.group(2).strip().rstrip("#").strip()
                chave = f"h{nivel}"
                headers_ativos[chave] = titulo
                for sub_nivel in range(nivel + 1, 5):
                    headers_ativos.pop(f"h{sub_nivel}", None)
                continue

        buffer_linhas.append(linha)

    _flush_secao()
    return secoes


def _quebrar_linha_longa_nao_tabela(linha: str, chunk_size: int) -> list[str]:
    """Fallback apenas para parágrafos de prosa em linha única maiores que chunk_size."""
    if len(linha) <= chunk_size or _eh_linha_tabela(linha):
        return [linha]

    palavras = linha.split(" ")
    partes: list[str] = []
    atual: list[str] = []
    tam_atual = 0

    for palavra in palavras:
        acrescimo = len(palavra) + (1 if atual else 0)
        if atual and tam_atual + acrescimo > chunk_size:
            partes.append(" ".join(atual))
            atual = [palavra]
            tam_atual = len(palavra)
        else:
            atual.append(palavra)
            tam_atual += acrescimo

    if atual:
        partes.append(" ".join(atual))
    return partes


def _mapear_cabecalhos_tabela_por_linha(
    linhas: list[str],
) -> list[tuple[str, str] | None]:
    """Associa cada linha de dados de tabela ao seu par (cabecalho, separador) ativo."""
    associacoes: list[tuple[str, str] | None] = [None] * len(linhas)
    cabecalho_ativo: tuple[str, str] | None = None
    i = 0
    while i < len(linhas):
        linha = linhas[i]
        if (
            i + 1 < len(linhas)
            and _eh_linha_tabela(linha)
            and not _eh_separador_tabela(linha)
            and _eh_separador_tabela(linhas[i + 1])
        ):
            cabecalho_ativo = (linha.strip(), linhas[i + 1].strip())
            associacoes[i] = cabecalho_ativo
            associacoes[i + 1] = cabecalho_ativo
            i += 2
            continue

        if cabecalho_ativo is not None and _eh_linha_tabela(linha):
            associacoes[i] = cabecalho_ativo
        elif linha.strip() != "" and not _eh_linha_tabela(linha):
            cabecalho_ativo = None
        elif linha.strip() == "":
            cabecalho_ativo = None
        i += 1

    return associacoes


def _garantir_cabecalho_tabela(
    texto_chunk: str,
    cabecalho_fallback: tuple[str, str] | None,
) -> str:
    """Garante que sub-chunks com linhas de tabela órfãs recebam cabeçalho + separador."""
    if cabecalho_fallback is None:
        return texto_chunk

    linhas = texto_chunk.split("\n")
    tem_linha_tabela = any(_eh_linha_tabela(ln) for ln in linhas)
    if not tem_linha_tabela:
        return texto_chunk

    # Verifica se a primeira tabela encontrada no sub-chunk já possui separador de cabeçalho.
    idx_primeira_tabela = next(i for i, ln in enumerate(linhas) if _eh_linha_tabela(ln))
    PossuiCabecalho = (
        idx_primeira_tabela + 1 < len(linhas)
        and _eh_separador_tabela(linhas[idx_primeira_tabela + 1])
    )
    if PossuiCabecalho:
        return texto_chunk

    header_line, sep_line = cabecalho_fallback
    novas_linhas = (
        linhas[:idx_primeira_tabela]
        + [header_line, sep_line]
        + linhas[idx_primeira_tabela:]
    )
    return "\n".join(novas_linhas)


def _split_secao_com_preservacao_tabela(
    corpo: str,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
) -> list[str]:
    """Estágio 2: Divide seções extensas por \\n\\n e \\n preservando linhas e tabelas."""
    if chunk_size <= 0:
        raise ValueError("chunk_size deve ser maior que zero.")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap deve satisfazer 0 <= chunk_overlap < chunk_size.")

    if len(corpo) <= chunk_size:
        return [corpo]

    linhas_brutas = corpo.split("\n")
    linhas: list[str] = []
    for ln in linhas_brutas:
        linhas.extend(_quebrar_linha_longa_nao_tabela(ln, chunk_size))

    mapa_tabelas = _mapear_cabecalhos_tabela_por_linha(linhas)

    sub_chunks: list[str] = []
    atuais: list[tuple[str, tuple[str, str] | None]] = []
    tam_atual = 0

    def _calcular_tamanho(itens: list[tuple[str, tuple[str, str] | None]]) -> int:
        if not itens:
            return 0
        return sum(len(x[0]) for x in itens) + (len(itens) - 1)

    for idx, linha in enumerate(linhas):
        cab_tabela = mapa_tabelas[idx]
        acrescimo = len(linha) + (1 if atuais else 0)

        # Prefere quebrar em fronteira de parágrafo (\n\n) quando já passou de 75% do chunk_size
        # e o próximo bloco faria estourar em breve, ou sempre que ultrapassar chunk_size.
        if atuais and tam_atual + acrescimo > chunk_size:
            # Remove linhas vazias nas pontas antes de fechar o sub-chunk.
            texto_fechado = "\n".join(item[0] for item in atuais).strip()
            primeiro_cab = next((item[1] for item in atuais if item[1] is not None), None)
            if texto_fechado:
                sub_chunks.append(_garantir_cabecalho_tabela(texto_fechado, primeiro_cab))

            # Calcula overlap por linhas inteiras (nunca corta linha de tabela ao meio).
            overlap_itens: list[tuple[str, tuple[str, str] | None]] = []
            if chunk_overlap > 0:
                acc = 0
                for prev_linha, prev_cab in reversed(atuais):
                    if not prev_linha.strip():
                        if not overlap_itens:
                            continue
                    # Evita carregar linha de cabeçalho/separador pura duplicada no overlap.
                    if prev_cab is not None and prev_linha.strip() in prev_cab:
                        continue
                    # Só carrega overlap de tabela se a próxima linha continuar na mesma tabela.
                    if prev_cab is not None and prev_cab != cab_tabela:
                        break
                    custo = len(prev_linha) + (1 if overlap_itens else 0)
                    if acc + custo > chunk_overlap:
                        break
                    overlap_itens.append((prev_linha, prev_cab))
                    acc += custo
                overlap_itens.reverse()

            atuais = []
            # Se estamos continuando uma tabela, semeia o cabeçalho + separador no topo!
            cab_continuacao = cab_tabela or (
                overlap_itens[0][1] if overlap_itens else None
            )
            eh_inicio_proprio_cabecalho = (
                cab_tabela is not None
                and linha.strip() == cab_tabela[0]
                and idx + 1 < len(linhas)
                and _eh_separador_tabela(linhas[idx + 1])
            )
            if cab_continuacao is not None and not eh_inicio_proprio_cabecalho:
                atuais.append((cab_continuacao[0], cab_continuacao))
                atuais.append((cab_continuacao[1], cab_continuacao))

            atuais.extend(overlap_itens)
            tam_atual = _calcular_tamanho(atuais)

        atuais.append((linha, cab_tabela))
        tam_atual = _calcular_tamanho(atuais)

    if atuais:
        texto_final = "\n".join(item[0] for item in atuais).strip()
        primeiro_cab = next((item[1] for item in atuais if item[1] is not None), None)
        if texto_final:
            sub_chunks.append(_garantir_cabecalho_tabela(texto_final, primeiro_cab))

    return sub_chunks


def gerar_chunk_id(
    colecao: ColecaoNormativa,
    arquivo: str,
    secao: str,
    chunk_index: int,
    corpo: str,
) -> str:
    """Gera identificador SHA-256 determinístico para upsert idempotente no pgvector."""
    payload = f"{colecao.value}|{arquivo}|{secao}|{chunk_index}|{corpo}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def formatar_prefixo_contextual(
    colecao: ColecaoNormativa,
    escopo_ou_tema: str,
    arquivo: str,
    secao: str,
    corpo: str,
) -> str:
    """Adiciona prefixo contextual explícito ao texto do chunk antes da vetorização."""
    cabecalho = (
        f"[Coleção: {colecao.value} | Escopo/Tema: {escopo_ou_tema} | "
        f"Arquivo: {arquivo} | Seção: {secao}]"
    )
    return f"{cabecalho}\n{corpo}"


def fragmentar_documento_markdown(
    markdown_text: str,
    *,
    colecao: ColecaoNormativa,
    arquivo: str,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
) -> list[DocumentoNormativoChunk]:
    """Executa o pipeline completo de chunking em 2 estágios para um arquivo Markdown."""
    if not markdown_text.strip():
        return []

    default_secao = _remover_prefixo_numerico(Path(arquivo).stem).replace("_", " ").strip() or "Geral"
    secoes = _split_estrutural_headers(markdown_text, default_secao=default_secao)
    chunks: list[DocumentoNormativoChunk] = []
    chunk_idx = 0

    for secao_obj in secoes:
        if colecao == ColecaoNormativa.MANCHESTER:
            escopo_ou_tema = inferir_escopo_manchester(arquivo, secao_obj.secao_path).value
        else:
            escopo_ou_tema = inferir_tema_bulario(arquivo, secao_obj.secao_path).value

        sub_corpos = _split_secao_com_preservacao_tabela(
            secao_obj.corpo,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )

        for sub_idx, sub_corpo in enumerate(sub_corpos):
            conteudo = formatar_prefixo_contextual(
                colecao=colecao,
                escopo_ou_tema=escopo_ou_tema,
                arquivo=arquivo,
                secao=secao_obj.secao_path,
                corpo=sub_corpo,
            )
            cid = gerar_chunk_id(
                colecao=colecao,
                arquivo=arquivo,
                secao=secao_obj.secao_path,
                chunk_index=chunk_idx,
                corpo=sub_corpo,
            )
            tem_tabela = any(_eh_linha_tabela(ln) for ln in sub_corpo.split("\n"))
            metadata: dict[str, Any] = {
                "colecao": colecao.value,
                "arquivo": arquivo,
                "escopo_ou_tema": escopo_ou_tema,
                "secao": secao_obj.secao_path,
                "headers": dict(secao_obj.headers),
                "chunk_index": chunk_idx,
                "subchunk_index": sub_idx,
                "tem_tabela": tem_tabela,
            }
            if colecao == ColecaoNormativa.MANCHESTER:
                metadata["escopo"] = escopo_ou_tema
            else:
                metadata["tema"] = escopo_ou_tema

            chunks.append(
                DocumentoNormativoChunk(
                    chunk_id=cid,
                    colecao=colecao,
                    arquivo=arquivo,
                    escopo_ou_tema=escopo_ou_tema,
                    secao=secao_obj.secao_path,
                    chunk_index=chunk_idx,
                    conteudo=conteudo,
                    metadata=metadata,
                )
            )
            chunk_idx += 1

    return chunks


def listar_arquivos_markdown_colecao(diretorio_colecao: Path) -> list[Path]:
    """Lista arquivos .md ordenados de uma coleção normativa, validando existência."""
    if not diretorio_colecao.exists() or not diretorio_colecao.is_dir():
        raise FileNotFoundError(
            f"Diretório normativo não encontrado: {diretorio_colecao}"
        )
    arquivos = sorted(
        p for p in diretorio_colecao.iterdir() if p.is_file() and p.suffix.lower() == ".md"
    )
    if not arquivos:
        raise FileNotFoundError(
            f"Nenhum arquivo Markdown (.md) encontrado em: {diretorio_colecao}"
        )
    return arquivos


def carregar_chunks_normativos(
    normas_dir: Path,
    *,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
) -> list[DocumentoNormativoChunk]:
    """Carrega e fragmenta os documentos normativos de Manchester e Bulário/Diretrizes.

    Aceita arquivos com ou sem prefixo numérico (ex.: '01_interacoes_medicamentosas.md'
    ou 'interacoes_medicamentosas.md'). Lança FileNotFoundError caso o diretório raiz
    não exista ou não contenha documentos '.md' válidos.
    """
    normas_path = Path(normas_dir)
    if not normas_path.exists() or not normas_path.is_dir():
        raise FileNotFoundError(f"Diretório base de normas não existe: {normas_path}")

    mapeamento_colecoes: tuple[tuple[str, ColecaoNormativa], ...] = (
        ("manchester", ColecaoNormativa.MANCHESTER),
        ("bulario_diretrizes", ColecaoNormativa.BULARIO_DIRETRIZES),
    )

    todos_chunks: list[DocumentoNormativoChunk] = []
    subpastas_encontradas = 0

    for nome_pasta, colecao in mapeamento_colecoes:
        pasta = normas_path / nome_pasta
        if not pasta.exists():
            continue
        subpastas_encontradas += 1
        arquivos_md = listar_arquivos_markdown_colecao(pasta)
        for arq in arquivos_md:
            texto = arq.read_text(encoding="utf-8")
            todos_chunks.extend(
                fragmentar_documento_markdown(
                    texto,
                    colecao=colecao,
                    arquivo=arq.name,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                )
            )

    if subpastas_encontradas == 0 or not todos_chunks:
        raise FileNotFoundError(
            f"Nenhum documento Markdown (.md) válido encontrado nas coleções de: {normas_path}"
        )

    return todos_chunks


class NormativeMarkdownChunker:
    """Fachada orientada a objetos para chunking normativo configurável."""

    def __init__(self, chunk_size: int = 1200, chunk_overlap: int = 180) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size deve ser maior que zero.")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap deve satisfazer 0 <= chunk_overlap < chunk_size.")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def chunk_markdown(
        self,
        markdown_text: str,
        *,
        colecao: ColecaoNormativa,
        arquivo: str,
    ) -> list[DocumentoNormativoChunk]:
        """Fragmenta um texto Markdown único de uma coleção específica."""
        return fragmentar_documento_markdown(
            markdown_text,
            colecao=colecao,
            arquivo=arquivo,
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )

    def load_and_chunk_directory(self, normas_dir: Path) -> list[DocumentoNormativoChunk]:
        """Carrega e fragmenta todas as coleções normativas a partir de `data/normas`."""
        return carregar_chunks_normativos(
            normas_dir,
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )
