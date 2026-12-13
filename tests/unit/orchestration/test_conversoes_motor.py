"""Conversões do motor para a API, compartilhadas pelas três arquiteturas."""

from __future__ import annotations

from sentinela.domain.entities import AnaliseMedicamentos, HistoricoPaciente, ParecerSeguranca
from sentinela.main.conversoes_motor import analise_prescricao_para_api
from tests.unit.orchestration.cenarios import TOKEN

ANALISE = AnaliseMedicamentos(
    medicamento_prescrito="ibuprofeno",
    estoque_do_prescrito=None,
    disponivel_em_estoque=False,
    cobertura_por_faixa_resumo="",
)


def _parecer(*pontos: str) -> ParecerSeguranca:
    return ParecerSeguranca(
        paciente_token=TOKEN,
        historico=HistoricoPaciente(paciente_token=TOKEN),
        alertas=(),
        resumo_seguranca_triagem="Resumo.",
        pontos_atencao=pontos,
    )


def test_pontos_de_atencao_com_pontuacao_do_modelo_nao_duplicam_pontos() -> None:
    parecer = _parecer("Comunicar o médico.", "Confirmar tolerância;", "  ", "Checar estoque")

    saida = analise_prescricao_para_api(1, ANALISE, parecer, [])

    assert saida.parecer == (
        "Resumo. Pontos de atenção: Comunicar o médico; Confirmar tolerância; Checar estoque."
    )
    assert ".." not in saida.parecer
    assert ".;" not in saida.parecer


def test_sem_pontos_de_atencao_nao_aparece_o_rotulo() -> None:
    saida = analise_prescricao_para_api(1, ANALISE, _parecer("", "."), [])

    assert saida.parecer == "Resumo."
