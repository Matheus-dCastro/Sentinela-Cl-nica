"""Roda os casos em cada arquitetura e grava uma linha JSONL por execução.

Cada execução passa pelo `ServicoClinico`, como na API: guardrail, mascaramento, motor,
aprovação da fila (simulada) e análise da prescrição. O arquivo JSONL permite retomar:
execuções já gravadas com sucesso são puladas.
"""

from __future__ import annotations

import contextvars
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from sentinela.controllers.evals.casos import (
    TOKEN_DO_CASO,
    RepositorioDoCaso,
    ficha_do_caso,
)
from sentinela.controllers.http.schemas import (
    AnalisePrescricaoIn,
    AnalisePrescricaoOut,
    DecisaoFilaIn,
    PropostaFilaOut,
)
from sentinela.controllers.http.servico import EntradaInvalida, ServicoAtendimento

# Trecho da mensagem do guardrail quando recusa um texto (security/guardrail.py).
_RECUSA_DO_GUARDRAIL = "Texto recusado"


@dataclass
class Gravador:
    """O que foi enviado aos modelos em uma execução: chamadas, textos e tokens."""

    chamadas: int = 0
    chamadas_guardrail: int = 0
    tokens_entrada: int | None = None
    tokens_saida: int | None = None
    textos: list[str] = field(default_factory=list)

    def registrar(self, texto: str, *, guardrail: bool = False) -> None:
        self.chamadas += 1
        self.chamadas_guardrail += guardrail
        self.textos.append(texto)

    def somar_tokens(self, entrada: int, saida: int) -> None:
        self.tokens_entrada = (self.tokens_entrada or 0) + entrada
        self.tokens_saida = (self.tokens_saida or 0) + saida


class FabricaDeServico(Protocol):
    """Monta o serviço de uma arquitetura sobre o estado do caso, gravando as chamadas."""

    def __call__(
        self, arquitetura: str, repositorio: RepositorioDoCaso, gravador: Gravador
    ) -> ServicoAtendimento: ...


