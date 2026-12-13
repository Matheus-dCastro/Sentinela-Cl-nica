"""Agente único: ciclo ReAct com ferramentas nativas, reflexão e travas de domínio."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from sentinela.controllers.http.app import criar_app
from sentinela.domain.entities import (
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
)
from sentinela.domain.value_objects import CorManchester, TipoAlertaClinico
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.infrastructure.orchestration import (
    build_agente_unico_prescricao,
    build_agente_unico_triagem,
)
from sentinela.infrastructure.orchestration.agente_unico import (
    NO_AGENTE,
    NO_FERRAMENTAS,
    NO_FINALIZAR,
    NO_PREPARAR,
    NO_REFLEXAO,
    RESPONDER,
    ReflexaoSchema,
)
from sentinela.infrastructure.rag.pgvector_repository import InMemoryNormativeRagRepository
from sentinela.main.api_factory import criar_servico
from sentinela.main.motor_agente_unico import MotorAgenteUnico
from tests.fakes import FakeChatComFerramentas, FakeClinicalMcp
from tests.unit.orchestration.cenarios import ALERTA_ALERGIA, TOKEN, ficha_dominio

APROVADO = ReflexaoSchema(aprovado=True)

RESPOSTA_TRIAGEM: dict[str, Any] = {
    "sintomas_identificados": ["dor abdominal"],
    "medicacoes_citadas": [],
    "cor": "AMARELO",
    "fluxograma_manchester": "Dor abdominal em adulto",
    "discriminadores_positivos": ["dor moderada"],
    "sinais_alerta_identificados": [],
    "justificativa_triagem": "Dor moderada sem sinais de choque.",
    "justificativa_ordenacao_fila": "Atrás dos casos mais graves.",
    "alertas": [ALERTA_ALERGIA.model_dump(mode="json")],
    "resumo_seguranca": "Alergia a dipirona registrada.",
    "pontos_atencao": [],
}

RESPOSTA_PRESCRICAO: dict[str, Any] = {
    "cobertura_por_faixa_resumo": "Dipirona em falta; paracetamol cobre 10 dias.",
    "substitutos_sugeridos": ["paracetamol"],
    "medicamento_id_reserva": 8,
    "motivo_reserva": "Substituto disponível.",
    "observacoes_farmacia": "",
    "alertas": [ALERTA_ALERGIA.model_dump(mode="json")],
    "resumo_seguranca": "Paciente alérgico ao prescrito.",
    "pontos_atencao": ["Confirmar a troca com o médico."],
}

ESTOQUE = [
    ItemEstoqueMedicamento(7, "dipirona", "comprimido 500 mg", 0, 0, 5, True),
    ItemEstoqueMedicamento(8, "paracetamol", "comprimido 500 mg", 10, 10, 2, False),
]


def _ai(*chamadas: tuple[str, dict[str, Any]]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": nome, "args": args, "id": f"c{i}-{nome}", "type": "tool_call"}
            for i, (nome, args) in enumerate(chamadas)
        ],
    )


def _responder(**alteracoes: Any) -> AIMessage:
    return _ai((RESPONDER, {**RESPOSTA_TRIAGEM, **alteracoes}))


def _rodar(grafo: Any, entrada: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    nos: list[str] = []
    final: dict[str, Any] = {}
    for modo, dado in grafo.stream(entrada, stream_mode=["updates", "values"]):
        if modo == "updates":
            nos.extend(dado)
        else:
            final = dado
    return nos, final


def _triagem(
    rag: InMemoryNormativeRagRepository,
    modelo: FakeChatComFerramentas,
    mcp: FakeClinicalMcp | None = None,
    **opcoes: Any,
) -> Any:
    return build_agente_unico_triagem(modelo, mcp or FakeClinicalMcp(), rag, **opcoes)


ENTRADA_TRIAGEM: dict[str, Any] = {"ficha": ficha_dominio(), "alergias_status": "possui"}


# ------------------------------------------------------------------ fase 1: triagem
def test_ciclo_react_consulta_ferramentas_e_entrega(rag: InMemoryNormativeRagRepository) -> None:
    mcp = FakeClinicalMcp(
        historicos={TOKEN: HistoricoPaciente(paciente_token=TOKEN, alergias=("dipirona",))},
        fila=[ItemFilaAtendimento("PAC-0100", CorManchester.VERMELHO, posicao_atual=1)],
    )
    modelo = FakeChatComFerramentas(
        respostas=[
            _ai(("consultar_historico_paciente", {"paciente_token": TOKEN})),
            _ai(("buscar_protocolo_manchester", {"consulta": "dor abdominal"})),
            _responder(),
        ],
        vereditos=[APROVADO],
    )

    nos, final = _rodar(_triagem(rag, modelo, mcp), ENTRADA_TRIAGEM)

    assert nos == [
        NO_PREPARAR,
        NO_AGENTE,
        NO_FERRAMENTAS,
        NO_AGENTE,
        NO_FERRAMENTAS,
        NO_AGENTE,
        NO_REFLEXAO,
        NO_FINALIZAR,
    ]
    assert final["triagem"].cor == CorManchester.AMARELO
    assert final["triagem"].proposta_fila.posicao_sugerida == 2
    assert final["parecer"].alertas[0].tipo == TipoAlertaClinico.ALERGIA

    historico_msg = next(
        m for m in final["messages"] if isinstance(m, ToolMessage) and "historico" in m.name
    )
    assert "dipirona" in historico_msg.content
    assert "possui" in historico_msg.content
    assert "<consultas_realizadas>" in modelo.revisoes[0][-1].content


def test_reflexao_devolve_o_rascunho_para_correcao(rag: InMemoryNormativeRagRepository) -> None:
    modelo = FakeChatComFerramentas(
        respostas=[_responder(cor="VERDE"), _responder(cor="AMARELO")],
        vereditos=[ReflexaoSchema(aprovado=False, critica="Cor incoerente com a dor."), APROVADO],
    )

    nos, final = _rodar(_triagem(rag, modelo), ENTRADA_TRIAGEM)

    assert nos.count(NO_REFLEXAO) == 2
    assert final["triagem"].cor == CorManchester.AMARELO
    devolucao = modelo.recebidas[1][-1]
    assert isinstance(devolucao, ToolMessage)
    assert "Cor incoerente" in devolucao.content
    assert not any("autoavaliação" in p for p in final["parecer"].pontos_atencao)


def test_limite_de_reflexoes_aceita_e_avisa_a_equipe(rag: InMemoryNormativeRagRepository) -> None:
    modelo = FakeChatComFerramentas(
        respostas=[_responder(), _responder()],
        vereditos=[ReflexaoSchema(aprovado=False, critica="Faltou checar a fila.")],
    )

    _, final = _rodar(_triagem(rag, modelo, max_reflexoes=1), ENTRADA_TRIAGEM)

    assert len(modelo.revisoes) == 1
    assert any("Faltou checar a fila" in p for p in final["parecer"].pontos_atencao)


def test_resposta_fora_do_formato_volta_sem_gastar_reflexao(
    rag: InMemoryNormativeRagRepository,
) -> None:
    modelo = FakeChatComFerramentas(
        respostas=[_responder(cor="ROXO"), _responder()],
        vereditos=[APROVADO],
    )

    _, final = _rodar(_triagem(rag, modelo), ENTRADA_TRIAGEM)

    assert len(modelo.revisoes) == 1
    assert "fora do formato" in modelo.recebidas[1][-1].content
    assert final["triagem"].cor == CorManchester.AMARELO


def test_resposta_em_texto_e_cobrada_e_forca_o_responder(
    rag: InMemoryNormativeRagRepository,
) -> None:
    modelo = FakeChatComFerramentas(
        respostas=[AIMessage(content="Parece amarelo."), _responder()],
        vereditos=[APROVADO],
    )

    _rodar(_triagem(rag, modelo), ENTRADA_TRIAGEM)

    assert modelo.escolhas == [None, RESPONDER]


def test_limite_de_passos_forca_o_responder(rag: InMemoryNormativeRagRepository) -> None:
    consulta = ("listar_fila_atendimento", {})
    modelo = FakeChatComFerramentas(
        respostas=[_ai(consulta), _ai(consulta), _responder()],
        vereditos=[APROVADO],
    )

    _rodar(_triagem(rag, modelo, max_passos=2), ENTRADA_TRIAGEM)

    assert modelo.escolhas == [None, None, RESPONDER]


# ------------------------------------------------------------------ fase 2: prescrição
def _prescricao(rag: InMemoryNormativeRagRepository, modelo: FakeChatComFerramentas) -> Any:
    return build_agente_unico_prescricao(modelo, FakeClinicalMcp(estoque=list(ESTOQUE)), rag)


ENTRADA_PRESCRICAO: dict[str, Any] = {
    "ficha": ficha_dominio(),
    "medicamento_prescrito": "dipirona",
    "alergias_status": "possui",
}


def test_prescricao_consulta_estoque_e_propoe_substituto(
    rag: InMemoryNormativeRagRepository,
) -> None:
    modelo = FakeChatComFerramentas(
        respostas=[
            _ai(("verificar_estoque_e_demanda", {})),
            _ai((RESPONDER, RESPOSTA_PRESCRICAO)),
        ],
        vereditos=[APROVADO],
    )

    _, final = _rodar(_prescricao(rag, modelo), ENTRADA_PRESCRICAO)

    analise = final["analise_medicamentos"]
    assert analise.estoque_do_prescrito.medicamento_id == 7
    assert analise.disponivel_em_estoque is False
    assert analise.substitutos_sugeridos == ("paracetamol",)
    assert analise.proposta_reserva.medicamento_id == 8
    assert analise.proposta_reserva.eh_substituto is True
    estoque_msg = next(m for m in final["messages"] if isinstance(m, ToolMessage))
    assert 'principio_ativo="paracetamol"' in estoque_msg.content


def test_reserva_inventada_pelo_agente_e_descartada(rag: InMemoryNormativeRagRepository) -> None:
    modelo = FakeChatComFerramentas(
        respostas=[_ai((RESPONDER, {**RESPOSTA_PRESCRICAO, "medicamento_id_reserva": 999}))],
        vereditos=[APROVADO],
    )

    _, final = _rodar(_prescricao(rag, modelo), ENTRADA_PRESCRICAO)

    assert final["analise_medicamentos"].proposta_reserva is None


# ------------------------------------------------------------------ integração com a API
def test_api_com_agente_unico_propoe_e_so_grava_apos_aprovacao(
    rag: InMemoryNormativeRagRepository,
) -> None:
    modelo = FakeChatComFerramentas(respostas=[_responder()], vereditos=[APROVADO])
    client = TestClient(
        criar_app(
            criar_servico(RepositorioEmMemoria(), MotorAgenteUnico(rag, modelo)), modo="teste"
        )
    )

    resposta = client.post(
        "/triagens",
        json={"paciente_token": TOKEN, "queixa_principal": "Dor abdominal há 6 horas", "idade": 40},
    )
    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["proposta"]["cor"] == "AMARELO"
    assert [a["tipo"] for a in corpo["proposta"]["alertas"]] == ["ALERGIA"]
    assert client.get("/fila").json() == []

    aprovacao = client.post(
        f"/triagens/{corpo['triagem_id']}/fila",
        json={"acao": "APROVAR", "responsavel": "enf. Ana"},
    )
    assert aprovacao.status_code == 200, aprovacao.text
    assert len(client.get("/fila").json()) == 1
