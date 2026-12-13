"""Aba 2: prescrição do médico, com análise de alertas e estoque antes de confirmar."""

from __future__ import annotations

from typing import Any

import streamlit as st

from sentinela.controllers.ui.cliente_api import ClienteApi, ErroApi
from sentinela.controllers.ui.componentes import (
    mostrar_alertas,
    mostrar_erro,
    mostrar_historico,
    nome_do_paciente,
    rotulo_cor,
)

_OUTRO = "Outro (fora da farmácia)"
_GRAVES = {"ALTA", "CRITICA"}


def render(cliente: ClienteApi) -> None:
    st.subheader("Prescrição médica")
    st.caption(
        "Para o **médico**: escolhe o paciente da fila, confere os alertas e o estoque "
        "e confirma a prescrição. Ao confirmar, o paciente sai da fila."
    )
    if mensagem := st.session_state.pop("prescricao_msg", None):
        st.success(mensagem)

    st.text_input("Médico responsável", key="medico", placeholder="Nome de quem prescreve")
    try:
        fila = cliente.fila()
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    if not fila:
        st.info("Nenhum paciente na fila de atendimento.")
        return

    item = st.selectbox(
        "Paciente da fila",
        fila,
        format_func=lambda i: (
            f"{i['posicao']}º · {nome_do_paciente(cliente, i['paciente_token'])} "
            f"· {rotulo_cor(i['cor'])}"
        ),
        key="atendimento_escolhido",
    )
    mostrar_historico(cliente, item["paciente_token"])

    medicamento = _escolher_medicamento(cliente)
    posologia = st.text_input("Posologia", key="posologia", placeholder="Ex.: 1 comprimido de 8/8h")
    indicacoes = st.text_area("Indicações médicas (opcional)", key="indicacoes")

    chave = (item["atendimento_id"], medicamento.casefold())
    if st.button("Analisar prescrição", key="analisar"):
        if not medicamento:
            st.error("Informe o medicamento.")
        else:
            _analisar(cliente, item, medicamento, chave)
    analise = st.session_state.get("analise_prescricao")
    if not analise or analise["chave"] != chave:
        st.caption("Analise a prescrição para ver alertas e estoque antes de confirmar.")
        return

    _mostrar_analise(analise["dados"])
    _confirmar(cliente, item, medicamento, posologia, indicacoes, analise["dados"])


def _escolher_medicamento(cliente: ClienteApi) -> str:
    try:
        nomes = [i["principio_ativo"] for i in cliente.estoque()]
    except ErroApi as erro:
        mostrar_erro(erro)
        nomes = []
    escolhido = st.selectbox("Medicamento", [*nomes, _OUTRO], key="med_escolhido")
    if escolhido == _OUTRO:
        return st.text_input("Nome do medicamento", key="med_outro").strip()
    return str(escolhido)


def _analisar(cliente: ClienteApi, item: dict[str, Any], medicamento: str, chave: Any) -> None:
    try:
        with st.spinner("Analisando a prescrição..."):
            dados = cliente.analisar_prescricao(
                item["atendimento_id"], item["paciente_token"], medicamento
            )
    except ErroApi as erro:
        mostrar_erro(erro)
        st.session_state.pop("analise_prescricao", None)
    else:
        st.session_state["analise_prescricao"] = {"chave": chave, "dados": dados}


def _mostrar_analise(dados: dict[str, Any]) -> None:
    st.markdown("### Análise do sistema")
    mostrar_alertas(dados["alertas"])
    estoque = dados["estoque_do_prescrito"]
    if estoque is None:
        st.warning(
            f"**{dados['medicamento_prescrito']}** não está cadastrado na farmácia: "
            "não há estoque para reservar."
        )
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Disponível", estoque["disponivel"])
        c2.metric("Reservado", estoque["reservado"])
        cobertura = estoque["dias_de_cobertura"]
        c3.metric("Cobertura", "—" if cobertura is None else f"{cobertura} dias")
        if estoque["abaixo_do_minimo"]:
            st.warning("Estoque abaixo do mínimo.")
    if dados["substitutos_sugeridos"]:
        st.markdown("**Substitutos sugeridos:** " + ", ".join(dados["substitutos_sugeridos"]))
    reserva = dados["reserva_proposta"]
    if reserva:
        st.info(
            f"Reserva proposta: {reserva['quantidade']} × {reserva['medicamento']}. "
            f"{reserva['motivo']} Só vale depois da aprovação do farmacêutico."
        )
    if dados["parecer"]:
        st.caption(dados["parecer"])


def _confirmar(
    cliente: ClienteApi,
    item: dict[str, Any],
    medicamento: str,
    posologia: str,
    indicacoes: str,
    dados: dict[str, Any],
) -> None:
    graves = any(a["gravidade"] in _GRAVES for a in dados["alertas"])
    ciente = True
    if graves:
        ciente = st.checkbox(
            "Estou ciente dos alertas graves e confirmo mesmo assim", key="ciente_alertas"
        )
    if not st.button("Confirmar prescrição", type="primary", key="confirmar_prescricao"):
        return
    medico = st.session_state.get("medico", "").strip()
    if not medico:
        st.error("Informe o médico responsável antes de confirmar.")
        return
    if not ciente:
        st.error("Marque a ciência dos alertas graves para confirmar.")
        return
    try:
        resultado = cliente.registrar_prescricao(
            item["atendimento_id"],
            {
                "paciente_token": item["paciente_token"],
                "medicamento": medicamento,
                "posologia": posologia,
                "prescrito_por": medico,
                "indicacoes_medicas": indicacoes,
            },
        )
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    nome = nome_do_paciente(cliente, item["paciente_token"])
    st.session_state["prescricao_msg"] = (
        f"Prescrição {resultado['prescricao_id']} registrada para {nome}: "
        f"{medicamento}. O paciente saiu da fila e a farmácia já pode tratá-la."
    )
    st.session_state.pop("analise_prescricao", None)
    st.rerun()
