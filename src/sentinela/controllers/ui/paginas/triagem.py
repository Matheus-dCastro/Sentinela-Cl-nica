"""Aba 1: triagem do enfermeiro, proposta da IA e decisão humana sobre a fila (HITL)."""

from __future__ import annotations

from typing import Any

import streamlit as st

from sentinela.controllers.ui.cliente_api import ClienteApi, ErroApi
from sentinela.controllers.ui.componentes import (
    idade_em_anos,
    mostrar_alertas,
    mostrar_erro,
    nome_do_paciente,
    rotulo_cor,
)

_SINAIS = (
    ("pas_mmhg", "PA sistólica (mmHg)", 1, None),
    ("pad_mmhg", "PA diastólica (mmHg)", 1, None),
    ("fc_bpm", "FC (bpm)", 1, None),
    ("fr_irpm", "FR (irpm)", 1, None),
    ("temperatura_c", "Temperatura (°C)", 0.1, "%.1f"),
    ("spo2_percent", "SpO2 (%)", 1.0, "%.0f"),
    ("glicemia_mg_dl", "Glicemia (mg/dL)", 1, None),
    ("glasgow", "Glasgow (3 a 15)", 1, None),
    ("eva_dor", "Dor, EVA (0 a 10)", 1, None),
)


def render(cliente: ClienteApi) -> None:
    st.subheader("Triagem e fila de atendimento")
    st.caption("Para o **enfermeiro**: registra a triagem e decide se o paciente entra na fila.")
    if mensagem := st.session_state.pop("triagem_msg", None):
        st.success(mensagem)

    st.text_input("Enfermeiro responsável", key="enfermeiro", placeholder="Nome de quem decide")
    paciente = _escolher_paciente(cliente)
    if paciente is None:
        return

    token = paciente["paciente_token"]
    _mostrar_historico(cliente, token)
    pendente = st.session_state.get("triagem_pendente")
    if pendente and pendente["proposta"]["paciente_token"] != token:
        st.session_state.pop("triagem_pendente")  # trocou de paciente: a proposta antiga não vale
        pendente = None
    if pendente is None:
        _formulario_ficha(cliente, paciente)
    else:
        _decisao(cliente, pendente)


# ---------------------------------------------------------------------- paciente
def _escolher_paciente(cliente: ClienteApi) -> dict[str, Any] | None:
    termo = st.text_input("Buscar paciente (nome ou CPF)", key="busca_paciente")
    achados: list[dict[str, Any]] = []
    if termo.strip():
        try:
            achados = cliente.buscar_pacientes(termo.strip())
        except ErroApi as erro:
            mostrar_erro(erro)
    with st.expander("Cadastrar novo paciente"):
        _cadastro(cliente)

    if not termo.strip():
        st.info("Busque o paciente para começar.")
        return None
    if not achados:
        st.warning("Nenhum paciente encontrado. Cadastre-o acima.")
        return None
    escolhido = st.selectbox(
        "Paciente",
        achados,
        format_func=lambda p: f"{p['nome']} ({p['paciente_token']})",
        key="paciente_escolhido",
    )
    return escolhido  # type: ignore[no-any-return]


def _cadastro(cliente: ClienteApi) -> None:
    with st.form("cadastro_paciente", clear_on_submit=True):
        nome = st.text_input("Nome completo")
        cpf = st.text_input("CPF (só números)")
        nascimento = st.date_input(
            "Data de nascimento", value=None, min_value=None, format="DD/MM/YYYY"
        )
        sexo = st.selectbox("Sexo", ["", "F", "M"])
        if st.form_submit_button("Cadastrar"):
            dados: dict[str, Any] = {"nome": nome, "cpf": cpf or None, "sexo": sexo or None}
            if nascimento:
                dados["data_nascimento"] = nascimento.isoformat()
            try:
                token = cliente.cadastrar_paciente(dados)
            except ErroApi as erro:
                mostrar_erro(erro)
            else:
                st.success(f"Paciente cadastrado: {token}. Busque pelo nome para selecioná-lo.")


def _mostrar_historico(cliente: ClienteApi, token: str) -> None:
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


