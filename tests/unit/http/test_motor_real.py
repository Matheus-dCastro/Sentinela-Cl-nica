"""Arquiteturas da API real: montagem pela variável MOTOR e troca com a API no ar.

Sem rede: nada aqui chama o Groq.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sentinela.controllers.http.app import criar_app
from sentinela.controllers.http.schemas import (
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
)
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.infrastructure.rag.colab_client import DeterministicHashEmbeddingAdapter
from sentinela.infrastructure.rag.pgvector_repository import (
    InMemoryNormativeRagRepository,
    PgVectorNormativeRepository,
)
from sentinela.main.api_factory import ConfiguracaoIncompleta, criar_motores, criar_servico
from sentinela.main.config import SentinelaSettings
from sentinela.main.motor_agente_unico import MotorAgenteUnico
from sentinela.main.motor_multiagente import MotorMultiagente
from sentinela.main.motor_selecionavel import MotorSelecionavel
from sentinela.main.motor_simulado import MotorSimulado
from sentinela.main.motor_workflow_fixo import MotorWorkflowFixo


@pytest.fixture(autouse=True)
def _sem_variaveis_da_maquina(monkeypatch: pytest.MonkeyPatch) -> None:
    for nome in ("MOTOR", "GROQ_API_KEY", "GROQ_API_KEYS", "COLAB_WORKER_URL"):
        monkeypatch.delenv(nome, raising=False)


def _settings(**valores: Any) -> SentinelaSettings:
    """Configurações só com o que o teste informa: ignora o `.env` e o ambiente da máquina."""
    return SentinelaSettings(_env_file=None, **valores)  # type: ignore[call-arg]


def _rag() -> InMemoryNormativeRagRepository:
    return InMemoryNormativeRagRepository(DeterministicHashEmbeddingAdapter())


# ------------------------------------------------------------------------- fábrica
def test_motor_padrao_e_o_multiagente() -> None:
    assert _settings().motor == "multiagente"


def test_sobem_as_tres_arquiteturas_comecando_pela_variavel() -> None:
    seletor = criar_motores(_settings(MOTOR="agente_unico", GROQ_API_KEY="chave"), rag=_rag())

    assert seletor.atual == "agente_unico"
    assert seletor.opcoes == ["workflow_fixo", "multiagente", "agente_unico"]
    tipos = {nome: type(motor) for nome, motor in seletor._motores.items()}
    assert tipos == {
        "workflow_fixo": MotorWorkflowFixo,
        "multiagente": MotorMultiagente,
        "agente_unico": MotorAgenteUnico,
    }


def test_simulado_nao_precisa_de_chave_nem_colab() -> None:
    seletor = criar_motores(_settings(MOTOR="simulado"))

    assert seletor.opcoes == ["simulado"]
    assert isinstance(seletor._motores["simulado"], MotorSimulado)


def test_sem_rag_informado_todas_usam_o_mesmo_pgvector() -> None:
    settings = _settings(GROQ_API_KEY="chave", COLAB_WORKER_URL="https://worker.exemplo")

    rags = {id(m._rag) for m in criar_motores(settings)._motores.values()}

    assert len(rags) == 1
    assert isinstance(
        criar_motores(settings)._motores["multiagente"]._rag, PgVectorNormativeRepository
    )


def test_sem_chave_do_groq_falha_na_subida() -> None:
    with pytest.raises(ConfiguracaoIncompleta, match="GROQ_API_KEY"):
        criar_motores(_settings(MOTOR="workflow_fixo"), rag=_rag())


def test_sem_colab_e_sem_rag_falha_na_subida_citando_o_simulado() -> None:
    with pytest.raises(ConfiguracaoIncompleta, match="COLAB_WORKER_URL.*MOTOR=simulado"):
        criar_motores(_settings(GROQ_API_KEY="chave"))


def test_motor_invalido_e_recusado_pela_configuracao() -> None:
    with pytest.raises(ValueError, match="MOTOR"):
        _settings(MOTOR="outro")


# ---------------------------------------------------------------- troca pela API
class MotorMarcado(MotorSimulado):
    """Simulado que assina a justificativa e o parecer com o próprio nome."""

    def __init__(self, nome: str) -> None:
        super().__init__()
        self.nome = nome

    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: Sequence[ItemFilaOut]
    ) -> PropostaFilaOut:
        proposta = super().classificar(ficha, historico, fila)
        return proposta.model_copy(update={"justificativa": self.nome})

    def analisar_prescricao(
        self,
        atendimento_id: int,
        medicamento: str,
        historico: HistoricoOut,
        estoque: Sequence[EstoqueItemOut],
    ) -> AnalisePrescricaoOut:
        analise = super().analisar_prescricao(atendimento_id, medicamento, historico, estoque)
        return analise.model_copy(update={"parecer": self.nome})


@pytest.fixture
def client() -> TestClient:
    seletor = MotorSelecionavel(
        {n: MotorMarcado(n) for n in ("workflow_fixo", "multiagente", "agente_unico")},
        "multiagente",
    )
    return TestClient(criar_app(criar_servico(RepositorioEmMemoria(), seletor), modo="teste"))


def _triar(client: TestClient, token: str) -> dict[str, Any]:
    ficha = {"paciente_token": token, "queixa_principal": "Dor de garganta", "idade": 30}
    resposta = client.post("/triagens", json=ficha)
    assert resposta.status_code == 201, resposta.text
    return resposta.json()  # type: ignore[no-any-return]


def test_get_motor_mostra_a_atual_e_as_opcoes(client: TestClient) -> None:
    assert client.get("/motor").json() == {
        "atual": "multiagente",
        "opcoes": ["workflow_fixo", "multiagente", "agente_unico"],
    }


def test_trocar_vale_para_a_proxima_triagem_e_aparece_no_health(client: TestClient) -> None:
    assert _triar(client, "PAC-0001")["proposta"]["justificativa"] == "multiagente"

    resposta = client.put("/motor", json={"motor": "agente_unico"})

    assert resposta.json()["atual"] == "agente_unico"
    assert _triar(client, "PAC-0002")["proposta"]["justificativa"] == "agente_unico"
    assert client.get("/health").json()["motor"] == "agente_unico"


def test_trocar_vale_para_a_analise_de_prescricao(client: TestClient) -> None:
    triagem = _triar(client, "PAC-0002")
    aprovada = client.post(
        f"/triagens/{triagem['triagem_id']}/fila", json={"acao": "APROVAR", "responsavel": "e"}
    ).json()
    client.put("/motor", json={"motor": "workflow_fixo"})

    analise = client.post(
        f"/atendimentos/{aprovada['atendimento_id']}/prescricao/analise",
        json={"paciente_token": "PAC-0002", "medicamento": "paracetamol"},
    ).json()

    assert analise["parecer"] == "workflow_fixo"


def test_motor_que_nao_foi_montado_e_recusado(client: TestClient) -> None:
    resposta = client.put("/motor", json={"motor": "simulado"})

    assert resposta.status_code == 422
    assert "workflow_fixo, multiagente, agente_unico" in resposta.json()["detalhe"]
    assert client.get("/motor").json()["atual"] == "multiagente"


def test_motor_avulso_aparece_como_opcao_unica() -> None:
    servico = criar_servico(RepositorioEmMemoria(), MotorSimulado())

    assert servico.motor_atual().model_dump() == {"atual": "padrao", "opcoes": ["padrao"]}
