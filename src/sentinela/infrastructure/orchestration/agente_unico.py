"""Arquitetura 2: Agente Único (ReAct + Reflexão).

Um só LLM, com todas as ferramentas e todos os papéis (triagem, farmácia e segurança) no
mesmo contexto, decide sozinho o que consultar. Quando tem uma resposta, chama a
ferramenta `responder`; uma autoavaliação confere o rascunho e pode devolvê-lo para
correção. As mesmas travas de domínio das outras arquiteturas valem na finalização:
posição na fila calculada por regra e reserva só de item disponível em estoque.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Annotated, Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sentinela.application.ports import ClinicalMcpReadPort, NormativeRagPort
from sentinela.domain.entities import (
    ExtracaoTriagem,
    FichaTecnicaTriagem,
    HistoricoPaciente,
)
from sentinela.domain.exceptions import ValidacaoClinicaError
from sentinela.domain.value_objects import CorManchester
from sentinela.infrastructure.llm.schemas_llm import (
    AlertaSegurancaSchema,
    AnaliseMedicamentosSchema,
    DecisaoTriagemFilaSchema,
    ParecerSegurancaSchema,
)
from sentinela.infrastructure.llm.specialists import calcular_posicao_fila_sugerida
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    isolar_ficha_tecnica_xml,
    sanitizar_texto_para_xml,
)
from sentinela.infrastructure.orchestration.fases import (
    EstadoPrescricao,
    EstadoTriagem,
    exigir,
)
from sentinela.infrastructure.orchestration.ferramentas_agente import criar_ferramentas

NO_PREPARAR = "preparar"
NO_AGENTE = "agente"
NO_FERRAMENTAS = "ferramentas"
NO_COBRAR_RESPOSTA = "cobrar_resposta"
NO_REFLEXAO = "reflexao"
NO_FINALIZAR = "finalizar"
RESPONDER = "responder"

_SISTEMA = (
    "Você é o assistente de uma unidade de urgência e acumula três papéis: triagem pelo "
    "Protocolo de Manchester, farmácia (estoque, substitutos e reserva) e segurança do "
    "paciente (alergias, reações cruzadas, interações e contraindicações).\n"
    "Use as ferramentas para buscar o que precisar: histórico do paciente, fila, estoque, "
    "Protocolo de Manchester e bulário/diretrizes. Baseie-se só no que as ferramentas e a "
    "ficha mostrarem.\n"
    "NÃO emita diagnóstico, NÃO prescreva e NÃO defina conduta terapêutica. Suas propostas "
    "só valem depois da aprovação de um profissional.\n"
    f"Quando terminar, chame a ferramenta `{RESPONDER}` com a resposta completa.\n\n"
    + XML_SECURITY_SYSTEM_GUARDRAIL
)

_SISTEMA_REFLEXAO = (
    "Você revisa o rascunho de resposta de um assistente de urgência antes de ele ser "
    "mostrado à equipe. Confira, usando só a ficha e as consultas registradas:\n"
    "- a cor de Manchester é coerente com os discriminadores e sinais vitais;\n"
    "- alergias, medicações em uso, comorbidades e grupos de risco viraram alertas ou "
    "pontos de atenção quando relevantes;\n"
    "- substitutos e reserva apontam para itens existentes e disponíveis no estoque;\n"
    "- não há diagnóstico, prescrição nem conduta terapêutica.\n"
    "Aprove se estiver correto. Se não, aponte objetivamente o que corrigir.\n\n"
    + XML_SECURITY_SYSTEM_GUARDRAIL
)


# --------------------------------------------------------------------- schemas do agente
class _RespostaBase(BaseModel):
    model_config = ConfigDict(extra="ignore")

    alertas: list[AlertaSegurancaSchema] = Field(
        default_factory=list,
        description="Alertas de alergia, reação cruzada, interação ou contraindicação.",
    )
    resumo_seguranca: str = Field(
        description="Resumo objetivo da checagem de segurança, sem diagnóstico nem conduta."
    )
    pontos_atencao: list[str] = Field(
        default_factory=list, description="Pontos para a equipe conferir."
    )


class RespostaTriagemAgente(_RespostaBase):
    """Resposta final da fase de triagem."""

    sintomas_identificados: list[str] = Field(default_factory=list)
    medicacoes_citadas: list[str] = Field(default_factory=list)
    cor: CorManchester = Field(description="Cor de Manchester, da mais grave à menos grave.")
    fluxograma_manchester: str = Field(description="Fluxograma de Manchester aplicado.")
    discriminadores_positivos: list[str] = Field(default_factory=list)
    sinais_alerta_identificados: list[str] = Field(default_factory=list)
    justificativa_triagem: str = Field(description="Justificativa objetiva da cor.")
    justificativa_ordenacao_fila: str = Field(
        description="Por que o paciente fica nessa prioridade em relação à fila atual."
    )


class RespostaPrescricaoAgente(_RespostaBase):
    """Resposta final da fase de prescrição."""

    cobertura_por_faixa_resumo: str = Field(
        description="Resumo de disponibilidade, previsão de duração e consumo por faixa etária."
    )
    substitutos_sugeridos: list[str] = Field(
        default_factory=list,
        description="Princípios ativos disponíveis no estoque sugeridos como alternativa.",
    )
    medicamento_id_reserva: int | None = Field(
        default=None, description="Id do item de estoque a reservar, ou null."
    )
    motivo_reserva: str = Field(default="")
    observacoes_farmacia: str = Field(default="")


class ReflexaoSchema(BaseModel):
    """Veredito da autoavaliação."""

    model_config = ConfigDict(extra="ignore")

    aprovado: bool = Field(description="true se o rascunho pode seguir para a equipe.")
    critica: str = Field(default="", description="O que corrigir, quando não aprovado.")


# --------------------------------------------------------------------- estados
class EstadoAgenteTriagem(EstadoTriagem, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    passos: int
    reflexoes: int
    ultima_critica: str
    rascunho: dict[str, Any]


class EstadoAgentePrescricao(EstadoPrescricao, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    passos: int
    reflexoes: int
    ultima_critica: str
    rascunho: dict[str, Any]


# --------------------------------------------------------------------- auxiliares
def _unicos(itens: Sequence[str]) -> tuple[str, ...]:
    vistos: dict[str, str] = {}
    for item in itens:
        chave = item.strip().casefold()
        if chave and chave not in vistos:
            vistos[chave] = item.strip()
    return tuple(vistos.values())


def _vulneravel(ficha: FichaTecnicaTriagem) -> bool:
    """Mesmo critério do especialista de triagem para a posição na fila."""
    return bool(
        ficha.gestante_ou_puerpera
        or (ficha.idade is not None and (ficha.idade < 14 or ficha.idade >= 60))
    )


def _alergias_nao_informadas(
    ficha: FichaTecnicaTriagem, historico: HistoricoPaciente, status: str
) -> bool:
    sem_registro = not ficha.alergias_relatadas_triagem and not historico.alergias
    return status == "nao_informado" and not ficha.nega_alergias and sem_registro


def _ferramenta_responder(schema: type[BaseModel]) -> BaseTool:
    """Ferramenta só declarada ao modelo: a chamada dela é o rascunho da resposta final."""

    def _nao_executada(**_: Any) -> str:
        return ""

    return StructuredTool.from_function(
        func=_nao_executada,
        name=RESPONDER,
        description="Entrega a resposta final completa. Chame uma única vez ao terminar.",
        args_schema=schema,
    )


def _observacoes(mensagens: Sequence[AnyMessage]) -> str:
    """Resultados das ferramentas consultadas, para a autoavaliação."""
    blocos = [
        f'<consulta ferramenta="{m.name}">\n{m.content}\n</consulta>'
        for m in mensagens
        if isinstance(m, ToolMessage) and m.name != RESPONDER
    ]
    return "<consultas_realizadas>\n" + "\n".join(blocos) + "\n</consultas_realizadas>"


def _ponto_reflexao_pendente(state: dict[str, Any]) -> list[str]:
    critica = state.get("ultima_critica")
    if not critica:
        return []
    return [f"A autoavaliação não aprovou a resposta após as correções: {critica}"]


# --------------------------------------------------------------------- nós do ciclo
def _no_agente(
    modelo: BaseChatModel,
    ferramentas: Sequence[BaseTool],
    responder: BaseTool,
    max_passos: int,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    livre = modelo.bind_tools([*ferramentas, responder])
    forcado = modelo.bind_tools([responder], tool_choice=RESPONDER)

    def no(state: dict[str, Any]) -> dict[str, Any]:
        passos = state.get("passos", 0)
        escolhido = forcado if passos >= max_passos else livre
        resposta = escolhido.invoke([SystemMessage(_SISTEMA), *state["messages"]])
        return {"messages": [resposta], "passos": passos + 1}

    return no


def _rotear_agente(state: dict[str, Any]) -> str:
    ultima = state["messages"][-1]
    chamadas = ultima.tool_calls if isinstance(ultima, AIMessage) else []
    if any(c["name"] == RESPONDER for c in chamadas):
        return NO_REFLEXAO
    return NO_FERRAMENTAS if chamadas else NO_COBRAR_RESPOSTA


def _no_cobrar_resposta(max_passos: int) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def no(state: dict[str, Any]) -> dict[str, Any]:
        aviso = HumanMessage(f"Entregue a resposta chamando a ferramenta `{RESPONDER}`.")
        return {"messages": [aviso], "passos": max_passos}

    return no


def _no_reflexao(
    modelo: BaseChatModel,
    schema: type[BaseModel],
    contexto: Callable[[dict[str, Any]], str],
    max_reflexoes: int,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    revisor = modelo.with_structured_output(ReflexaoSchema)

    def devolver(ultima: AIMessage, critica: str, reflexoes: int) -> dict[str, Any]:
        texto = f"Revisão: {critica} Corrija e chame `{RESPONDER}` de novo."
        respostas = [
            ToolMessage(
                content=texto if c["name"] == RESPONDER else "Não executada.",
                tool_call_id=c["id"],
                name=c["name"],
            )
            for c in ultima.tool_calls
        ]
        return {"messages": respostas, "reflexoes": reflexoes, "ultima_critica": critica}

    def no(state: dict[str, Any]) -> dict[str, Any]:
        ultima: AIMessage = state["messages"][-1]
        rascunho = next(c["args"] for c in ultima.tool_calls if c["name"] == RESPONDER)
        reflexoes = state.get("reflexoes", 0)

        try:
            schema.model_validate(rascunho)
        except ValidationError as erro:
            if reflexoes >= max_reflexoes:
                raise ValidacaoClinicaError(
                    "O agente não entregou uma resposta no formato esperado."
                ) from erro
            return devolver(ultima, f"Resposta fora do formato: {erro}.", reflexoes + 1)

        if reflexoes >= max_reflexoes:
            return {"rascunho": rascunho}

        prompt = "\n\n".join(
            [
                contexto(state),
                _observacoes(state["messages"]),
                "<rascunho>"
                + sanitizar_texto_para_xml(json.dumps(rascunho, ensure_ascii=False))
                + "</rascunho>",
            ]
        )
        veredito = revisor.invoke([SystemMessage(_SISTEMA_REFLEXAO), HumanMessage(prompt)])
        if veredito.aprovado:
            return {"rascunho": rascunho, "reflexoes": reflexoes + 1, "ultima_critica": ""}
        return devolver(ultima, veredito.critica.strip(), reflexoes + 1)

    return no


def _rotear_reflexao(state: dict[str, Any]) -> str:
    return NO_FINALIZAR if state.get("rascunho") is not None else NO_AGENTE


def _montar(
    estado: type,
    *,
    modelo: BaseChatModel,
    mcp: ClinicalMcpReadPort,
    rag: NormativeRagPort,
    schema: type[BaseModel],
    preparar: Callable[[dict[str, Any]], dict[str, Any]],
    contexto: Callable[[dict[str, Any]], str],
    finalizar: Callable[[dict[str, Any]], dict[str, Any]],
    max_passos: int,
    max_reflexoes: int,
    top_k: int,
) -> CompiledStateGraph:
    ferramentas = criar_ferramentas(mcp, rag, top_k=top_k)
    responder = _ferramenta_responder(schema)

    grafo = StateGraph(estado)
    grafo.add_node(NO_PREPARAR, preparar)
    grafo.add_node(NO_AGENTE, _no_agente(modelo, ferramentas, responder, max_passos))
    grafo.add_node(NO_FERRAMENTAS, ToolNode(ferramentas))
    grafo.add_node(NO_COBRAR_RESPOSTA, _no_cobrar_resposta(max_passos))
    grafo.add_node(NO_REFLEXAO, _no_reflexao(modelo, schema, contexto, max_reflexoes))
    grafo.add_node(NO_FINALIZAR, finalizar)

    grafo.add_edge(START, NO_PREPARAR)
    grafo.add_edge(NO_PREPARAR, NO_AGENTE)
    grafo.add_conditional_edges(
        NO_AGENTE,
        _rotear_agente,
        {
            NO_FERRAMENTAS: NO_FERRAMENTAS,
            NO_REFLEXAO: NO_REFLEXAO,
            NO_COBRAR_RESPOSTA: NO_COBRAR_RESPOSTA,
        },
    )
    grafo.add_edge(NO_FERRAMENTAS, NO_AGENTE)
    grafo.add_edge(NO_COBRAR_RESPOSTA, NO_AGENTE)
    grafo.add_conditional_edges(
        NO_REFLEXAO, _rotear_reflexao, {NO_FINALIZAR: NO_FINALIZAR, NO_AGENTE: NO_AGENTE}
    )
    grafo.add_edge(NO_FINALIZAR, END)
    return grafo.compile()


# --------------------------------------------------------------------- fase 1: triagem
def _contexto_triagem(state: dict[str, Any]) -> str:
    ficha: FichaTecnicaTriagem = exigir(state, "ficha")
    status = state.get("alergias_status") or "nao_informado"
    return (
        isolar_ficha_tecnica_xml(ficha)
        + f"\n<alergias_status>{sanitizar_texto_para_xml(status)}</alergias_status>"
    )


def _preparar_triagem(state: dict[str, Any]) -> dict[str, Any]:
    ficha: FichaTecnicaTriagem = exigir(state, "ficha")
    tarefa = (
        "Tarefa: classifique o risco desta ficha pelo Protocolo de Manchester e faça a "
        f"checagem de segurança do paciente {ficha.paciente_token} (histórico, alergias, "
        "medicações e grupos de risco). Consulte a fila para justificar a prioridade. "
        "Não altere a fila: a posição é calculada pelo sistema."
    )
    return {"messages": [HumanMessage(_contexto_triagem(state) + "\n\n" + tarefa)]}


def _finalizar_triagem(
    mcp: ClinicalMcpReadPort,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def no(state: dict[str, Any]) -> dict[str, Any]:
        ficha: FichaTecnicaTriagem = exigir(state, "ficha")
        resposta = RespostaTriagemAgente.model_validate(exigir(state, "rascunho"))
        status = state.get("alergias_status") or "nao_informado"
        historico = mcp.consultar_historico_paciente(ficha.paciente_token)

        extracao = ExtracaoTriagem(
            sintomas_identificados=_unicos(
                [*resposta.sintomas_identificados, ficha.queixa_principal]
            ),
            medicacoes_citadas=_unicos([*resposta.medicacoes_citadas, *ficha.medicacoes_relatadas]),
        )
        decisao = DecisaoTriagemFilaSchema(
            cor=resposta.cor,
            fluxograma_manchester=resposta.fluxograma_manchester,
            discriminadores_positivos=resposta.discriminadores_positivos,
            sinais_alerta_identificados=resposta.sinais_alerta_identificados,
            justificativa_triagem=resposta.justificativa_triagem,
            justificativa_ordenacao_fila=resposta.justificativa_ordenacao_fila,
        )
        posicao = calcular_posicao_fila_sugerida(
            resposta.cor, mcp.listar_fila_atendimento(), vulneravel=_vulneravel(ficha)
        )
        triagem = decisao.to_domain(
            paciente_token=ficha.paciente_token,
            escopo_aplicado=ficha.inferir_escopo_manchester(),
            extracao_triagem=extracao,
            posicao_fila_sugerida=posicao,
        )
        parecer = ParecerSegurancaSchema(
            alertas=resposta.alertas,
            resumo_seguranca_triagem=resposta.resumo_seguranca,
            pontos_atencao=[*resposta.pontos_atencao, *_ponto_reflexao_pendente(state)],
        ).to_domain(
            paciente_token=ficha.paciente_token,
            historico=historico,
            alergias_nao_informadas=_alergias_nao_informadas(ficha, historico, status),
        )
        return {"triagem": triagem, "parecer": parecer}

    return no


def build_agente_unico_triagem(
    modelo: BaseChatModel,
    mcp: ClinicalMcpReadPort,
    rag: NormativeRagPort,
    *,
    max_passos: int = 8,
    max_reflexoes: int = 2,
    top_k: int = 5,
) -> CompiledStateGraph:
    """Fase 1: preparar -> (agente <-> ferramentas)* -> reflexão -> finalizar."""
    return _montar(
        EstadoAgenteTriagem,
        modelo=modelo,
        mcp=mcp,
        rag=rag,
        schema=RespostaTriagemAgente,
        preparar=_preparar_triagem,
        contexto=_contexto_triagem,
        finalizar=_finalizar_triagem(mcp),
        max_passos=max_passos,
        max_reflexoes=max_reflexoes,
        top_k=top_k,
    )


# --------------------------------------------------------------------- fase 2: prescrição
def _contexto_prescricao(state: dict[str, Any]) -> str:
    ficha: FichaTecnicaTriagem = exigir(state, "ficha")
    medicamento: str = exigir(state, "medicamento_prescrito")
    status = state.get("alergias_status") or "nao_informado"
    return (
        f"<paciente_token>{sanitizar_texto_para_xml(ficha.paciente_token)}</paciente_token>\n"
        f"<medicamento_prescrito>{sanitizar_texto_para_xml(medicamento)}"
        "</medicamento_prescrito>\n"
        f"<quantidade>{state.get('quantidade') or 1}</quantidade>\n"
        f"<alergias_status>{sanitizar_texto_para_xml(status)}</alergias_status>"
    )


def _preparar_prescricao(state: dict[str, Any]) -> dict[str, Any]:
    tarefa = (
        "Tarefa: o médico prescreveu o medicamento acima. Verifique o estoque, a previsão de "
        "duração e o consumo por faixa etária, sugira substitutos "
        "disponíveis se houver falta ou risco, proponha "
        "a reserva (id do estoque) e faça a checagem de segurança do prescrito e dos "
        "substitutos contra o histórico do paciente e o bulário."
    )
    return {"messages": [HumanMessage(_contexto_prescricao(state) + "\n\n" + tarefa)]}


def _finalizar_prescricao(
    mcp: ClinicalMcpReadPort,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def no(state: dict[str, Any]) -> dict[str, Any]:
        ficha: FichaTecnicaTriagem = exigir(state, "ficha")
        medicamento: str = exigir(state, "medicamento_prescrito").strip()
        quantidade = state.get("quantidade") or 1
        resposta = RespostaPrescricaoAgente.model_validate(exigir(state, "rascunho"))
        status = state.get("alergias_status") or "nao_informado"
        historico = mcp.consultar_historico_paciente(ficha.paciente_token)

        estoque = mcp.verificar_estoque_e_demanda()
        chave = medicamento.casefold()
        prescrito = next(
            (i for i in estoque if i.principio_ativo.strip().casefold() == chave), None
        )
        analise = AnaliseMedicamentosSchema(
            cobertura_por_faixa_resumo=resposta.cobertura_por_faixa_resumo,
            substitutos_sugeridos=resposta.substitutos_sugeridos,
            medicamento_id_reserva=resposta.medicamento_id_reserva,
            motivo_reserva=resposta.motivo_reserva,
            observacoes_farmacia=resposta.observacoes_farmacia,
        ).to_domain(
            medicamento_prescrito=medicamento,
            estoque_do_prescrito=prescrito,
            estoque_disponivel_por_id={
                i.medicamento_id: i for i in estoque if i.disponivel >= quantidade
            },
            quantidade=quantidade,
        )
        parecer = ParecerSegurancaSchema(
            alertas=resposta.alertas,
            resumo_seguranca_triagem=resposta.resumo_seguranca,
            pontos_atencao=[*resposta.pontos_atencao, *_ponto_reflexao_pendente(state)],
        ).to_domain(
            paciente_token=ficha.paciente_token,
            historico=historico,
            alergias_nao_informadas=_alergias_nao_informadas(ficha, historico, status),
        )
        return {"analise_medicamentos": analise, "parecer": parecer}

    return no


def build_agente_unico_prescricao(
    modelo: BaseChatModel,
    mcp: ClinicalMcpReadPort,
    rag: NormativeRagPort,
    *,
    max_passos: int = 8,
    max_reflexoes: int = 2,
    top_k: int = 5,
) -> CompiledStateGraph:
    """Fase 2: preparar -> (agente <-> ferramentas)* -> reflexão -> finalizar."""
    return _montar(
        EstadoAgentePrescricao,
        modelo=modelo,
        mcp=mcp,
        rag=rag,
        schema=RespostaPrescricaoAgente,
        preparar=_preparar_prescricao,
        contexto=_contexto_prescricao,
        finalizar=_finalizar_prescricao(mcp),
        max_passos=max_passos,
        max_reflexoes=max_reflexoes,
        top_k=top_k,
    )
