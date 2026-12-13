"""Workflow fixo: grafos das fases 1 e 2 e o motor no contrato `MotorClinico` da API."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinela.controllers.http.app import criar_app
from sentinela.controllers.http.schemas import (
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
)
from sentinela.domain.entities import (
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
)
from sentinela.domain.value_objects import CorManchester, GravidadeAlerta, TipoAlertaClinico
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.infrastructure.llm.schemas_llm import (
    AlertaSegurancaSchema,
    AnaliseMedicamentosSchema,
    DecisaoTriagemFilaSchema,
    ExtracaoTriagemSchema,
    ParecerSegurancaSchema,
)
from sentinela.infrastructure.llm.specialists import (
    MedicamentosSpecialist,
    SegurancaParecerSpecialist,
    TriagemFilaSpecialist,
)
from sentinela.infrastructure.orchestration import (
    build_workflow_fixo_prescricao,
    build_workflow_fixo_triagem,
)
from sentinela.infrastructure.orchestration.fases import (
    NO_MEDICAMENTOS,
    NO_SEGURANCA_PRESCRICAO,
    NO_SEGURANCA_TRIAGEM,
    NO_TRIAGEM_FILA,
)
from sentinela.infrastructure.rag.pgvector_repository import InMemoryNormativeRagRepository
from sentinela.main.api_factory import criar_servico
from sentinela.main.motor_workflow_fixo import MotorWorkflowFixo
from tests.fakes import FakeClinicalMcp, FakeStructuredLlm

TOKEN = "PAC-0002"

ALERTA_ALERGIA = AlertaSegurancaSchema(
    tipo=TipoAlertaClinico.ALERGIA,
    gravidade=GravidadeAlerta.ALTA,
    titulo="Alergia a dipirona registrada",
    descricao="Histórico registra alergia a dipirona.",
    medicamentos_envolvidos=["dipirona"],
    conduta_recomendada="Confirmar alergia antes de dispensar.",
)


def _llm(
    *,
    cor: CorManchester = CorManchester.AMARELO,
    alertas: list[AlertaSegurancaSchema] | None = None,
    reserva_id: int | None = None,
    substitutos: list[str] | None = None,
) -> FakeStructuredLlm:
    return FakeStructuredLlm(
        respostas={
            ExtracaoTriagemSchema: ExtracaoTriagemSchema(
                sintomas_identificados=["dor abdominal"],
                medicacoes_citadas=[],
                sinais_alerta_triagem=[],
                observacoes_triagem="",
            ),
            DecisaoTriagemFilaSchema: DecisaoTriagemFilaSchema(
                cor=cor,
                fluxograma_manchester="Dor abdominal em adulto",
                discriminadores_positivos=["dor moderada"],
                sinais_alerta_identificados=[],
                justificativa_triagem="Dor moderada sem sinais de choque.",
                justificativa_ordenacao_fila="Atrás dos casos mais graves.",
            ),
            ParecerSegurancaSchema: ParecerSegurancaSchema(
                alertas=alertas or [],
                resumo_seguranca_triagem="Sem impeditivos além dos alertas listados.",
                pontos_atencao=["Conferir alergias com o paciente."],
            ),
            AnaliseMedicamentosSchema: AnaliseMedicamentosSchema(
                cobertura_por_faixa_resumo="Estoque cobre a demanda dos próximos dias.",
                substitutos_sugeridos=substitutos or [],
                medicamento_id_reserva=reserva_id,
                motivo_reserva="Item disponível em estoque.",
                observacoes_farmacia="",
            ),
        }
    )


def _ficha_dominio(**alteracoes: Any) -> FichaTecnicaTriagem:
    base: dict[str, Any] = {
        "paciente_token": TOKEN,
        "queixa_principal": "Dor abdominal há 6 horas",
        "idade": 40,
    }
    base.update(alteracoes)
    return FichaTecnicaTriagem(**base)


def _historico(**alteracoes: Any) -> HistoricoOut:
    base: dict[str, Any] = {
        "paciente_token": TOKEN,
        "alergias_status": "possui",
        "alergias": ["dipirona"],
        "comorbidades": ["hipertensão"],
        "medicacoes_em_uso": ["losartana"],
        "atendimentos_previos": [],
        "gestante": False,
        "idoso_ou_vulneravel": False,
    }
    base.update(alteracoes)
    return HistoricoOut(**base)


def _estoque_out(medicamento_id: int, principio: str, disponivel: int = 10) -> EstoqueItemOut:
    return EstoqueItemOut(
        medicamento_id=medicamento_id,
        principio_ativo=principio,
        apresentacao="comprimido 500 mg",
        quantidade_estoque=disponivel,
        reservado=0,
        disponivel=disponivel,
        estoque_minimo=2,
        abaixo_do_minimo=disponivel < 2,
        consumo_por_faixa={"adulto": 3},
        media_diaria=1.0,
        dias_de_cobertura=float(disponivel),
    )


def _nos_executados(grafo: Any, entrada: dict[str, Any]) -> list[str]:
    return [next(iter(passo)) for passo in grafo.stream(entrada, stream_mode="updates")]


# ------------------------------------------------------------------ fase 1: triagem
def test_triagem_roda_triagem_e_depois_seguranca(rag: InMemoryNormativeRagRepository) -> None:
    mcp = FakeClinicalMcp()
    llm = _llm()
    grafo = build_workflow_fixo_triagem(
        TriagemFilaSpecialist(rag, mcp, llm), SegurancaParecerSpecialist(rag, mcp, llm)
    )
    assert _nos_executados(grafo, {"ficha": _ficha_dominio()}) == [
        NO_TRIAGEM_FILA,
        NO_SEGURANCA_TRIAGEM,
    ]
    assert llm.chamadas == [
        "ExtracaoTriagemSchema",
        "DecisaoTriagemFilaSchema",
        "ParecerSegurancaSchema",
    ]


def test_triagem_entrega_classificacao_e_parecer(rag: InMemoryNormativeRagRepository) -> None:
    mcp = FakeClinicalMcp(
        historicos={TOKEN: HistoricoPaciente(paciente_token=TOKEN, alergias=("dipirona",))},
        fila=[ItemFilaAtendimento("PAC-0100", CorManchester.VERMELHO, posicao_atual=1)],
    )
    llm = _llm(alertas=[ALERTA_ALERGIA])
    grafo = build_workflow_fixo_triagem(
        TriagemFilaSpecialist(rag, mcp, llm), SegurancaParecerSpecialist(rag, mcp, llm)
    )
    final = grafo.invoke({"ficha": _ficha_dominio(), "alergias_status": "possui"})

    assert final["triagem"].cor == CorManchester.AMARELO
    assert final["triagem"].proposta_fila.posicao_sugerida == 2
    assert final["parecer"].alertas[0].tipo == TipoAlertaClinico.ALERGIA
    assert final["parecer"].historico.alergias == ("dipirona",)


# ------------------------------------------------------------------ fase 2: prescrição
def test_prescricao_roda_medicamentos_e_depois_seguranca(
    rag: InMemoryNormativeRagRepository,
) -> None:
    mcp = FakeClinicalMcp(
        estoque=[
            ItemEstoqueMedicamento(
                medicamento_id=7,
                principio_ativo="paracetamol",
                apresentacao="comprimido 500 mg",
                quantidade_estoque=10,
                disponivel=10,
                estoque_minimo=2,
                abaixo_do_minimo=False,
            )
        ]
    )
    llm = _llm(reserva_id=7)
    grafo = build_workflow_fixo_prescricao(
        MedicamentosSpecialist(rag, mcp, llm), SegurancaParecerSpecialist(rag, mcp, llm)
    )
    entrada = {"ficha": _ficha_dominio(), "medicamento_prescrito": "paracetamol"}
    assert _nos_executados(grafo, entrada) == [NO_MEDICAMENTOS, NO_SEGURANCA_PRESCRICAO]

    final = grafo.invoke(entrada)
    assert final["analise_medicamentos"].proposta_reserva.medicamento_id == 7
    assert "paracetamol" in llm.prompts[-1]


def test_seguranca_da_prescricao_avalia_os_substitutos(
    rag: InMemoryNormativeRagRepository,
) -> None:
    mcp = FakeClinicalMcp()
    llm = _llm(substitutos=["ibuprofeno"])
    grafo = build_workflow_fixo_prescricao(
        MedicamentosSpecialist(rag, mcp, llm), SegurancaParecerSpecialist(rag, mcp, llm)
    )
    grafo.invoke({"ficha": _ficha_dominio(), "medicamento_prescrito": "dipirona"})
    assert "substituto: ibuprofeno" in llm.prompts[-1]


# ------------------------------------------------------------------ motor (contrato da API)
def test_motor_classificar_usa_os_dados_que_o_servico_leu(
    rag: InMemoryNormativeRagRepository,
) -> None:
    llm = _llm(cor=CorManchester.AMARELO, alertas=[ALERTA_ALERGIA])
    motor = MotorWorkflowFixo(rag, llm)
    fila = [
        ItemFilaOut(
            atendimento_id=1,
            posicao=1,
            paciente_token="PAC-0100",
            cor="LARANJA",
            tempo_espera_minutos=5,
            vulnerabilidade="",
        ),
        ItemFilaOut(
            atendimento_id=2,
            posicao=2,
            paciente_token="PAC-0101",
            cor="VERDE",
            tempo_espera_minutos=30,
            vulnerabilidade="",
        ),
    ]
    ficha = FichaIn(paciente_token=TOKEN, queixa_principal="Dor abdominal", idade=70)

    proposta = motor.classificar(ficha, _historico(), fila)

    assert proposta.cor == "AMARELO"
    assert proposta.tempo_alvo_minutos == 60
    assert proposta.posicao_sugerida == 2
    assert proposta.paciente_vulneravel is True
    assert proposta.vulnerabilidade == "idoso"
    assert [a.tipo for a in proposta.alertas] == ["ALERGIA"]
    assert "Dor moderada" in proposta.justificativa
    assert any("dipirona" in p for p in llm.prompts)


def test_motor_analisar_prescricao_mapeia_reserva_e_estoque(
    rag: InMemoryNormativeRagRepository,
) -> None:
    llm = _llm(alertas=[ALERTA_ALERGIA], reserva_id=8, substitutos=["paracetamol"])
    motor = MotorWorkflowFixo(rag, llm)
    estoque = [_estoque_out(7, "dipirona", disponivel=0), _estoque_out(8, "paracetamol")]

    analise = motor.analisar_prescricao(42, "dipirona", _historico(), estoque)

    assert analise.atendimento_id == 42
    assert analise.medicamento_prescrito == "dipirona"
    assert analise.estoque_do_prescrito is not None
    assert analise.estoque_do_prescrito.medicamento_id == 7
    assert analise.substitutos_sugeridos == ["paracetamol"]
    assert analise.reserva_proposta is not None
    assert analise.reserva_proposta.medicamento_id == 8
    assert analise.reserva_proposta.requer_aprovacao_humana is True
    assert [a.tipo for a in analise.alertas] == ["ALERGIA"]
    assert "Conferir alergias" in analise.parecer


def test_motor_nao_propoe_reserva_de_item_fora_do_estoque(
    rag: InMemoryNormativeRagRepository,
) -> None:
    motor = MotorWorkflowFixo(rag, _llm(reserva_id=999))
    analise = motor.analisar_prescricao(
        1, "paracetamol", _historico(), [_estoque_out(8, "paracetamol")]
    )
    assert analise.reserva_proposta is None


# ------------------------------------------------------------------ integração com a API
@pytest.fixture
def client_workflow(rag: InMemoryNormativeRagRepository) -> TestClient:
    servico = criar_servico(RepositorioEmMemoria(), MotorWorkflowFixo(rag, _llm()))
    return TestClient(criar_app(servico, modo="teste"))


def test_api_com_workflow_fixo_propoe_e_so_grava_apos_aprovacao(
    client_workflow: TestClient,
) -> None:
    resposta = client_workflow.post(
        "/triagens",
        json={"paciente_token": TOKEN, "queixa_principal": "Dor abdominal há 6 horas", "idade": 40},
    )
    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["status"] == "aguardando_aprovacao_fila"
    assert corpo["proposta"]["cor"] == "AMARELO"
    assert client_workflow.get("/fila").json() == []

    aprovacao = client_workflow.post(
        f"/triagens/{corpo['triagem_id']}/fila",
        json={"acao": "APROVAR", "responsavel": "enf. Ana"},
    )
    assert aprovacao.status_code == 200, aprovacao.text
    assert len(client_workflow.get("/fila").json()) == 1
