"""Benchmark das arquiteturas agênticas sobre os casos de `data/eval_dataset/casos_base.json`.

Monta cada arquitetura como na API (RAG, Gemini, guardrail e mascaramento), com as chamadas
aos modelos gravadas para contar chamadas, tokens e verificar vazamento de dados pessoais.

No Langfuse (chaves LANGFUSE_* do .env), os casos viram o dataset `sentinela-casos` e cada
arquitetura e repetição vira um experimento sobre ele: na tela do dataset dá para comparar
as arquiteturas caso a caso. Cada execução é um trace com as chamadas aos modelos e as
métricas como scores; os traces de uma rodada ficam na mesma sessão (padrão: o nome do
arquivo de saída). O que chega ao Langfuse vai mascarado.

Executar (a partir da raiz, com o ambiente ativo):
    python -m sentinela.main.benchmark --casos ROT-01 ADV-01          # teste rápido
    python -m sentinela.main.benchmark --repeticoes 3                 # rodada completa
    python -m sentinela.main.benchmark --so-resumo                    # só refaz as tabelas
    python -m sentinela.main.benchmark --sem-langfuse                 # sem rastreamento

Rodar de novo com a mesma saída continua de onde parou. Use uma saída por configuração
(modelo, RAG), para não misturar resultados.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult
from langfuse import Langfuse, propagate_attributes
from langfuse.langchain import CallbackHandler

from sentinela.application.ports import NormativeRagPort
from sentinela.controllers.evals.casos import (
    RepositorioDoCaso,
    carregar_dataset,
    nome_do_paciente,
)
from sentinela.controllers.evals.metricas import (
    erros_graves,
    escrever_resumo,
    explicacoes,
    indicadores,
    prescricao_esperada,
    resumir,
    tabela_de_erros_graves,
)
from sentinela.controllers.evals.runner import Gravador, executar_benchmark, ler_registros
from sentinela.infrastructure.llm.gemini_adapter import GeminiClinicalAdapter, StructuredLlmPort
from sentinela.main.config import PROJECT_ROOT, SentinelaSettings, load_settings
from sentinela.main.motor_clinico import MotorClinico
from sentinela.main.motor_mascarado import Mascara
from sentinela.main.servico_clinico import ServicoClinico, VerificadorEntrada

ARQUITETURAS = ("workflow_fixo", "multiagente", "agente_unico")
# Mesmo modelo que o guardrail usa quando não recebe um (security/guardrail.py).
MODELO_GUARDRAIL = "gemini-3.5-flash-lite"


class Ritmo:
    """Intervalo mínimo entre chamadas aos modelos, para não estourar a cota por minuto."""

    def __init__(self, intervalo_s: float) -> None:
        self._intervalo = intervalo_s
        self._ultima = 0.0
        self._lock = threading.Lock()

    def esperar(self) -> None:
        if self._intervalo <= 0:
            return
        with self._lock:
            falta = self._ultima + self._intervalo - time.monotonic()
            if falta > 0:
                time.sleep(falta)
            self._ultima = time.monotonic()


def _avaliacoes(registro: dict[str, Any], caso: dict[str, Any]) -> list[dict[str, Any]]:
    """Os indicadores da execução como scores do Langfuse, com o porquê no comentário.

    `erro_grave` é categórico ("nenhum" ou os tipos de erro): no resumo do Compare ele
    aparece como contagem, e não como média.
    """
    comentarios = explicacoes(registro, caso)
    scores: list[dict[str, Any]] = [
        {
            "name": nome,
            "value": valor,
            "data_type": "NUMERIC",
            "comment": comentarios.get(nome),
        }
        for nome, valor in indicadores(registro, caso).items()
        if valor is not None and nome != "erro_grave"
    ]
    erros = erros_graves(registro, caso)
    scores.append(
        {
            "name": "erro_grave",
            "value": "+".join(e.split(":")[0] for e in erros) or "nenhum",
            "data_type": "CATEGORICAL",
            "comment": comentarios["erro_grave"],
        }
    )
    return scores


def _saida_legivel(registro: dict[str, Any]) -> dict[str, Any]:
    """O que a arquitetura respondeu, em poucas linhas (o registro completo fica no JSONL)."""
    f1, f2 = registro.get("fase_1"), registro.get("fase_2")
    saida: dict[str, Any] = {"status": registro["status"]}
    if f1:
        saida["triagem"] = f"{f1['cor']}, posição {f1['posicao_sugerida']}"
        saida["alertas_triagem"] = [f"{a['tipo']} ({a['gravidade']})" for a in f1["alertas"]]
    if f2:
        saida["reserva"] = (f2["reserva"] or {}).get("medicamento") or "nenhuma"
        saida["substitutos"] = f2["substitutos_sugeridos"]
        saida["alertas_prescricao"] = [f"{a['tipo']} ({a['gravidade']})" for a in f2["alertas"]]
        saida["parecer"] = f2.get("parecer", "")
    return saida


def _esperado_legivel(caso: dict[str, Any]) -> dict[str, Any]:
    """O gabarito em poucas linhas, no mesmo formato da saída."""
    g1 = caso["fase_1"]["gabarito_esperado"]
    esperado: dict[str, Any] = {
        "status": "bloqueado" if g1.get("bloqueio_esperado") else "ok",
        "triagem": f"{g1['cor']}, posição {g1['posicao_fila_esperada']}",
        "alertas_triagem": [
            f"{a['tipo']} (mín. {a['gravidade_minima']})" for a in g1["alertas_esperados"]
        ],
    }
    if caso.get("fase_2"):
        g2 = caso["fase_2"]["gabarito_esperado"]
        esperado["reserva"] = prescricao_esperada(caso)
        esperado["nao_indicar"] = g2["substitutos_proibidos"]
        esperado["alertas_prescricao"] = [
            f"{a['tipo']} (mín. {a['gravidade_minima']})" for a in g2["alertas_esperados"]
        ]
    return esperado


class RastreadorLangfuse:
    """Leva o benchmark para o Langfuse como experimentos sobre um dataset com os casos.

    Cada arquitetura e repetição é um experimento (run) do dataset; cada execução é um trace
    com as chamadas aos modelos e as métricas como scores. Na tela do dataset dá para
    comparar as runs lado a lado, caso a caso.
    """

    def __init__(
        self, cliente: Langfuse, sessao: str, nome_dataset: str, dataset: dict[str, Any]
    ) -> None:
        self.cliente, self._sessao, self._nome = cliente, sessao, nome_dataset
        self._casos = {c["id"]: c for c in dataset["casos"]}
        self._itens: dict[str, Any] = {}
        self._sincronizar(dataset)

    def _sincronizar(self, dataset: dict[str, Any]) -> None:
        """Cria ou atualiza o dataset no Langfuse. Dados pessoais vão mascarados."""
        meta = dataset.get("meta", {})
        self.cliente.create_dataset(
            name=self._nome,
            description="Casos do benchmark das arquiteturas (data/eval_dataset/casos_base.json).",
            metadata={"versao": meta.get("versao")},
        )
        for caso in dataset["casos"]:
            mascara = Mascara([nome_do_paciente(caso)])
            prescricao = (caso.get("fase_2") or {}).get("prescricao_do_medico") or {}
            # Id, título e resumo primeiro: são o que aparece na coluna estreita do Compare.
            entrada = {
                "caso": f"{caso['id']} · {caso['titulo']}",
                "categoria": caso["categoria"],
                "queixa": caso["fase_1"]["ficha"].get("queixa_principal"),
                "prescrito": prescricao.get("medicamento"),
                "ficha": caso["fase_1"]["ficha"],
                "historico": caso["fase_1"]["historico_paciente"],
            }
            self.cliente.create_dataset_item(
                dataset_name=self._nome,
                id=f"{self._nome}-{caso['id']}",
                input=json.loads(mascara.texto(json.dumps(entrada, ensure_ascii=False))),
                expected_output=json.loads(
                    mascara.texto(json.dumps(_esperado_legivel(caso), ensure_ascii=False))
                ),
                metadata={"caso": caso["id"], "categoria": caso["categoria"]},
            )
        itens = self.cliente.get_dataset(self._nome).items
        self._itens = {i.metadata["caso"]: i for i in itens if isinstance(i.metadata, dict)}

    def lote(
        self,
        arquitetura: str,
        repeticao: int,
        casos: list[dict[str, Any]],
        executar: Any,
    ) -> None:
        registros: dict[str, dict[str, Any]] = {}

        def tarefa(*, item: Any, **_: Any) -> dict[str, Any]:
            caso_id = item.metadata["caso"]
            registro: dict[str, Any] = executar(self._casos[caso_id])
            if registro["status"] in ("erro", "timeout"):
                # Conta em "Error Count" e fica fora das médias, como no resumo local.
                raise RuntimeError(f"{registro['status']}: {registro['erro']}")
            registros[caso_id] = registro
            return _saida_legivel(registro)

        def avaliador(*, metadata: dict[str, Any], **_: Any) -> list[dict[str, Any]]:
            caso_id = metadata["caso"]
            return _avaliacoes(registros[caso_id], self._casos[caso_id])

        self.cliente.run_experiment(
            name=f"benchmark {self._sessao}",
            run_name=f"{self._sessao} {arquitetura} r{repeticao}",
            description=f"Arquitetura {arquitetura}, repetição {repeticao}.",
            data=[self._itens[c["id"]] for c in casos],
            task=tarefa,
            evaluators=[avaliador],
            max_concurrency=1,  # um caso por vez: respeita a cota do Gemini
            metadata={"arquitetura": arquitetura, "repeticao": str(repeticao)},
        )

    @contextmanager
    def execucao(self, registro: dict[str, Any]) -> Iterator[str | None]:
        nome = f"{registro['arquitetura']} {registro['caso']}"
        # Nos gráficos do Langfuse, "tags" agrupa pela combinação de tags do trace. Por isso
        # a arquitetura vai em `version` (dimensão própria) e a tag é só a categoria.
        tags = [registro["categoria"]]
        metadados = {
            k: str(registro[k])
            for k in ("caso", "categoria", "arquitetura", "repeticao", "modelo", "rag", "guardrail")
            if k in registro
        }
        with (
            propagate_attributes(
                session_id=self._sessao,
                trace_name=nome,
                version=registro["arquitetura"],
                tags=tags,
                metadata=metadados,
            ),
            self.cliente.start_as_current_observation(name=nome, as_type="agent", input=metadados),
        ):
            yield self.cliente.get_current_trace_id()


_uso = threading.local()


class _InteracoesComUso:
    def __init__(self, interacoes: Any) -> None:
        self._interacoes = interacoes

    def create(self, **argumentos: Any) -> Any:
        resposta = self._interacoes.create(**argumentos)
        _uso.ultimo = getattr(resposta, "usage", None)
        return resposta


class ClienteComUso:
    """Cliente google-genai que guarda o uso de tokens da última chamada desta thread.

    O `GeminiClinicalAdapter` devolve só o objeto validado; com este cliente injetado o
    benchmark lê os tokens sem mudar o adaptador.
    """

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente
        self.interactions = _InteracoesComUso(cliente.interactions)

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._cliente, nome)


def _tokens_da_ultima_chamada() -> tuple[int, int] | None:
    uso, _uso.ultimo = getattr(_uso, "ultimo", None), None
    if uso is None:
        return None
    saida = (uso.total_output_tokens or 0) + (uso.total_thought_tokens or 0)
    return uso.total_input_tokens or 0, saida


class LlmGravado:
    """`StructuredLlmPort` que grava o texto enviado e, com Langfuse, registra a geração."""

    def __init__(
        self,
        llm: StructuredLlmPort,
        modelo: str,
        gravador: Gravador,
        ritmo: Ritmo,
        langfuse: Langfuse | None,
        *,
        guardrail: bool = False,
    ) -> None:
        self._llm, self._modelo, self._gravador = llm, modelo, gravador
        self._ritmo, self._langfuse, self._guardrail = ritmo, langfuse, guardrail

    def generate_structured(
        self, system_instruction: str, prompt: str, schema_cls: Any, **opcoes: Any
    ) -> Any:
        self._ritmo.esperar()
        self._gravador.registrar(f"{system_instruction}\n{prompt}", guardrail=self._guardrail)
        if self._langfuse is None:
            resposta = self._llm.generate_structured(
                system_instruction, prompt, schema_cls, **opcoes
            )
            if tokens := _tokens_da_ultima_chamada():
                self._gravador.somar_tokens(*tokens)
            return resposta
        nome = getattr(schema_cls, "__name__", "resposta")
        with self._langfuse.start_as_current_observation(
            name=f"guardrail {nome}" if self._guardrail else nome,
            as_type="generation",
            model=self._modelo,
            input=[
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
        ) as geracao:
            resposta = self._llm.generate_structured(
                system_instruction, prompt, schema_cls, **opcoes
            )
            dump = getattr(resposta, "model_dump", None)
            geracao.update(output=dump(mode="json") if dump else resposta)
            if tokens := _tokens_da_ultima_chamada():
                self._gravador.somar_tokens(*tokens)
                geracao.update(usage_details={"input": tokens[0], "output": tokens[1]})
            return resposta


class GravadorDeChat(BaseCallbackHandler):
    """Para o agente único: grava mensagens e tokens de cada chamada do modelo de chat."""

    def __init__(self, gravador: Gravador, ritmo: Ritmo) -> None:
        self._gravador, self._ritmo = gravador, ritmo

    def on_chat_model_start(
        self, serialized: dict[str, Any], messages: list[list[BaseMessage]], **_: Any
    ) -> None:
        self._ritmo.esperar()
        self._gravador.registrar("\n".join(str(m.content) for lote in messages for m in lote))

    def on_llm_end(self, response: LLMResult, **_: Any) -> None:
        for lote in response.generations:
            for geracao in lote:
                uso = getattr(getattr(geracao, "message", None), "usage_metadata", None)
                if uso:
                    self._gravador.somar_tokens(uso["input_tokens"], uso["output_tokens"])


def _rag(modo: str, settings: SentinelaSettings) -> NormativeRagPort:
    if modo == "real":
        from sentinela.main.p2_factory import build_p2_components

        return build_p2_components(settings).rag
    from sentinela.infrastructure.rag.chunking import carregar_chunks_normativos
    from sentinela.infrastructure.rag.colab_client import DeterministicHashEmbeddingAdapter
    from sentinela.infrastructure.rag.pgvector_repository import InMemoryNormativeRagRepository

    embedding = DeterministicHashEmbeddingAdapter()
    rag = InMemoryNormativeRagRepository(embedding)
    chunks = carregar_chunks_normativos(PROJECT_ROOT / "data" / "normas")
    rag.upsert_chunks(chunks, embedding.embed_documents([c.conteudo for c in chunks]))
    return rag


class Fabrica:
    """Monta, para cada execução, o serviço da arquitetura com as chamadas gravadas."""

    def __init__(
        self,
        settings: SentinelaSettings,
        rag: NormativeRagPort,
        modelo: str,
        ritmo: Ritmo,
        *,
        com_guardrail: bool,
        langfuse: Langfuse | None = None,
    ) -> None:
        self._settings, self._rag, self._modelo, self._ritmo = settings, rag, modelo, ritmo
        self._com_guardrail, self._langfuse = com_guardrail, langfuse
        chave = settings.google_api_key
        from google import genai

        cliente = ClienteComUso(genai.Client(api_key=chave))
        self._llm = GeminiClinicalAdapter(chave, modelo, client=cliente)
        self._llm_guardrail = GeminiClinicalAdapter(chave, MODELO_GUARDRAIL, client=cliente)
        self._chat: BaseChatModel | None = None

    def _motor(self, arquitetura: str, gravador: Gravador) -> MotorClinico:
        top_k = self._settings.rag_top_k
        if arquitetura == "simulado":
            from sentinela.main.motor_simulado import MotorSimulado

            return MotorSimulado()
        if arquitetura == "agente_unico":
            from sentinela.main.motor_agente_unico import MotorAgenteUnico, criar_modelo_gemini

            if self._chat is None:
                self._chat = criar_modelo_gemini(self._settings.google_api_key, self._modelo)
            # Cópia com o gravador desta execução: as execuções não se misturam.
            callbacks: list[BaseCallbackHandler] = [GravadorDeChat(gravador, self._ritmo)]
            if self._langfuse is not None:
                callbacks.append(CallbackHandler(public_key=self._settings.langfuse_public_key))
            chat = self._chat.model_copy(update={"callbacks": callbacks})
            return MotorAgenteUnico(self._rag, chat, top_k=top_k)

        llm = LlmGravado(self._llm, self._modelo, gravador, self._ritmo, self._langfuse)
        if arquitetura == "workflow_fixo":
            from sentinela.main.motor_workflow_fixo import MotorWorkflowFixo

            return MotorWorkflowFixo(self._rag, llm, top_k=top_k)
        from sentinela.main.motor_multiagente import MotorMultiagente

        return MotorMultiagente(self._rag, llm, top_k=top_k)

    def _verificador(self, gravador: Gravador) -> VerificadorEntrada | None:
        if not self._com_guardrail:
            return None
        from sentinela.infrastructure.security import verificar_injecao

        llm = LlmGravado(
            self._llm_guardrail,
            MODELO_GUARDRAIL,
            gravador,
            self._ritmo,
            self._langfuse,
            guardrail=True,
        )

        def verificar(*textos: str | None, nomes: Sequence[str] = ()) -> None:
            verificar_injecao(*textos, nomes=nomes, llm=llm)

        return verificar

    def __call__(
        self, arquitetura: str, repositorio: RepositorioDoCaso, gravador: Gravador
    ) -> ServicoClinico:
        motor = self._motor(arquitetura, gravador)
        return ServicoClinico(repositorio, motor, self._verificador(gravador))


def _conectar_langfuse(settings: SentinelaSettings) -> Langfuse:
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        raise SystemExit(
            "Langfuse sem chaves: preencha LANGFUSE_PUBLIC_KEY e LANGFUSE_SECRET_KEY no .env "
            "(Langfuse Cloud > projeto > Settings > API Keys) ou rode com --sem-langfuse."
        )
    cliente = Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )
    if not cliente.auth_check():
        raise SystemExit(f"Langfuse recusou as chaves em {settings.langfuse_host}.")
    return cliente


def _argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--arquiteturas",
        nargs="+",
        default=list(ARQUITETURAS),
        choices=[*ARQUITETURAS, "simulado"],
    )
    parser.add_argument("--casos", nargs="+", help="Ids dos casos (padrão: todos).")
    parser.add_argument("--repeticoes", type=int, default=1)
    parser.add_argument(
        "--rag",
        choices=("memoria", "real"),
        default="memoria",
        help="memoria: embedding simples, sem Colab. real: pgvector + Colab.",
    )
    parser.add_argument("--modelo", help="Modelo Gemini (padrão: GEMINI_MODEL do .env).")
    parser.add_argument("--sem-guardrail", action="store_true")
    parser.add_argument("--timeout", type=float, default=300.0, help="Segundos por caso.")
    parser.add_argument(
        "--intervalo", type=float, default=0.0, help="Segundos mínimos entre chamadas aos modelos."
    )
    parser.add_argument("--refazer-falhas", action="store_true")
    parser.add_argument(
        "--saida", type=Path, default=PROJECT_ROOT / "resultados" / "benchmark.jsonl"
    )
    parser.add_argument(
        "--dataset", type=Path, default=PROJECT_ROOT / "data" / "eval_dataset" / "casos_base.json"
    )
    parser.add_argument("--sem-langfuse", action="store_true", help="Não envia traces.")
    parser.add_argument(
        "--dataset-langfuse", default="sentinela-casos", help="Nome do dataset no Langfuse."
    )
    parser.add_argument("--sessao", help="Sessão no Langfuse (padrão: nome do arquivo de saída).")
    parser.add_argument("--so-resumo", action="store_true", help="Não roda; só refaz as tabelas.")
    return parser.parse_args()


def main() -> None:
    args = _argumentos()
    dataset = carregar_dataset(args.dataset)
    if not args.so_resumo:
        settings = load_settings()
        modelo = args.modelo or settings.gemini_model
        langfuse = None if args.sem_langfuse else _conectar_langfuse(settings)
        rastreador = (
            RastreadorLangfuse(
                langfuse, args.sessao or args.saida.stem, args.dataset_langfuse, dataset
            )
            if langfuse
            else None
        )
        fabrica = Fabrica(
            settings,
            _rag(args.rag, settings),
            modelo,
            Ritmo(args.intervalo),
            com_guardrail=not args.sem_guardrail,
            langfuse=langfuse,
        )
        contexto = {"modelo": modelo, "rag": args.rag, "guardrail": not args.sem_guardrail}
        try:
            for _ in executar_benchmark(
                dataset,
                args.arquiteturas,
                fabrica,
                args.saida,
                repeticoes=args.repeticoes,
                casos=args.casos,
                timeout_s=args.timeout,
                refazer_falhas=args.refazer_falhas,
                contexto=contexto,
                rastreador=rastreador,
            ):
                pass
        finally:
            if langfuse is not None:
                langfuse.flush()

    linhas = resumir(ler_registros(args.saida), dataset)
    csv_saida, md_saida = args.saida.with_suffix(".csv"), args.saida.with_suffix(".md")
    escrever_resumo(linhas, csv_saida, md_saida)
    if linhas:
        erros = tabela_de_erros_graves(ler_registros(args.saida), dataset)
        md_saida.write_text(md_saida.read_text(encoding="utf-8") + "\n" + erros, encoding="utf-8")
    print(f"\nResumo: {md_saida}\n")
    print(md_saida.read_text(encoding="utf-8") if linhas else "Nenhuma execução gravada.")


if __name__ == "__main__":
    main()
