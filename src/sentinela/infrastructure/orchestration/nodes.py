"""Nós reutilizáveis pelas arquiteturas LangGraph (especialistas + aprovação humana)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from sentinela.application.ports import (
    ApoioClinicoFilaAgendaSpecialistPort,
    HistoricoSegurancaSpecialistPort,
    TriagemVisaoSpecialistPort,
)
from sentinela.domain.exceptions import ValidacaoClinicaError
from sentinela.infrastructure.orchestration.state import (
    AcaoHitl,
    DecisaoHitl,
    PropostaHitl,
    TriagemState,
)

NO_TRIAGEM = "triagem"
NO_SEGURANCA = "seguranca"
NO_APOIO_FILA = "apoio_fila"
NO_APROVACAO_HUMANA = "aprovacao_humana"


def _exigir(state: TriagemState, chave: str) -> Any:
    valor = state.get(chave)
    if valor is None:
        raise ValidacaoClinicaError(f"Estado da triagem sem '{chave}' ao executar o nó.")
    return valor


@dataclass(frozen=True, slots=True)
class NosEspecialistas:
    """Adapta os 3 especialistas clínicos (Portas) para a assinatura de nós do LangGraph."""

    triagem: TriagemVisaoSpecialistPort
    seguranca: HistoricoSegurancaSpecialistPort
    apoio: ApoioClinicoFilaAgendaSpecialistPort

    def no_triagem(self, state: TriagemState) -> dict[str, Any]:
        classificacao = self.triagem.classificar(
            _exigir(state, "ficha"),
            image_bytes=state.get("image_bytes"),
            mime_type=state.get("mime_type") or "image/jpeg",
        )
        return {"classificacao": classificacao}

    def no_seguranca(self, state: TriagemState) -> dict[str, Any]:
        avaliacao = self.seguranca.analisar_seguranca(
            _exigir(state, "ficha"),
            _exigir(state, "classificacao"),
        )
        return {"seguranca": avaliacao}

    def no_apoio_fila(self, state: TriagemState) -> dict[str, Any]:
        parecer = self.apoio.consolidar_parecer(
            _exigir(state, "ficha"),
            _exigir(state, "classificacao"),
            _exigir(state, "seguranca"),
        )
        return {"parecer": parecer, "status_hitl": parecer.status_hitl}


def no_aprovacao_humana(state: TriagemState) -> dict[str, Any]:
    """Pausa o grafo até o profissional aprovar, reordenar ou rejeitar a proposta de fila.

    Nada é gravado na fila aqui: o nó apenas registra a decisão humana e a proposta final.
    Decisões inválidas não encerram o fluxo; a proposta é reapresentada com o erro.
    """
    parecer = _exigir(state, "parecer")
    proposta = PropostaHitl.from_parecer(parecer)

    while True:
        resposta = interrupt(proposta.model_dump(mode="json"))
        try:
            decisao = (
                resposta
                if isinstance(resposta, DecisaoHitl)
                else DecisaoHitl.model_validate(resposta)
            )
            break
        except ValidationError as exc:
            erros = "; ".join(str(e.get("msg", "")) for e in exc.errors())
            proposta = proposta.model_copy(update={"erro_validacao": erros})

    if decisao.acao == AcaoHitl.REJEITAR:
        proposta_final = None
    elif decisao.acao == AcaoHitl.REORDENAR:
        proposta_final = replace(parecer.proposta_fila, posicao_sugerida=decisao.posicao_manual)
    else:
        proposta_final = parecer.proposta_fila

    return {
        "decisao_hitl": decisao,
        "status_hitl": decisao.status_hitl,
        "proposta_fila_final": proposta_final,
    }
