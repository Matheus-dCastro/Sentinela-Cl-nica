"""Mascaramento reversível de nome e CPF, por regras.

Só reconhece os nomes informados: nomes de terceiros no texto não são detectados.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

_CPF = re.compile(r"(?<!\d)\d{3}[. ]?\d{3}[. ]?\d{3}[-. ]?\d{2}(?!\d)")


def _sem_acento(texto: str) -> str:
    """Remove acentos mantendo o tamanho, para as posições continuarem valendo."""
    return "".join(unicodedata.normalize("NFD", c)[0] for c in texto)


def _padroes(nomes: Sequence[str]) -> list[re.Pattern[str]]:
    """Nome completo primeiro, depois cada parte dele."""
    completos, partes = [], []
    for nome in nomes:
        palavras = _sem_acento(unicodedata.normalize("NFC", nome)).split()
        if not palavras:
            continue
        completos.append(r"(?i:%s)" % r"\s+".join(map(re.escape, palavras)))
        for i, p in enumerate(palavras):
            if len(p) < 3 or p.lower() in {"das", "dos"}:
                continue
            # Sobrenome só com maiúscula, para "Dias" não apagar "há 3 dias".
            partes.append(
                f"(?i:{re.escape(p)})" if i == 0
                else f"(?:{re.escape(p.capitalize())}|{re.escape(p.upper())})"
            )
    return [re.compile(rf"\b{p}\b") for p in completos + partes]


def mascarar_entrada(
    texto: str, nomes: Sequence[str] = ()
) -> tuple[str, dict[str, str]]:
    """Troca CPF e nomes por tokens. Devolve o texto e o mapa token -> original."""
    texto = unicodedata.normalize("NFC", texto)
    mapa: dict[str, str] = {}

    def token(tipo: str, original: str) -> str:
        for existente, valor in mapa.items():
            if valor == original:
                return existente
        novo = f"[{tipo}_{sum(k.startswith(f'[{tipo}_') for k in mapa) + 1}]"
        mapa[novo] = original
        return novo

    texto = _CPF.sub(lambda m: token("CPF", m.group()), texto)
    for padrao in _padroes(nomes):
        # De trás para frente, para as posições anteriores não mudarem.
        for m in reversed(list(padrao.finditer(_sem_acento(texto)))):
            inicio, fim = m.span()
            texto = texto[:inicio] + token("PACIENTE", texto[inicio:fim]) + texto[fim:]
    return texto, mapa


def restaurar_dados(texto: str, mapa_tokens: dict[str, str]) -> str:
    """Devolve os dados reais. Usar somente na tela do profissional."""
    for token, original in mapa_tokens.items():
        texto = texto.replace(token, original)
    return texto
