"""Serialização do estado dos grafos no checkpointer (pausa/retomada do HITL).

O LangGraph só deve reconstruir, a partir do checkpoint, tipos explicitamente permitidos.
Aqui ficam registrados os tipos do domínio e do estado, para que a retomada continue
funcionando quando o modo estrito de desserialização se tornar o padrão.
"""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from sentinela.domain import entities, value_objects
from sentinela.infrastructure.orchestration.state import (
    AcaoHitl,
    DecisaoHitl,
    RegistroRoteamento,
)


def tipos_permitidos_no_checkpoint() -> tuple[type, ...]:
    """Entidades e value objects do domínio + modelos persistidos no `TriagemState`."""
    tipos = [getattr(entities, nome) for nome in entities.__all__]
    tipos += [getattr(value_objects, nome) for nome in value_objects.__all__]
    tipos += [AcaoHitl, DecisaoHitl, RegistroRoteamento]
    return tuple(tipos)


def criar_serializador() -> JsonPlusSerializer:
    """Serializador com allowlist explícita dos tipos da triagem."""
    return JsonPlusSerializer(allowed_msgpack_modules=tipos_permitidos_no_checkpoint())


def criar_checkpointer_memoria() -> InMemorySaver:
    """Checkpointer em memória (desenvolvimento e testes) com a allowlist da triagem."""
    return InMemorySaver(serde=criar_serializador())
