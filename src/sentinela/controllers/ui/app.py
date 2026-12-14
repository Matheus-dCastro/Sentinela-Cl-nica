"""Tela do Sentinela Clínica (Streamlit).

Executar, com a API no ar:
    streamlit run src/sentinela/controllers/ui/app.py
A URL da API vem de SENTINELA_API_URL (padrão: http://localhost:8000) e o tempo máximo de
espera por uma resposta, de SENTINELA_API_TIMEOUT em segundos (padrão: 120, porque a análise
da IA pode demorar).
"""

from __future__ import annotations

import os

import streamlit as st

from sentinela.controllers.ui.cliente_api import ClienteApi, ErroApi
from sentinela.controllers.ui.componentes import mostrar_erro, nome_do_paciente, rotulo_cor
from sentinela.controllers.ui.paginas import administracao, farmacia, prescricao, triagem

ABAS = (
    "1 · Triagem (Enfermagem)",
    "2 · Prescrição (Médico)",
    "3 · Farmácia (Farmacêutico)",
    "4 · Administração (Enfermagem)",
)


@st.cache_resource
def _cliente_padrao() -> ClienteApi:
    return ClienteApi.desde_url(
        os.environ.get("SENTINELA_API_URL", "http://localhost:8000"),
        timeout=float(os.environ.get("SENTINELA_API_TIMEOUT", "120")),
    )


ROTULO_MOTOR = {
    "workflow_fixo": "Workflow fixo",
    "agente_unico": "Agente único",
    "multiagente": "Multiagente",
    "simulado": "Simulado (regras simples)",
    "padrao": "Padrão",
}


def _escolha_do_motor(cliente: ClienteApi) -> None:
    """Caixa para trocar a arquitetura da IA com a API no ar (vale para todos os usuários)."""
    try:
        motor = cliente.motor()
    except ErroApi:
        return
    atual, opcoes = motor["atual"], motor["opcoes"]
    st.divider()
    st.markdown("### Arquitetura da IA")
    if len(opcoes) < 2:
        st.caption(f"Em uso: **{ROTULO_MOTOR.get(atual, atual)}**")
        return
    # Sem `key`: o índice vem da API, então uma troca feita por outra pessoa aparece aqui
    # em vez de ser desfeita por esta sessão.
    escolhida = st.selectbox(
        "Arquitetura",
        opcoes,
        index=opcoes.index(atual),
        format_func=lambda nome: ROTULO_MOTOR.get(nome, nome),
        help="Vale para as próximas análises e para todos que usam a API.",
    )
    if escolhida == atual:
        return
    try:
        cliente.trocar_motor(escolhida)
    except ErroApi as erro:
        mostrar_erro(erro)
    else:
        st.rerun()


def _barra_lateral(cliente: ClienteApi, modo: str) -> None:
    with st.sidebar:
        st.markdown("### Fila de atendimento")
        st.button("Atualizar", key="atualizar_fila")
        try:
            fila = cliente.fila()
        except ErroApi as erro:
            st.error(erro.detalhe)
            fila = []
        if not fila:
            st.caption("Fila vazia.")
        for item in fila:
            nome = nome_do_paciente(cliente, item["paciente_token"])
            extra = f" · {item['vulnerabilidade']}" if item["vulnerabilidade"] else ""
            st.markdown(
                f"**{item['posicao']}º** {rotulo_cor(item['cor'])} — {nome}{extra}  \n"
                f"<small>espera: {item['tempo_espera_minutos']} min</small>",
                unsafe_allow_html=True,
            )
        _etapas_seguintes(cliente)
        _escolha_do_motor(cliente)
        st.divider()
        st.caption(f"API em modo **{modo}**")


def _etapas_seguintes(cliente: ClienteApi) -> None:
    """Quem já saiu da fila mas ainda não terminou: aguardando farmácia e administração."""
    try:
        sem_reserva = cliente.prescricoes_sem_reserva()
        reservadas = cliente.reservas()
    except ErroApi:
        return
    for titulo, itens, detalhe in (
        ("Aguardando farmácia", sem_reserva, lambda i: i["medicamento"]),
        (
            "Aguardando administração",
            reservadas,
            lambda i: f"{i['quantidade']} × {i['medicamento']}",
        ),
    ):
        st.divider()
        st.markdown(f"### {titulo}")
        if not itens:
            st.caption("Ninguém no momento.")
        for item in itens:
            nome = nome_do_paciente(cliente, item["paciente_token"])
            st.markdown(f"**{nome}** — {detalhe(item)}")


def main() -> None:
    st.set_page_config(page_title="Sentinela Clínica", page_icon="🩺", layout="wide")
    st.title("🩺 Sentinela Clínica")
    cliente: ClienteApi = st.session_state.get("cliente_api") or _cliente_padrao()
    try:
        modo = cliente.saude()["modo"]
    except ErroApi as erro:
        st.error(f"{erro.detalhe} (SENTINELA_API_URL define o endereço.)")
        st.stop()

    abas = st.tabs(list(ABAS))
    with abas[0]:
        triagem.render(cliente)
    with abas[1]:
        prescricao.render(cliente)
    with abas[2]:
        farmacia.render(cliente)
    with abas[3]:
        administracao.render(cliente)
    _barra_lateral(cliente, modo)  # depois das abas, para a fila já refletir a decisão


main()
