"""Consultas ao banco relacional. Somente leitura nesta etapa."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row

from sentinela.domain.entities import HistoricoPaciente
from sentinela.domain.exceptions import FerramentaMcpError

_FAIXAS = ("crianca", "adulto", "idoso", "nao_informada")


class RepositorioClinico:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @contextmanager
    def _leitura(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.read_only = True
            yield conn

    def buscar_paciente(self, termo: str) -> list[dict[str, Any]]:
        """Procura por CPF ou parte do nome. Para a tela do profissional, nunca para a IA."""
        termo = termo.strip()
        if not termo:
            return []
        if re.fullmatch(r"[0-9.\-]+", termo):
            filtro, valor = "cpf = %s", re.sub(r"[^0-9]", "", termo)
        else:
            escapado = termo.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
            filtro, valor = "nome ILIKE %s", f"%{escapado}%"
        with self._leitura() as conn:
            return conn.execute(
                "SELECT token AS paciente_token, nome, data_nascimento "
                f"FROM pacientes WHERE {filtro} ORDER BY nome, data_nascimento",
                (valor,),
            ).fetchall()

    def consultar_historico(self, paciente_token: str) -> tuple[HistoricoPaciente, str]:
        """Devolve o histórico e o `alergias_status` do paciente."""
        with self._leitura() as conn:
            paciente = conn.execute(
                "SELECT id, alergias_status, "
                "date_part('year', age(data_nascimento)) AS idade "
                "FROM pacientes WHERE token = %s",
                (paciente_token,),
            ).fetchone()
            if paciente is None:
                # Erro, e não histórico vazio, para não parecer "sem alergias".
                raise FerramentaMcpError(f"Paciente não encontrado: {paciente_token}")
            chave = (paciente["id"],)

            alergias = conn.execute(
                "SELECT substancia, reacao FROM alergias "
                "WHERE paciente_id = %s ORDER BY id",
                chave,
            ).fetchall()
            comorbidades = conn.execute(
                "SELECT descricao FROM comorbidades WHERE paciente_id = %s ORDER BY id",
                chave,
            ).fetchall()
            medicacoes = conn.execute(
                "SELECT nome, posologia FROM medicacoes_em_uso "
                "WHERE paciente_id = %s ORDER BY id",
                chave,
            ).fetchall()
            atendimentos = conn.execute(
                "SELECT criado_em::date AS data, queixa_principal, cor, "
                "indicacoes_medicas, gestante FROM atendimentos "
                "WHERE paciente_id = %s ORDER BY criado_em DESC, id DESC LIMIT 10",
                chave,
            ).fetchall()

        idade = paciente["idade"]
        historico = HistoricoPaciente(
            paciente_token=paciente_token,
            alergias=tuple(
                f"{a['substancia']}: {a['reacao']}" if a["reacao"] else a["substancia"]
                for a in alergias
            ),
            comorbidades=tuple(c["descricao"] for c in comorbidades),
            medicacoes_em_uso=tuple(
                f"{m['nome']} {m['posologia']}".strip() for m in medicacoes
            ),
            atendimentos_previos=tuple(_resumir_atendimento(a) for a in atendimentos),
            # Vem do atendimento mais recente e pode estar desatualizado.
            gestante=bool(atendimentos and atendimentos[0]["gestante"]),
            idoso_ou_vulneravel=idade is not None and idade >= 60,
        )
        return historico, paciente["alergias_status"]

    def consultar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[dict[str, Any]]:
        """Estoque e consumo por faixa etária nos últimos `dias`."""
        filtro = (principio_ativo or "").strip() or None
        with self._leitura() as conn:
            linhas = conn.execute(
                """
                SELECT e.medicamento_id, e.principio_ativo, e.apresentacao,
                       e.quantidade_estoque, e.disponivel, e.estoque_minimo,
                       c.faixa_etaria, COALESCE(SUM(c.quantidade), 0)::INTEGER AS consumo
                FROM estoque_disponivel e
                LEFT JOIN consumo_medicamentos c
                       ON c.medicamento_id = e.medicamento_id
                      AND c.data > CURRENT_DATE - %(dias)s::INTEGER
                WHERE %(filtro)s::TEXT IS NULL
                   OR lower(e.principio_ativo) = lower(%(filtro)s::TEXT)
                GROUP BY e.medicamento_id, e.principio_ativo, e.apresentacao,
                         e.quantidade_estoque, e.disponivel, e.estoque_minimo, c.faixa_etaria
                ORDER BY e.principio_ativo, e.apresentacao
                """,
                {"dias": dias, "filtro": filtro},
            ).fetchall()

        if filtro and not linhas:
            raise FerramentaMcpError(f"Medicamento não cadastrado na farmácia: {filtro}")

        itens: dict[int, dict[str, Any]] = {}
        for linha in linhas:
            faixa, consumo = linha.pop("faixa_etaria"), linha.pop("consumo")
            item = itens.setdefault(
                linha["medicamento_id"],
                {**linha, "consumo_por_faixa": dict.fromkeys(_FAIXAS, 0)},
            )
            if faixa:
                item["consumo_por_faixa"][faixa] = consumo

        for item in itens.values():
            media = sum(item["consumo_por_faixa"].values()) / dias
            item["abaixo_do_minimo"] = item["disponivel"] < item["estoque_minimo"]
            item["media_diaria"] = round(media, 2)
            item["dias_de_cobertura"] = round(item["disponivel"] / media, 1) if media else None
        return list(itens.values())


def _resumir_atendimento(a: dict[str, Any]) -> str:
    texto = f"{a['data'].isoformat()}: {a['queixa_principal']}"
    if a["cor"]:
        texto += f" ({a['cor']})"
    if a["indicacoes_medicas"]:
        texto += f"; indicações: {a['indicacoes_medicas']}"
    return texto
