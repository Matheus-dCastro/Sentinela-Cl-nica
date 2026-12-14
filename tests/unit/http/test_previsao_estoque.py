"""Previsão de duração do estoque: travas do agente, cache e falhas, sem chamar o modelo."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from sentinela.controllers.http.app import criar_app
from sentinela.domain.entities import ItemEstoqueMedicamento
from sentinela.infrastructure.db.repositorio_memoria import RepositorioEmMemoria
from sentinela.infrastructure.llm import MedicamentosSpecialist
from sentinela.infrastructure.llm.schemas_llm import PrevisaoEstoqueSchema
from sentinela.main.api_factory import criar_previsor, criar_servico
from sentinela.main.config import SentinelaSettings


def _item(medicamento_id: int, disponivel: int) -> ItemEstoqueMedicamento:
    return ItemEstoqueMedicamento(
        medicamento_id=medicamento_id,
        principio_ativo=f"med{medicamento_id}",
        apresentacao="comprimido",
        quantidade_estoque=disponivel,
        disponivel=disponivel,
        estoque_minimo=10,
        abaixo_do_minimo=disponivel < 10,
    )


class _Llm:
    def __init__(self, *previsoes: tuple[int, int]) -> None:
        self.previsoes = previsoes
        self.prompts: list[str] = []

    def generate_structured(self, sistema, prompt, schema, *args, **kwargs):  # type: ignore[no-untyped-def]
        self.prompts.append(prompt)
        return PrevisaoEstoqueSchema(
            previsoes=[{"medicamento_id": i, "dias_restantes": d} for i, d in self.previsoes]
        )


def test_previsor_so_existe_com_chave_do_groq() -> None:
    assert criar_previsor(SentinelaSettings(_env_file=None, GROQ_API_KEY="")) is None
    assert criar_previsor(SentinelaSettings(_env_file=None, GROQ_API_KEY="chave-falsa"))


def test_zerado_e_sempre_zero_e_nao_vai_ao_modelo() -> None:
    llm = _Llm((1, 50), (2, 8))
    previsoes = MedicamentosSpecialist.prever_duracao_estoque(
        llm, [_item(1, 0), _item(2, 30)], {}, date(2026, 12, 14)
    )
    assert previsoes == {1: 0, 2: 8}
    assert 'id="1"' not in llm.prompts[0]
    assert "sem_historico" in llm.prompts[0]


def test_tudo_zerado_nao_chama_o_modelo() -> None:
    llm = _Llm()
    assert MedicamentosSpecialist.prever_duracao_estoque(
        llm, [_item(1, 0)], {}, date(2026, 12, 14)
    ) == {1: 0}
    assert llm.prompts == []


def test_ignora_id_desconhecido_e_dias_negativos() -> None:
    llm = _Llm((2, -3), (99, 5))
    assert MedicamentosSpecialist.prever_duracao_estoque(
        llm, [_item(2, 30)], {}, date(2026, 12, 14)
    ) == {}


def _api(previsor) -> TestClient:  # type: ignore[no-untyped-def]
    servico = criar_servico(RepositorioEmMemoria(), previsor=previsor)
    return TestClient(criar_app(servico, modo="teste"))


def _previsoes(api: TestClient) -> dict[str, int | None]:
    return {i["principio_ativo"]: i["previsao_dias"] for i in api.get("/estoque/previsao").json()}


def test_previsao_e_pedida_uma_vez_enquanto_os_dados_nao_mudam() -> None:
    chamadas: list[int] = []

    def previsor(estoque, consumo, hoje):  # type: ignore[no-untyped-def]
        chamadas.append(len(consumo))
        return {i.medicamento_id: 12 for i in estoque}

    api = _api(previsor)
    assert _previsoes(api)["paracetamol"] == 12
    assert _previsoes(api)["amoxicilina"] == 0  # sem estoque: sempre zero
    assert len(chamadas) == 1


def test_modelo_fora_do_ar_mantem_o_estoque_e_nao_insiste() -> None:
    chamadas: list[int] = []

    def previsor(estoque, consumo, hoje):  # type: ignore[no-untyped-def]
        chamadas.append(1)
        raise RuntimeError("sem cota")

    api = _api(previsor)
    previsoes = _previsoes(api)
    _previsoes(api)
    assert previsoes["paracetamol"] is None
    assert previsoes["amoxicilina"] == 0
    assert len(chamadas) == 1


def test_sem_agente_so_o_zerado_tem_previsao() -> None:
    previsoes = _previsoes(_api(None))
    assert previsoes["paracetamol"] is None
    assert previsoes["amoxicilina"] == 0
