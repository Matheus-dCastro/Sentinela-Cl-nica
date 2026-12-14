"""Aba 3: farmácia. Aprovação das reservas das prescrições e painel de estoque e demanda."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import streamlit as st

from sentinela.controllers.ui.cliente_api import ClienteApi, ErroApi
from sentinela.controllers.ui.componentes import mostrar_alertas, mostrar_erro, nome_do_paciente

_PREVISAO_CRITICA_DIAS = 7


def render(cliente: ClienteApi) -> None:
    st.subheader("Farmácia")
    st.caption(
        "Para o **farmacêutico**: aprova a reserva das prescrições e acompanha o estoque. "
        "O estoque só diminui quando o enfermeiro confirma a administração."
    )
    if mensagem := st.session_state.pop("farmacia_msg", None):
        st.success(mensagem)

    try:
        with st.spinner("Prevendo a duração do estoque..."):
            estoque = cliente.previsao_estoque()
        pendentes = cliente.prescricoes_sem_reserva()
    except ErroApi as erro:
        mostrar_erro(erro)
        return

    st.text_input("Farmacêutico responsável", key="farmaceutico", placeholder="Nome de quem aprova")
    st.markdown("### Prescrições aguardando reserva")
    _reservas(cliente, pendentes, estoque)
    st.divider()
    st.markdown("### Estoque e demanda")
    _painel_estoque(estoque)


# ----------------------------------------------------------------------- reservas
def _reservas(
    cliente: ClienteApi, pendentes: list[dict[str, Any]], estoque: list[dict[str, Any]]
) -> None:
    if not pendentes:
        st.info("Nenhuma prescrição aguardando reserva.")
        return
    prescricao = st.selectbox(
        "Prescrição",
        pendentes,
        format_func=lambda p: (
            f"{nome_do_paciente(cliente, p['paciente_token'])} · {p['medicamento']} "
            f"(prescrito por {p['prescrito_por']})"
        ),
        key="prescricao_escolhida",
    )
    pid = prescricao["prescricao_id"]
    st.markdown(
        f"**Prescrito:** {prescricao['medicamento']}"
        + (f" · {prescricao['posologia']}" if prescricao["posologia"] else "")
    )
    if prescricao["medicamento_id"] is None:
        st.warning(
            "Este medicamento não está cadastrado na farmácia. "
            "Escolha abaixo um item do estoque como substituto, depois de falar com o médico."
        )

    analise = _analise(cliente, pid)
    if analise is None:
        return
    mostrar_alertas(analise["alertas"])
    if analise["substitutos_sugeridos"]:
        st.info(
            "**Substitutos sugeridos (em ordem de preferência):** "
            + ", ".join(analise["substitutos_sugeridos"])
        )
    proposta = analise["reserva_proposta"]
    sugerido = proposta["medicamento_id"] if proposta else prescricao["medicamento_id"]
    indice = next((i for i, e in enumerate(estoque) if e["medicamento_id"] == sugerido), 0)
    item = st.selectbox(
        "Medicamento a reservar",
        estoque,
        index=indice,
        format_func=lambda e: (
            f"{e['principio_ativo']} — {e['apresentacao']} (disponível: {e['disponivel']})"
        ),
        key=f"med_reserva_{pid}",
    )
    quantidade = st.number_input("Quantidade", 1, 10000, value=1, key=f"qtd_reserva_{pid}")
    substituindo = item["medicamento_id"] != prescricao["medicamento_id"]
    ciente = True
    if substituindo:
        st.warning(
            f"Substituição: prescrito **{prescricao['medicamento']}**, reservando "
            f"**{item['principio_ativo']}**."
        )
        ciente = st.checkbox("Confirmei a substituição com o médico", key=f"ciente_subst_{pid}")

    if not st.button("Aprovar reserva", type="primary", key="aprovar_reserva"):
        return
    farmaceutico = st.session_state.get("farmaceutico", "").strip()
    if not farmaceutico:
        st.error("Informe o farmacêutico responsável antes de aprovar.")
    elif not ciente:
        st.error("Marque a confirmação da substituição com o médico.")
    elif quantidade > item["disponivel"]:
        st.error(
            f"Estoque insuficiente: disponível {item['disponivel']}, pedido {int(quantidade)}."
        )
    else:
        _aprovar(cliente, prescricao, item, int(quantidade), farmaceutico)


def _analise(cliente: ClienteApi, prescricao_id: int) -> dict[str, Any] | None:
    """Análise da prescrição, pedida uma vez só: a tela reexecuta a cada clique e a IA demora."""
    analises: dict[int, dict[str, Any]] = st.session_state.setdefault("analises_reserva", {})
    if prescricao_id not in analises:
        try:
            with st.spinner("Analisando a prescrição..."):
                analises[prescricao_id] = cliente.analisar_reserva(prescricao_id)
        except ErroApi as erro:
            mostrar_erro(erro)
            return None
    return analises[prescricao_id]


def _aprovar(
    cliente: ClienteApi,
    prescricao: dict[str, Any],
    item: dict[str, Any],
    quantidade: int,
    farmaceutico: str,
) -> None:
    try:
        reserva = cliente.aprovar_reserva(
            prescricao["prescricao_id"],
            {
                "medicamento_id": item["medicamento_id"],
                "quantidade": quantidade,
                "aprovado_por": farmaceutico,
            },
        )
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    nome = nome_do_paciente(cliente, prescricao["paciente_token"])
    st.session_state["farmacia_msg"] = (
        f"Reserva {reserva['reserva_id']} aprovada: {quantidade} × {item['principio_ativo']} "
        f"para {nome}. O estoque só baixa quando a enfermagem confirmar a administração."
    )
    st.rerun()


# ------------------------------------------------------------------------ estoque
def _acaba_em(dias: int) -> str:
    return (date.today() + timedelta(days=dias)).strftime("%d/%m")


def _painel_estoque(estoque: list[dict[str, Any]]) -> None:
    criticos = [
        e
        for e in estoque
        if e["abaixo_do_minimo"]
        or (e["previsao_dias"] is not None and e["previsao_dias"] < _PREVISAO_CRITICA_DIAS)
    ]
    for e in criticos:
        dias = e["previsao_dias"]
        detalhe = "estoque abaixo do mínimo" if e["abaixo_do_minimo"] else "acaba em breve"
        st.warning(
            f"**{e['principio_ativo']}**: {detalhe} "
            f"(disponível {e['disponivel']}, mínimo {e['estoque_minimo']}"
            + (
                f", previsão: acaba em {dias} {'dia' if dias == 1 else 'dias'} ({_acaba_em(dias)}))"
                if dias is not None
                else ")"
            )
        )
    st.dataframe(
        [
            {
                "Medicamento": e["principio_ativo"],
                "Apresentação": e["apresentacao"],
                "Em estoque": e["quantidade_estoque"],
                "Reservado": e["quantidade_estoque"] - e["disponivel"],
                "Disponível": e["disponivel"],
                "Mínimo": e["estoque_minimo"],
                "Previsão (dias)": e["previsao_dias"],
                "Acaba em": "indisponível"
                if e["previsao_dias"] is None
                else _acaba_em(e["previsao_dias"]),
                "Consumo 30d · crianças": e["consumo_por_faixa"].get("crianca", 0),
                "Consumo 30d · adultos": e["consumo_por_faixa"].get("adulto", 0),
                "Consumo 30d · idosos": e["consumo_por_faixa"].get("idoso", 0),
                "Situação": "⚠️ abaixo do mínimo" if e["abaixo_do_minimo"] else "OK",
            }
            for e in estoque
        ],
        hide_index=True,
    )
