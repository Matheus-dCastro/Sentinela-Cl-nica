"""Estados e nós das duas fases de IA do atendimento, reutilizáveis pelas 3 arquiteturas.

Fase 1 (triagem): Triagem & Fila -> Segurança & Parecer da triagem.
Fase 2 (prescrição): Medicamentos (estoque/substituto/reserva) -> Segurança da prescrição.

Os nós só chamam os especialistas (Portas) e devolvem propostas. Nenhuma escrita acontece
aqui: a aprovação humana e as gravações ficam com o serviço da API.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Required, TypedDict

from sentinela.application.ports import (
    MedicamentosSpecialistPort,
    SegurancaParecerSpecialistPort,
    TriagemFilaSpecialistPort,
)
from sentinela.domain.entities import (
    AnaliseMedicamentos,
    FichaTecnicaTriagem,
    ParecerSeguranca,
    ResultadoTriagemFila,
)
from sentinela.domain.exceptions import ValidacaoClinicaError

NO_TRIAGEM_FILA = "triagem_fila"
NO_SEGURANCA_TRIAGEM = "seguranca_triagem"
NO_MEDICAMENTOS = "medicamentos"
NO_SEGURANCA_PRESCRICAO = "seguranca_prescricao"

FuncaoNo = Callable[[Any], dict[str, Any]]


class EstadoTriagem(TypedDict, total=False):
    """Fase 1: da ficha preenchida pelo enfermeiro até a proposta de fila com o parecer."""

    ficha: Required[FichaTecnicaTriagem]
    alergias_status: str
    triagem: ResultadoTriagemFila
    parecer: ParecerSeguranca


class EstadoPrescricao(TypedDict, total=False):
    """Fase 2: do medicamento prescrito até a proposta de reserva com a checagem de segurança."""

    ficha: Required[FichaTecnicaTriagem]
    medicamento_prescrito: Required[str]
    quantidade: int
    alergias_status: str
    analise_medicamentos: AnaliseMedicamentos
    parecer: ParecerSeguranca


def exigir(state: dict[str, Any], chave: str) -> Any:
    valor = state.get(chave)
    if valor is None:
        raise ValidacaoClinicaError(f"Estado do atendimento sem '{chave}' ao executar o nó.")
    return valor


def no_triagem_fila(especialista: TriagemFilaSpecialistPort) -> FuncaoNo:
    """Classifica o risco (Manchester) e calcula a posição sugerida na fila."""

    def no(state: EstadoTriagem) -> dict[str, Any]:
        return {"triagem": especialista.triar_e_propor_fila(exigir(state, "ficha"))}

    return no


def no_seguranca_triagem(especialista: SegurancaParecerSpecialistPort) -> FuncaoNo:
    """Cruza a triagem com o histórico e o bulário; não altera cor nem fila."""

    def no(state: EstadoTriagem) -> dict[str, Any]:
        parecer = especialista.analisar_seguranca_e_parecer(
            exigir(state, "ficha"),
            exigir(state, "triagem"),
            alergias_status=state.get("alergias_status") or "nao_informado",
        )
        return {"parecer": parecer}

    return no


def no_medicamentos(especialista: MedicamentosSpecialistPort) -> FuncaoNo:
    """Verifica estoque e cobertura, sugere substituto e propõe a reserva."""

    def no(state: EstadoPrescricao) -> dict[str, Any]:
        ficha: FichaTecnicaTriagem = exigir(state, "ficha")
        analise = especialista.analisar_medicamento(
            exigir(state, "medicamento_prescrito"),
            paciente_token=ficha.paciente_token,
            alergias_conhecidas=ficha.alergias_relatadas_triagem,
            comorbidades=ficha.comorbidades_relatadas,
            gestante=ficha.gestante_ou_puerpera,
            idade=ficha.idade,
            quantidade=state.get("quantidade") or 1,
        )
        return {"analise_medicamentos": analise}

    return no


def no_seguranca_prescricao(especialista: SegurancaParecerSpecialistPort) -> FuncaoNo:
    """Checa a segurança do medicamento prescrito e dos substitutos sugeridos."""

    def no(state: EstadoPrescricao) -> dict[str, Any]:
        analise: AnaliseMedicamentos = exigir(state, "analise_medicamentos")
        parecer = especialista.analisar_seguranca_e_parecer(
            exigir(state, "ficha"),
            None,
            medicamento_prescrito=analise.medicamento_prescrito,
            substitutos_sugeridos=analise.substitutos_sugeridos,
            alergias_status=state.get("alergias_status") or "nao_informado",
        )
        return {"parecer": parecer}

    return no