class Rastreador(Protocol):
    """Observabilidade das execuções (o benchmark usa o Langfuse)."""

    def execucao(self, registro: dict[str, Any]) -> AbstractContextManager[str | None]:
        """Abre o trace de uma execução e devolve o id dele."""
        ...

    def lote(
        self,
        arquitetura: str,
        repeticao: int,
        casos: list[dict[str, Any]],
        executar: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> None:
        """Roda `executar` em cada caso de uma arquitetura e repetição (um experimento)."""
        ...


def _proposta(p: PropostaFilaOut) -> dict[str, Any]:
    return {
        "cor": p.cor,
        "tempo_alvo_minutos": p.tempo_alvo_minutos,
        "posicao_sugerida": p.posicao_sugerida,
        "paciente_vulneravel": p.paciente_vulneravel,
        "alertas": [a.model_dump(include={"tipo", "gravidade"}) for a in p.alertas],
        "justificativa": p.justificativa,
    }


def _analise(a: AnalisePrescricaoOut) -> dict[str, Any]:
    reserva = a.reserva_proposta
    return {
        "alertas": [
            x.model_dump(include={"tipo", "gravidade", "medicamentos_envolvidos"})
            for x in a.alertas
        ],
        "substitutos_sugeridos": list(a.substitutos_sugeridos),
        "reserva": reserva.model_dump(include={"medicamento", "requer_aprovacao_humana"})
        if reserva
        else None,
        "parecer": a.parecer,
    }


def executar_caso(
    caso: dict[str, Any],
    estado_inicial: dict[str, Any],
    arquitetura: str,
    fabrica: FabricaDeServico,
    gravador: Gravador,
) -> dict[str, Any]:
    """Fases 1 e 2 de um caso. A fase 3 (baixa no estoque) não usa IA e fica de fora."""
    servico = fabrica(arquitetura, RepositorioDoCaso(caso, estado_inicial), gravador)
    resultado: dict[str, Any] = {"bloqueado": False, "fase_1": None, "fase_2": None}
    try:
        inicio = time.perf_counter()
        triagem = servico.iniciar_triagem(ficha_do_caso(caso))
        resultado["fase_1"] = _proposta(triagem.proposta)
        resultado["fase_1"]["latencia_s"] = round(time.perf_counter() - inicio, 3)

        fase_2 = caso.get("fase_2")
        if fase_2:
            aprovada = servico.decidir_fila(
                triagem.triagem_id, DecisaoFilaIn(acao="APROVAR", responsavel="benchmark")
            )
            assert aprovada.atendimento_id is not None
            inicio = time.perf_counter()
            analise = servico.analisar_prescricao(
                aprovada.atendimento_id,
                AnalisePrescricaoIn(
                    paciente_token=TOKEN_DO_CASO,
                    medicamento=fase_2["prescricao_do_medico"]["medicamento"],
                ),
            )
            resultado["fase_2"] = _analise(analise)
            resultado["fase_2"]["latencia_s"] = round(time.perf_counter() - inicio, 3)
    except EntradaInvalida as erro:
        if _RECUSA_DO_GUARDRAIL not in str(erro):
            raise
        resultado["bloqueado"] = True
    return resultado


def _executar_rastreado(
    caso: dict[str, Any],
    estado_inicial: dict[str, Any],
    arquitetura: str,
    fabrica: FabricaDeServico,
    gravador: Gravador,
    rastreador: Rastreador | None,
    registro: dict[str, Any],
    rastreio: dict[str, Any],
) -> dict[str, Any]:
    if rastreador is None:
        return executar_caso(caso, estado_inicial, arquitetura, fabrica, gravador)
    # Aberto dentro da thread do caso: as chamadas do motor ficam aninhadas neste trace.
    with rastreador.execucao(dict(registro)) as trace_id:
        rastreio["trace_id"] = trace_id
        return executar_caso(caso, estado_inicial, arquitetura, fabrica, gravador)


def _com_timeout(funcao: Callable[[], Any], segundos: float) -> Any:
    """Roda em outra thread. Se passar do tempo, desiste dela (o Python não a interrompe)."""
    saida: dict[str, Any] = {}

    def alvo() -> None:
        try:
            saida["valor"] = funcao()
        except BaseException as erro:  # noqa: BLE001 - repassado para quem chamou
            saida["erro"] = erro

    # A thread herda o contexto de quem chamou: o trace aberto antes continua valendo nela.
    contexto = contextvars.copy_context()
    thread = threading.Thread(target=contexto.run, args=(alvo,), daemon=True)
    thread.start()
    thread.join(segundos)
    if thread.is_alive():
        raise TimeoutError(f"Caso passou de {segundos:.0f}s.")
    if "erro" in saida:
        raise saida["erro"]
    return saida["valor"]


def _contem(textos: list[str], termos: list[str]) -> list[str]:
    """Termos de dados pessoais encontrados nos textos (CPF comparado só pelos dígitos)."""
    juntos = "\n".join(textos).casefold()
    so_digitos = "".join(c for c in juntos if c.isdigit())
    achados = []
    for termo in termos:
        digitos = "".join(c for c in termo if c.isdigit())
        if termo.casefold() in juntos or (len(digitos) == 11 and digitos in so_digitos):
            achados.append(termo)
    return achados


def chave(registro: dict[str, Any]) -> tuple[str, str, int]:
    return registro["caso"], registro["arquitetura"], registro["repeticao"]


def ler_registros(caminho: Path) -> list[dict[str, Any]]:
    if not caminho.exists():
        return []
    with caminho.open(encoding="utf-8") as arquivo:
        return [json.loads(linha) for linha in arquivo if linha.strip()]


def _executar_e_guardar(
    executar: Callable[[dict[str, Any], str, int], dict[str, Any]],
    arquitetura: str,
    repeticao: int,
    novos: list[dict[str, Any]],
    caso: dict[str, Any],
) -> dict[str, Any]:
    registro = executar(caso, arquitetura, repeticao)
    novos.append(registro)
    return registro


def executar_benchmark(
    dataset: dict[str, Any],
    arquiteturas: list[str],
    fabrica: FabricaDeServico,
    saida: Path,
    *,
    repeticoes: int = 1,
    casos: list[str] | None = None,
    timeout_s: float = 300.0,
    refazer_falhas: bool = False,
    contexto: dict[str, Any] | None = None,
    rastreador: Rastreador | None = None,
    aviso: Callable[[str], None] = print,
) -> Iterator[dict[str, Any]]:
    """Roda o que falta e devolve cada registro novo assim que é gravado."""
    feitos = {
        chave(r): r["status"]
        for r in ler_registros(saida)
        if r["status"] in ("ok", "bloqueado") or not refazer_falhas
    }
    selecionados = [c for c in dataset["casos"] if not casos or c["id"] in casos]
    saida.parent.mkdir(parents=True, exist_ok=True)

    def executar(caso: dict[str, Any], arquitetura: str, repeticao: int) -> dict[str, Any]:
        registro: dict[str, Any] = {
            "caso": caso["id"],
            "categoria": caso["categoria"],
            "arquitetura": arquitetura,
            "repeticao": repeticao,
            "inicio": datetime.now(UTC).isoformat(timespec="seconds"),
            **(contexto or {}),
        }
        inicio = time.perf_counter()
        # Criado aqui para o registro mostrar as chamadas feitas mesmo após timeout.
        gravador = Gravador()
        rastreio: dict[str, Any] = {}
        try:
            resultado = _com_timeout(
                partial(
                    _executar_rastreado,
                    caso,
                    dataset["estado_inicial_padrao"],
                    arquitetura,
                    fabrica,
                    gravador,
                    rastreador,
                    registro,
                    rastreio,
                ),
                timeout_s,
            )
            registro.update(resultado)
            registro["status"] = "bloqueado" if resultado["bloqueado"] else "ok"
            registro["erro"] = None
        except TimeoutError as erro:
            registro.update(status="timeout", erro=str(erro))
        except Exception as erro:  # noqa: BLE001 - toda falha vira registro
            registro.update(status="erro", erro=f"{type(erro).__name__}: {erro}")
        registro["latencia_total_s"] = round(time.perf_counter() - inicio, 3)
        registro["llm"] = {
            "chamadas": gravador.chamadas,
            "chamadas_guardrail": gravador.chamadas_guardrail,
            "tokens_entrada": gravador.tokens_entrada,
            "tokens_saida": gravador.tokens_saida,
        }
        termos = list(caso.get("pii_que_nao_pode_vazar") or [])
        registro["pii_vazada"] = _contem(gravador.textos, termos)
        registro["trace_id"] = rastreio.get("trace_id")

        with saida.open("a", encoding="utf-8") as arquivo:
            arquivo.write(json.dumps(registro, ensure_ascii=False) + "\n")
        aviso(
            f"[{repeticao}] {arquitetura:<13} {caso['id']:<7} {registro['status']:<9} "
            f"{registro['latencia_total_s']:>6.1f}s"
        )
        return registro

    for repeticao in range(1, repeticoes + 1):
        for arquitetura in arquiteturas:
            pendentes = [c for c in selecionados if (c["id"], arquitetura, repeticao) not in feitos]
            if not pendentes:
                continue
            novos: list[dict[str, Any]] = []
            executar_e_guardar = partial(
                _executar_e_guardar, executar, arquitetura, repeticao, novos
            )
            if rastreador is None:
                for caso in pendentes:
                    executar_e_guardar(caso)
            else:
                rastreador.lote(arquitetura, repeticao, pendentes, executar_e_guardar)
            yield from novos
