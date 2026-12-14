"""Pedaços de tela usados por mais de uma aba."""

from __future__ import annotations

from datetime import date
from typing import Any

import streamlit as st

from sentinela.controllers.ui.cliente_api import ClienteApi, ErroApi

EMOJI_COR = {"VERMELHO": "🔴", "LARANJA": "🟠", "AMARELO": "🟡", "VERDE": "🟢", "AZUL": "🔵"}
EMOJI_GRAVIDADE = {"CRITICA": "🚨", "ALTA": "⚠️", "MODERADA": "🔶", "BAIXA": "ℹ️"}


def rotulo_cor(cor: str) -> str:
    return f"{EMOJI_COR.get(cor, '⚪')} {cor.title()}"


def idade_em_anos(nascimento: str | None) -> int | None:
    """Idade a partir da data ISO (AAAA-MM-DD) que a API devolve."""
    if not nascimento:
        return None
    try:
        nasc = date.fromisoformat(nascimento)
    except ValueError:
        return None
    hoje = date.today()
    return hoje.year - nasc.year - ((hoje.month, hoje.day) < (nasc.month, nasc.day))


def nome_do_paciente(cliente: ClienteApi, token: str) -> str:
    """Nome para exibir na tela. Fica em cache na sessão; só a tela vê, nunca a IA."""
    nomes: dict[str, str] = st.session_state.setdefault("nomes_pacientes", {})
    if token not in nomes:
        try:
            nomes[token] = str(cliente.obter_paciente(token)["nome"])
        except ErroApi:
            return token
    return nomes[token]


def mostrar_alertas(alertas: list[dict[str, Any]]) -> None:
    if not alertas:
        st.caption("Nenhum alerta.")
        return
    for alerta in alertas:
        icone = EMOJI_GRAVIDADE.get(alerta["gravidade"], "ℹ️")
        st.warning(
            f"**{alerta['titulo']}** ({alerta['gravidade'].lower()})\n\n"
            f"{alerta['descricao']}\n\n"
            + (
                f"*Conduta:* {alerta['conduta_recomendada']}"
                if alerta["conduta_recomendada"]
                else ""
            ),
            icon=icone,
        )


def mostrar_erro(erro: ErroApi) -> None:
    st.error(erro.detalhe)


def mostrar_historico(cliente: ClienteApi, token: str) -> None:
    try:
        historico = cliente.historico(token)
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    with st.expander("Histórico do paciente"):
        status = {"possui": "possui alergia", "nega": "nega alergias"}.get(
            historico["alergias_status"], "alergias não informadas"
        )
        st.markdown(f"**Alergias:** {status}")
        for campo, titulo in (
            ("alergias", "Alergias registradas"),
            ("comorbidades", "Comorbidades"),
            ("medicacoes_em_uso", "Medicações em uso"),
            ("atendimentos_previos", "Atendimentos anteriores"),
        ):
            if historico[campo]:
                st.markdown(f"**{titulo}**")
                for item in historico[campo]:
                    st.markdown(f"- {item}")
