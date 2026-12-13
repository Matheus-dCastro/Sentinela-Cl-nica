"""Orquestração LangGraph (P3): fases do atendimento e arquiteturas.

`state`, `nodes`, `checkpoint`, `supervisor` e `multiagente` seguem o fluxo antigo e serão
refeitos na refatoração do multiagente para os especialistas novos.
"""

from sentinela.infrastructure.orchestration.fases import EstadoPrescricao, EstadoTriagem
from sentinela.infrastructure.orchestration.multiagente import build_multiagente
from sentinela.infrastructure.orchestration.workflow_fixo import (
    build_workflow_fixo_prescricao,
    build_workflow_fixo_triagem,
)

__all__ = [
    "EstadoPrescricao",
    "EstadoTriagem",
    "build_multiagente",
    "build_workflow_fixo_prescricao",
    "build_workflow_fixo_triagem",
]
