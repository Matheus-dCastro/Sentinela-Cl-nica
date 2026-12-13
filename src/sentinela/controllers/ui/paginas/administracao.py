"""Aba 4: administração. O enfermeiro confirma se o paciente tomou o medicamento reservado."""

from __future__ import annotations

from typing import Any

import streamlit as st

from sentinela.controllers.ui.cliente_api import ClienteApi, ErroApi
from sentinela.controllers.ui.componentes import mostrar_erro, nome_do_paciente


def render(cliente: ClienteApi) -> None:
    st.subheader("Administração")
    st.caption(
        "Para o **enfermeiro**: confirma se o paciente tomou o medicamento. "
        "Tomou: o estoque diminui e o consumo é registrado. Não tomou: a reserva é cancelada."
    )
    if mensagem := st.session_state.pop("administracao_msg", None):
        st.success(mensagem)

    try:
        reservas = cliente.reservas()
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    if not reservas:
        st.info("Nenhuma reserva aguardando administração.")
        return

    st.text_input(
        "Enfermeiro responsável", key="enfermeiro_administracao", placeholder="Nome de quem aplica"
    )
    reserva = st.selectbox(
        "Reserva",
        reservas,
        format_func=lambda r: (
            f"{nome_do_paciente(cliente, r['paciente_token'])} · "
            f"{r['quantidade']} × {r['medicamento']}"
        ),
        key="reserva_escolhida",
    )
    _detalhes(reserva)
    col_tomou, col_nao = st.columns(2)
    if col_tomou.button("Tomou", type="primary", key="tomou"):
        _confirmar(cliente, reserva, tomou=True)
    if col_nao.button("Não tomou", key="nao_tomou"):
        _confirmar(cliente, reserva, tomou=False)


def _detalhes(reserva: dict[str, Any]) -> None:
    st.markdown(
        f"**{reserva['quantidade']} × {reserva['medicamento']}** · {reserva['apresentacao']}"
    )
    if reserva["posologia"]:
        st.markdown(f"**Posologia:** {reserva['posologia']}")
    if reserva["medicamento_prescrito"].casefold() != reserva["medicamento"].casefold():
        st.warning(
            f"Substituição aprovada pela farmácia: o médico prescreveu "
            f"**{reserva['medicamento_prescrito']}**."
        )
    st.caption(f"Reserva aprovada por {reserva['aprovado_por']}.")


def _confirmar(cliente: ClienteApi, reserva: dict[str, Any], *, tomou: bool) -> None:
    enfermeiro = st.session_state.get("enfermeiro_administracao", "").strip()
    if not enfermeiro:
        st.error("Informe o enfermeiro responsável antes de confirmar.")
        return
    try:
        cliente.confirmar_administracao(reserva["reserva_id"], enfermeiro, tomou=tomou)
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    nome = nome_do_paciente(cliente, reserva["paciente_token"])
    if tomou:
        st.session_state["administracao_msg"] = (
            f"Administração confirmada para {nome}: {reserva['quantidade']} × "
            f"{reserva['medicamento']} baixados do estoque."
        )
    else:
        st.session_state["administracao_msg"] = (
            f"Reserva cancelada para {nome}: o paciente não tomou, o estoque não mudou."
        )
    st.rerun()
