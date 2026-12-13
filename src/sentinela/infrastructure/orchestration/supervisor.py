"""Supervisor do multiagente: decide se o especialista de segurança precisa ser acionado.

A decisão combina regras clínicas obrigatórias (que o LLM não pode contornar) com o
julgamento do LLM nos casos em que nenhuma regra se aplica. Quando a revisão é
dispensada, o próprio supervisor registra um parecer sem alertas explicando o motivo.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from langgraph.graph import END
from pydantic import BaseModel, ConfigDict, Field

from sentinela.application.ports import ClinicalMcpReadPort
from sentinela.domain.entities import (
    AnaliseMedicamentos,
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ParecerSeguranca,
    ResultadoTriagemFila,
)
from sentinela.infrastructure.llm.gemini_adapter import StructuredLlmPort
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    isolar_ficha_tecnica_xml,
    isolar_historico_paciente_xml,
    isolar_resultado_triagem_xml,
    sanitizar_texto_para_xml,
)
from sentinela.infrastructure.orchestration.fases import (
    NO_SEGURANCA_PRESCRICAO,
    NO_SEGURANCA_TRIAGEM,
    EstadoPrescricao,
    EstadoTriagem,
    exigir,
)

NO_SUPERVISOR = "supervisor"

_REGRAS_SISTEMA = (
    "Responda apenas se a revisão do Especialista de Segurança & Parecer é necessária "
    "(alergias, reações cruzadas, interações e contraindicações). "
    "Dispense a revisão somente se não houver nenhum indício de risco farmacológico "
    "ou de grupo vulnerável. Na dúvida, peça a revisão.\n" + XML_SECURITY_SYSTEM_GUARDRAIL
)
_SISTEMA_TRIAGEM = (
    "Você é o Supervisor de um sistema multiagente de urgência. A classificação de Manchester "
    "e a proposta de fila já foram feitas e não podem ser alteradas. " + _REGRAS_SISTEMA
)
_SISTEMA_PRESCRICAO = (
    "Você é o Supervisor de um sistema multiagente de urgência. O médico prescreveu um "
    "medicamento e a farmácia já analisou estoque, substitutos e reserva. " + _REGRAS_SISTEMA
)


@dataclass(frozen=True, slots=True)
class RegistroRoteamento:
    """Uma decisão do supervisor, para auditoria e para as avaliações das arquiteturas."""

    destino: str
    origem: Literal["regra", "llm"]
    motivo: str


class EstadoTriagemMultiagente(EstadoTriagem, total=False):
    roteamento: Annotated[list[RegistroRoteamento], operator.add]


class EstadoPrescricaoMultiagente(EstadoPrescricao, total=False):
    roteamento: Annotated[list[RegistroRoteamento], operator.add]


class RoteamentoSupervisorSchema(BaseModel):
    """Saída estruturada do LLM do supervisor."""

    model_config = ConfigDict(extra="ignore")

    revisar_seguranca: bool = Field(
        description="true para acionar o Especialista de Segurança & Parecer."
    )
    justificativa: str = Field(min_length=1, description="Motivo objetivo da escolha.")


def _motivos_paciente(
    ficha: FichaTecnicaTriagem, historico: HistoricoPaciente, alergias_status: str
) -> list[str]:
    motivos: list[str] = []
    if ficha.alergias_relatadas_triagem or historico.alergias:
        motivos.append("alergia relatada ou registrada")
    elif alergias_status == "nao_informado" and not ficha.nega_alergias:
        motivos.append("alergias ainda não confirmadas")
    if ficha.medicacoes_relatadas or historico.medicacoes_em_uso:
        motivos.append("medicação relatada ou em uso")
    if ficha.comorbidades_relatadas or historico.comorbidades:
        motivos.append("comorbidades relatadas ou registradas")
    if ficha.gestante_ou_puerpera or historico.gestante:
        motivos.append("gestante ou puérpera")
    if ficha.idade is not None and (ficha.idade < 14 or ficha.idade >= 60):
        motivos.append("faixa etária de risco")
    if historico.idoso_ou_vulneravel:
        motivos.append("paciente vulnerável no histórico")
    return motivos


def motivos_revisao_triagem(
    ficha: FichaTecnicaTriagem,
    triagem: ResultadoTriagemFila,
    historico: HistoricoPaciente,
    alergias_status: str = "nao_informado",
) -> list[str]:
    """Regras que tornam obrigatória a revisão de segurança da triagem."""
    motivos = _motivos_paciente(ficha, historico, alergias_status)
    if (
        triagem.extracao_triagem.medicacoes_citadas
        and "medicação relatada ou em uso" not in motivos
    ):
        motivos.append("medicação citada na triagem")
    if triagem.sinais_alerta_identificados:
        motivos.append("sinais de alerta identificados na triagem")
    return motivos


def motivos_revisao_prescricao(
    ficha: FichaTecnicaTriagem,
    analise: AnaliseMedicamentos,
    historico: HistoricoPaciente,
    alergias_status: str = "nao_informado",
) -> list[str]:
    """Regras que tornam obrigatória a checagem de segurança da prescrição."""
    motivos = _motivos_paciente(ficha, historico, alergias_status)
    if analise.substitutos_sugeridos:
        motivos.append("substituto sugerido pela farmácia")
    elif analise.proposta_reserva is not None and analise.proposta_reserva.eh_substituto:
        motivos.append("reserva de medicamento diferente do prescrito")
    return motivos


def parecer_dispensado(
    paciente_token: str, historico: HistoricoPaciente, motivo: str
) -> ParecerSeguranca:
    return ParecerSeguranca(
        paciente_token=paciente_token,
        historico=historico,
        alertas=(),
        resumo_seguranca_triagem=f"Revisão de segurança dispensada pelo supervisor: {motivo}",
    )


def _analise_farmacia_xml(analise: AnaliseMedicamentos) -> str:
    reserva = analise.proposta_reserva
    linhas = [
        f"<prescrito>{sanitizar_texto_para_xml(analise.medicamento_prescrito)}</prescrito>",
        f"<disponivel_em_estoque>{str(analise.disponivel_em_estoque).lower()}"
        "</disponivel_em_estoque>",
        "<substitutos>"
        + sanitizar_texto_para_xml(", ".join(analise.substitutos_sugeridos))
        + "</substitutos>",
        "<reserva_proposta>"
        + (sanitizar_texto_para_xml(reserva.principio_ativo) if reserva else "nenhuma")
        + "</reserva_proposta>",
    ]
    return "<analise_farmacia>" + "".join(linhas) + "</analise_farmacia>"


@dataclass(frozen=True, slots=True)
class Supervisor:
    """Nós supervisores das duas fases. Leem o histórico via MCP e roteiam."""

    llm: StructuredLlmPort
    mcp: ClinicalMcpReadPort

    def no_triagem(self, state: EstadoTriagemMultiagente) -> dict[str, Any]:
        ficha: FichaTecnicaTriagem = exigir(state, "ficha")
        triagem: ResultadoTriagemFila = exigir(state, "triagem")
        status = state.get("alergias_status") or "nao_informado"
        historico = self.mcp.consultar_historico_paciente(ficha.paciente_token)
        return self._decidir(
            motivos_revisao_triagem(ficha, triagem, historico, status),
            destino_revisao=NO_SEGURANCA_TRIAGEM,
            sistema=_SISTEMA_TRIAGEM,
            contexto=[
                isolar_ficha_tecnica_xml(ficha),
                isolar_historico_paciente_xml(historico, alergias_status=status),
                isolar_resultado_triagem_xml(triagem),
            ],
            ficha=ficha,
            historico=historico,
        )

    def no_prescricao(self, state: EstadoPrescricaoMultiagente) -> dict[str, Any]:
        ficha: FichaTecnicaTriagem = exigir(state, "ficha")
        analise: AnaliseMedicamentos = exigir(state, "analise_medicamentos")
        status = state.get("alergias_status") or "nao_informado"
        historico = self.mcp.consultar_historico_paciente(ficha.paciente_token)
        return self._decidir(
            motivos_revisao_prescricao(ficha, analise, historico, status),
            destino_revisao=NO_SEGURANCA_PRESCRICAO,
            sistema=_SISTEMA_PRESCRICAO,
            contexto=[
                isolar_historico_paciente_xml(historico, alergias_status=status),
                _analise_farmacia_xml(analise),
            ],
            ficha=ficha,
            historico=historico,
        )

    def _decidir(
        self,
        motivos: list[str],
        *,
        destino_revisao: str,
        sistema: str,
        contexto: list[str],
        ficha: FichaTecnicaTriagem,
        historico: HistoricoPaciente,
    ) -> dict[str, Any]:
        if motivos:
            registro = RegistroRoteamento(
                destino=destino_revisao,
                origem="regra",
                motivo="Revisão obrigatória: " + "; ".join(motivos) + ".",
            )
        else:
            prompt = "\n\n".join([*contexto, "Decida e justifique em uma frase."])
            decisao = self.llm.generate_structured(sistema, prompt, RoteamentoSupervisorSchema)
            registro = RegistroRoteamento(
                destino=destino_revisao if decisao.revisar_seguranca else END,
                origem="llm",
                motivo=decisao.justificativa.strip(),
            )

        atualizacao: dict[str, Any] = {"roteamento": [registro]}
        if registro.destino == END:
            atualizacao["parecer"] = parecer_dispensado(
                ficha.paciente_token, historico, registro.motivo
            )
        return atualizacao


def rotear_apos_supervisor(state: dict[str, Any]) -> str:
    """Aresta condicional: segue o destino da última decisão do supervisor."""
    return exigir(state, "roteamento")[-1].destino
