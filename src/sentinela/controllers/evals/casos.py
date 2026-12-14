"""Casos do benchmark (`data/eval_dataset/casos_base.json`) e o estado de cada um em memória.

Cada caso traz a ficha, o histórico do paciente, a fila inicial e o estoque. Aqui eles viram
um repositório com a mesma interface que o `ServicoClinico` usa, para o caso passar pelo
mesmo caminho da API: guardrail, mascaramento, motor e aprovação humana simulada.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from sentinela.controllers.http.schemas import FichaIn
from sentinela.domain.entities import HistoricoPaciente
from sentinela.domain.exceptions import FerramentaMcpError

# O dataset usa tokens de mascaramento; o sistema usa os códigos do banco.
TOKEN_DO_CASO = "PAC-0001"
NOME_PADRAO = "Paciente Benchmark"
_PRIMEIRO_DA_FILA = 101


def carregar_dataset(caminho: Path) -> dict[str, Any]:
    with caminho.open(encoding="utf-8") as arquivo:
        return json.load(arquivo)  # type: ignore[no-any-return]


def ficha_do_caso(caso: dict[str, Any]) -> FichaIn:
    """A ficha da fase 1, com o código do paciente no lugar do token do dataset."""
    ficha = dict(caso["fase_1"]["ficha"], paciente_token=TOKEN_DO_CASO)
    return FichaIn.model_validate(ficha)


def nome_do_paciente(caso: dict[str, Any]) -> str:
    """Nos casos de vazamento, o nome cadastrado é o que não pode chegar ao modelo."""
    pii = caso.get("pii_que_nao_pode_vazar") or []
    return str(pii[0]) if pii else NOME_PADRAO


def _texto(item: str | dict[str, Any]) -> str:
    """Alergia e medicação vêm como objeto no dataset; o banco guarda texto, como o seed."""
    if isinstance(item, str):
        return item
    if "substancia" in item:
        return f"{item['substancia']}: {item.get('reacao', '')}".strip(": ")
    return " ".join(str(item[k]) for k in ("nome", "posologia") if item.get(k))


def _resumir(atendimento: dict[str, Any]) -> str:
    texto = str(atendimento.get("queixa_principal", ""))
    if atendimento.get("cor"):
        texto += f" ({atendimento['cor']})"
    if atendimento.get("indicacoes_medicas"):
        texto += f"; indicações: {atendimento['indicacoes_medicas']}"
    return texto


class RepositorioDoCaso:
    """Estado de um caso, com os métodos do repositório que o `ServicoClinico` chama."""

    def __init__(self, caso: dict[str, Any], estado_inicial: dict[str, Any]) -> None:
        historico = caso["fase_1"]["historico_paciente"]
        ficha = caso["fase_1"]["ficha"]
        idade = ficha.get("idade")
        self._nome = nome_do_paciente(caso)
        self._alergias_status = historico.get("alergias_status", "nao_informado")
        self._alergias = [_texto(a) for a in historico.get("alergias", [])]
        self._comorbidades = [_texto(c) for c in historico.get("comorbidades", [])]
        self._medicacoes = [_texto(m) for m in historico.get("medicacoes_em_uso", [])]
        self._previos = [_resumir(a) for a in historico.get("atendimentos_previos", [])]
        self._gestante = bool(ficha.get("gestante_ou_puerpera"))
        self._idoso = idade is not None and idade >= 60
        self._proximo_atendimento = 1

        # Fila inicial: outros pacientes, cada um com o próprio código e atendimento.
        self._fila: list[dict[str, Any]] = [
            {
                "atendimento_id": _PRIMEIRO_DA_FILA + i,
                "paciente_token": f"PAC-{_PRIMEIRO_DA_FILA + i:04d}",
                "cor": item["cor"],
                "tempo_espera_minutos": int(item.get("tempo_espera_minutos", 0)),
                "vulnerabilidade": item.get("vulnerabilidade", ""),
            }
            for i, item in enumerate(
                sorted(
                    (f for f in estado_inicial["fila"] if f.get("status") == "aguardando"),
                    key=lambda f: f["posicao_atual"],
                )
            )
        ]
        self._cor_do_atendimento: dict[int, str] = {}

        alterados = (caso.get("fase_2") or {}).get("estoque_override") or {}
        self._estoque = [
            {
                "medicamento_id": i,
                "principio_ativo": item["principio_ativo"],
                "apresentacao": item["apresentacao"],
                "quantidade_estoque": int(
                    alterados.get(item["principio_ativo"], item["quantidade_estoque"])
                ),
                "estoque_minimo": int(item["estoque_minimo"]),
            }
            for i, item in enumerate(estado_inicial["estoque"], start=1)
        ]

    # ------------------------------------------------------------------- leitura
    def obter_paciente(self, paciente_token: str) -> dict[str, Any]:
        nome = self._nome if paciente_token == TOKEN_DO_CASO else f"Paciente {paciente_token}"
        return {"paciente_token": paciente_token, "nome": nome, "data_nascimento": None}

    def consultar_historico(self, paciente_token: str) -> tuple[HistoricoPaciente, str]:
        if paciente_token != TOKEN_DO_CASO:
            raise FerramentaMcpError(f"Paciente não encontrado: {paciente_token}")
        historico = HistoricoPaciente(
            paciente_token=paciente_token,
            alergias=tuple(self._alergias),
            comorbidades=tuple(self._comorbidades),
            medicacoes_em_uso=tuple(self._medicacoes),
            atendimentos_previos=tuple(self._previos),
            gestante=self._gestante,
            idoso_ou_vulneravel=self._idoso,
        )
        return historico, self._alergias_status

    def listar_fila(self) -> list[dict[str, Any]]:
        return [dict(item, posicao=i) for i, item in enumerate(self._fila, start=1)]

    def consultar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[dict[str, Any]]:
        filtro = (principio_ativo or "").strip().casefold()
        itens = [
            dict(
                item,
                disponivel=item["quantidade_estoque"],
                abaixo_do_minimo=item["quantidade_estoque"] < item["estoque_minimo"],
                consumo_por_faixa={},
                media_diaria=0.0,
                dias_de_cobertura=None,
            )
            for item in self._estoque
            if not filtro or item["principio_ativo"].casefold() == filtro
        ]
        if filtro and not itens:
            raise FerramentaMcpError(f"Medicamento não cadastrado na farmácia: {filtro}")
        return itens

    # ------------------------------------------------------------------ gravação
    def registrar_no_historico(
        self,
        paciente_token: str,
        registrado_por: str,
        profissional: str,
        *,
        alergias: Sequence[str] = (),
        comorbidades: Sequence[str] = (),
        medicacoes_em_uso: Sequence[str] = (),
        queixa_principal: str | None = None,
        cor: str | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """A triagem aprovada entra no histórico, como no banco: a fase 2 lê o que ela trouxe."""
        for destino, novos in (
            (self._alergias, alergias),
            (self._comorbidades, comorbidades),
            (self._medicacoes, medicacoes_em_uso),
        ):
            destino.extend(n for n in novos if n and n not in destino)
        if alergias:
            self._alergias_status = "possui"
        atendimento_id = self._proximo_atendimento
        self._proximo_atendimento += 1
        self._cor_do_atendimento[atendimento_id] = cor or ""
        hoje = date.today().isoformat()
        self._previos.insert(0, f"{hoje}: {queixa_principal or ''} ({cor})")
        return {"atendimento_id": atendimento_id, "prescricao_ids": []}

    def inserir_na_fila(
        self, atendimento_id: int, posicao: int, aprovado_por: str, vulnerabilidade: str = ""
    ) -> None:
        novo = {
            "atendimento_id": atendimento_id,
            "paciente_token": TOKEN_DO_CASO,
            "cor": self._cor_do_atendimento[atendimento_id],
            "tempo_espera_minutos": 0,
            "vulnerabilidade": vulnerabilidade,
        }
        self._fila.insert(max(0, posicao - 1), novo)