# ------------------------------------------------------------------------- ficha
def _formulario_ficha(cliente: ClienteApi, paciente: dict[str, Any]) -> None:
    token = paciente["paciente_token"]
    idade_cadastro = idade_em_anos(paciente.get("data_nascimento"))
    with st.form(f"ficha_{token}"):
        queixa = st.text_area("Queixa principal", key=f"queixa_{token}")
        c1, c2, c3 = st.columns(3)
        idade = c1.number_input(
            "Idade",
            0,
            130,
            value=idade_cadastro,
            disabled=idade_cadastro is not None,
            key=f"idade_{token}",
        )
        sexo = c2.selectbox("Sexo", ["", "F", "M"], key=f"sexo_{token}")
        gestante = c3.checkbox("Gestante ou puérpera", key=f"gestante_{token}")
        semanas = st.number_input(
            "Semanas de gestação (se gestante)", 0, 45, value=0, key=f"semanas_{token}"
        )
        st.markdown("**Sinais vitais** (deixe em branco o que não foi aferido)")
        sinais: dict[str, Any] = {}
        colunas = st.columns(3)
        for i, (campo, rotulo, passo, formato) in enumerate(_SINAIS):
            tipo_float = isinstance(passo, float)
            valor = colunas[i % 3].number_input(
                rotulo,
                value=None,
                step=passo,
                format=formato,
                min_value=0.0 if tipo_float else 0,
                key=f"sv_{campo}_{token}",
            )
            if valor is not None:
                sinais[campo] = float(valor) if tipo_float else int(valor)
        alergias = st.text_area("Alergias relatadas (uma por linha)", key=f"alergias_{token}")
        nega = st.checkbox("Paciente nega alergias", key=f"nega_{token}")
        comorbidades = st.text_area("Comorbidades relatadas (uma por linha)", key=f"comorb_{token}")
        medicacoes = st.text_area("Medicações em uso (uma por linha)", key=f"meds_{token}")
        obs = st.text_area("Observações da enfermagem", key=f"obs_{token}")
        enviado = st.form_submit_button("Classificar risco", type="primary")

    if not enviado:
        return
    ficha: dict[str, Any] = {
        "paciente_token": token,
        "queixa_principal": queixa,
        "idade": idade_cadastro if idade_cadastro is not None else _inteiro(idade),
        "sexo": sexo or None,
        "gestante_ou_puerpera": gestante,
        "semanas_gestacao": int(semanas) if gestante and semanas else None,
        "observacoes_enfermagem": obs,
        "sinais_vitais": sinais or None,
        "alergias_relatadas_triagem": _linhas(alergias),
        "nega_alergias": nega,
        "comorbidades_relatadas": _linhas(comorbidades),
        "medicacoes_relatadas": _linhas(medicacoes),
    }
    try:
        st.session_state["triagem_pendente"] = cliente.iniciar_triagem(ficha)
    except ErroApi as erro:
        mostrar_erro(erro)
    else:
        st.rerun()


def _inteiro(valor: float | None) -> int | None:
    return None if valor is None else int(valor)


def _linhas(texto: str) -> list[str]:
    return [linha.strip() for linha in texto.splitlines() if linha.strip()]


# --------------------------------------------------------------- proposta e decisão
def _decisao(cliente: ClienteApi, triagem: dict[str, Any]) -> None:
    proposta = triagem["proposta"]
    st.divider()
    st.markdown("### Proposta do sistema (aguardando sua decisão)")
    c1, c2, c3 = st.columns(3)
    c1.metric("Classificação", rotulo_cor(proposta["cor"]))
    c2.metric("Tempo alvo", f"{proposta['tempo_alvo_minutos']} min")
    c3.metric("Posição sugerida", f"{proposta['posicao_sugerida']}º")
    if proposta["paciente_vulneravel"]:
        st.info(f"Paciente vulnerável ({proposta['vulnerabilidade'] or 'prioridade na fila'}).")
    st.markdown(f"**Justificativa:** {proposta['justificativa']}")
    mostrar_alertas(proposta["alertas"])

    token = proposta["paciente_token"]
    acao = st.radio(
        "Decisão",
        ["APROVAR", "REORDENAR", "REJEITAR"],
        format_func={
            "APROVAR": "Aprovar a posição sugerida",
            "REORDENAR": "Escolher outra posição",
            "REJEITAR": "Rejeitar (não entra na fila)",
        }.get,
        horizontal=True,
        key="decisao_acao",
    )
    posicao = None
    if acao == "REORDENAR":
        posicao = st.number_input(
            "Nova posição", 1, 200, value=proposta["posicao_sugerida"], key="decisao_posicao"
        )
    observacao = st.text_input("Observação (opcional)", key="decisao_obs")

    c_ok, c_cancelar = st.columns(2)
    if c_cancelar.button("Descartar e refazer a ficha", key="descartar_triagem"):
        st.session_state.pop("triagem_pendente")
        st.rerun()
    if not c_ok.button("Confirmar decisão", type="primary", key="confirmar_decisao"):
        return
    responsavel = st.session_state.get("enfermeiro", "").strip()
    if not responsavel:
        st.error("Informe o enfermeiro responsável antes de decidir.")
        return
    decisao: dict[str, Any] = {"acao": acao, "responsavel": responsavel, "observacao": observacao}
    if acao == "REORDENAR":
        decisao["posicao_manual"] = int(posicao or 1)
    try:
        resultado = cliente.decidir_fila(triagem["triagem_id"], decisao)
    except ErroApi as erro:
        mostrar_erro(erro)
        return
    nome = nome_do_paciente(cliente, token)
    if resultado["status"] == "fila_rejeitada":
        st.session_state["triagem_msg"] = f"Triagem de {nome} rejeitada: nada foi gravado."
    else:
        st.session_state["triagem_msg"] = (
            f"{nome} entrou na fila na posição {resultado['posicao_final']} "
            f"(atendimento {resultado['atendimento_id']})."
        )
    st.session_state.pop("triagem_pendente")
    st.rerun()
