"""Supervisor do multiagente: decide se a revisão de segurança é necessária antes do parecer.

A decisão combina regras clínicas obrigatórias (que o LLM não pode contornar) com o
julgamento do LLM nos casos em que nenhuma regra se aplica.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sentinela.application.ports import ClinicalMcpReadPort
from sentinela.domain.entities import (
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    FichaTecnicaTriagem,
    HistoricoPaciente,
)
from sentinela.infrastructure.llm.gemini_adapter import StructuredLlmPort
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    isolar_ficha_tecnica_xml,
    isolar_historico_paciente_xml,
    isolar_resumo_triagem_seguranca_xml,
)
from sentinela.infrastructure.orchestration.nodes import NO_APOIO_FILA, NO_SEGURANCA, exigir
from sentinela.infrastructure.orchestration.state import RegistroRoteamento, TriagemState

_SISTEMA_SUPERVISOR = (
    "Você é o Supervisor de um sistema multiagente de classificação de risco em urgência. "
    "A triagem de Manchester já foi feita. Decida a próxima etapa:\n"
    "- 'seguranca': revisão de alergias, reações cruzadas, interações e contraindicações;\n"
    "- 'apoio_fila': consolidar o parecer e sugerir a posição na fila.\n"
    "Escolha 'apoio_fila' somente se não houver nenhum indício de risco farmacológico ou de "
    "grupo vulnerável. Na dúvida, escolha 'seguranca'.\n" + XML_SECURITY_SYSTEM_GUARDRAIL
)


class RoteamentoSupervisorSchema(BaseModel):
    """Saída estruturada do LLM do supervisor."""

    model_config = ConfigDict(extra="ignore")

    proximo: Literal["seguranca", "apoio_fila"] = Field(
        description="Próxima etapa: 'seguranca' ou 'apoio_fila'."
    )
    justificativa: str = Field(min_length=1, description="Motivo objetivo da escolha.")


def motivos_seguranca_obrigatoria(
    ficha: FichaTecnicaTriagem,
    classificacao: ClassificacaoRiscoPreliminar,
    historico: HistoricoPaciente,
) -> list[str]:
    """Regras que tornam a revisão de segurança obrigatória, independentemente do LLM."""
    motivos: list[str] = []
    if ficha.alergias_relatadas_triagem or historico.alergias:
        motivos.append("alergia relatada ou registrada")
    if (
        ficha.medicacoes_relatadas
        or classificacao.extracao_visao.medicacoes_citadas
        or historico.medicacoes_em_uso
    ):
        motivos.append("medicação relatada, citada no documento ou em uso")
    if ficha.gestante_ou_puerpera or historico.gestante:
        motivos.append("gestante ou puérpera")
    if ficha.idade is not None and (ficha.idade < 14 or ficha.idade >= 60):
        motivos.append("faixa etária de risco")
    if historico.idoso_ou_vulneravel:
        motivos.append("paciente vulnerável no histórico")
    if historico.comorbidades:
        motivos.append("comorbidades registradas")
    return motivos


@dataclass(frozen=True, slots=True)
class Supervisor:
    """Nó supervisor: lê o histórico via MCP, aplica as regras e, se couber, consulta o LLM."""

    llm: StructuredLlmPort
    mcp: ClinicalMcpReadPort

    def no_supervisor(self, state: TriagemState) -> dict[str, Any]:
        ficha: FichaTecnicaTriagem = exigir(state, "ficha")
        classificacao: ClassificacaoRiscoPreliminar = exigir(state, "classificacao")
        atualizacao: dict[str, Any] = {}

        historico = state.get("historico")
        if historico is None:
            historico = self.mcp.consultar_historico_paciente(ficha.paciente_token)
            atualizacao["historico"] = historico

        if state.get("seguranca") is not None:
            registro = RegistroRoteamento(
                destino=NO_APOIO_FILA,
                origem="regra",
                motivo="Revisão de segurança concluída; consolidar parecer.",
            )
        elif motivos := motivos_seguranca_obrigatoria(ficha, classificacao, historico):
            registro = RegistroRoteamento(
                destino=NO_SEGURANCA,
                origem="regra",
                motivo="Revisão obrigatória: " + "; ".join(motivos) + ".",
            )
        else:
            registro = self._decidir_com_llm(ficha, classificacao, historico)
            if registro.destino == NO_APOIO_FILA:
                atualizacao["seguranca"] = AvaliacaoSegurancaHistorico(
                    paciente_token=ficha.paciente_token,
                    historico=historico,
                    alertas=(),
                    resumo_seguranca=(
                        f"Revisão de segurança dispensada pelo supervisor: {registro.motivo}"
                    ),
                )

        atualizacao["roteamento"] = [registro]
        return atualizacao

    def _decidir_com_llm(
        self,
        ficha: FichaTecnicaTriagem,
        classificacao: ClassificacaoRiscoPreliminar,
        historico: HistoricoPaciente,
    ) -> RegistroRoteamento:
        prompt = "\n\n".join(
            [
                isolar_ficha_tecnica_xml(ficha),
                isolar_historico_paciente_xml(historico),
                isolar_resumo_triagem_seguranca_xml(classificacao),
                "Escolha a próxima etapa e justifique em uma frase.",
            ]
        )
        decisao = self.llm.generate_structured(
            _SISTEMA_SUPERVISOR, prompt, RoteamentoSupervisorSchema
        )
        return RegistroRoteamento(
            destino=decisao.proximo, origem="llm", motivo=decisao.justificativa.strip()
        )


def rotear_apos_supervisor(state: TriagemState) -> str:
    """Aresta condicional: segue o destino da última decisão do supervisor."""
    return exigir(state, "roteamento")[-1].destino
