"""Cenários e respostas falsas compartilhados pelos testes das arquiteturas."""

from __future__ import annotations

from typing import Any

from sentinela.controllers.http.schemas import EstoqueItemOut, HistoricoOut
from sentinela.domain.entities import FichaTecnicaTriagem
from sentinela.domain.value_objects import CorManchester, GravidadeAlerta, TipoAlertaClinico
from sentinela.infrastructure.llm.schemas_llm import (
    AlertaSegurancaSchema,
    AnaliseMedicamentosSchema,
    DecisaoTriagemFilaSchema,
    ExtracaoTriagemSchema,
    ParecerSegurancaSchema,
)
from sentinela.infrastructure.orchestration.supervisor import RoteamentoSupervisorSchema
from tests.fakes import FakeStructuredLlm

TOKEN = "PAC-0002"

ALERTA_ALERGIA = AlertaSegurancaSchema(
    tipo=TipoAlertaClinico.ALERGIA,
    gravidade=GravidadeAlerta.ALTA,
    titulo="Alergia a dipirona registrada",
    descricao="Histórico registra alergia a dipirona.",
    medicamentos_envolvidos=["dipirona"],
    conduta_recomendada="Confirmar alergia antes de dispensar.",
)


def llm_fake(
    *,
    cor: CorManchester = CorManchester.AMARELO,
    alertas: list[AlertaSegurancaSchema] | None = None,
    reserva_id: int | None = None,
    substitutos: list[str] | None = None,
    revisar: bool = True,
) -> FakeStructuredLlm:
    return FakeStructuredLlm(
        respostas={
            RoteamentoSupervisorSchema: RoteamentoSupervisorSchema(
                revisar_seguranca=revisar,
                justificativa="Decisão do supervisor no teste.",
            ),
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


def ficha_dominio(**alteracoes: Any) -> FichaTecnicaTriagem:
    base: dict[str, Any] = {
        "paciente_token": TOKEN,
        "queixa_principal": "Dor abdominal há 6 horas",
        "idade": 40,
    }
    base.update(alteracoes)
    return FichaTecnicaTriagem(**base)


def historico_out(**alteracoes: Any) -> HistoricoOut:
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


def estoque_out(medicamento_id: int, principio: str, disponivel: int = 10) -> EstoqueItemOut:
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


def nos_executados(grafo: Any, entrada: dict[str, Any]) -> list[str]:
    return [next(iter(passo)) for passo in grafo.stream(entrada, stream_mode="updates")]
