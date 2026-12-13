"""Escolha do motor da API real pela variável MOTOR (sem rede: nada chama o Gemini)."""

from __future__ import annotations

from typing import Any

import pytest

from sentinela.infrastructure.rag.colab_client import DeterministicHashEmbeddingAdapter
from sentinela.infrastructure.rag.pgvector_repository import (
    InMemoryNormativeRagRepository,
    PgVectorNormativeRepository,
)
from sentinela.main.api_factory import ConfiguracaoIncompleta, criar_motor
from sentinela.main.config import SentinelaSettings
from sentinela.main.motor_agente_unico import MotorAgenteUnico
from sentinela.main.motor_multiagente import MotorMultiagente
from sentinela.main.motor_simulado import MotorSimulado
from sentinela.main.motor_workflow_fixo import MotorWorkflowFixo


@pytest.fixture(autouse=True)
def _sem_variaveis_da_maquina(monkeypatch: pytest.MonkeyPatch) -> None:
    for nome in ("MOTOR", "GOOGLE_API_KEY", "COLAB_WORKER_URL"):
        monkeypatch.delenv(nome, raising=False)


def _settings(**valores: Any) -> SentinelaSettings:
    """Configurações só com o que o teste informa: ignora o `.env` e o ambiente da máquina."""
    return SentinelaSettings(_env_file=None, **valores)  # type: ignore[call-arg]


def _rag() -> InMemoryNormativeRagRepository:
    return InMemoryNormativeRagRepository(DeterministicHashEmbeddingAdapter())


def test_motor_padrao_e_o_multiagente() -> None:
    assert _settings().motor == "multiagente"


@pytest.mark.parametrize(
    ("nome", "classe"),
    [
        ("workflow_fixo", MotorWorkflowFixo),
        ("multiagente", MotorMultiagente),
        ("agente_unico", MotorAgenteUnico),
    ],
)
def test_motor_escolhido_pela_variavel(nome: str, classe: type) -> None:
    motor = criar_motor(_settings(MOTOR=nome, GOOGLE_API_KEY="chave"), rag=_rag())

    assert isinstance(motor, classe)


def test_simulado_nao_precisa_de_chave_nem_colab() -> None:
    assert isinstance(criar_motor(_settings(MOTOR="simulado")), MotorSimulado)


def test_sem_rag_informado_usa_o_pgvector_com_o_colab() -> None:
    settings = _settings(GOOGLE_API_KEY="chave", COLAB_WORKER_URL="https://worker.exemplo")

    motor = criar_motor(settings)

    assert isinstance(motor, MotorMultiagente)
    assert isinstance(motor._rag, PgVectorNormativeRepository)


def test_sem_chave_do_gemini_falha_na_subida() -> None:
    with pytest.raises(ConfiguracaoIncompleta, match="GOOGLE_API_KEY"):
        criar_motor(_settings(MOTOR="workflow_fixo"), rag=_rag())


def test_sem_colab_e_sem_rag_falha_na_subida_citando_o_simulado() -> None:
    with pytest.raises(ConfiguracaoIncompleta, match="COLAB_WORKER_URL.*MOTOR=simulado"):
        criar_motor(_settings(GOOGLE_API_KEY="chave"))


def test_motor_invalido_e_recusado_pela_configuracao() -> None:
    with pytest.raises(ValueError, match="MOTOR"):
        _settings(MOTOR="outro")
