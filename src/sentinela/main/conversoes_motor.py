"""Tradução entre o contrato HTTP do `MotorClinico` e o domínio usado pelos grafos da P3.

Serve às 3 arquiteturas: cada motor recebe os dados que o `ServicoClinico` já leu do banco,
roda o seu grafo sobre o domínio e devolve a resposta no formato da API.
"""

from __future__ import annotations

from collections.abc import Sequence

from sentinela.application.ports import ClinicalMcpReadPort
from sentinela.controllers.http.schemas import (
    AlertaOut,
    AnalisePrescricaoOut,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
    ReservaPropostaOut,
)
from sentinela.domain.entities import (
    AlertaSegurancaClinica,
    AnaliseMedicamentos,
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
    ParecerSeguranca,
    ResultadoTriagemFila,
)
from sentinela.domain.value_objects import CorManchester, SinaisVitais


class McpLeituraDoServico(ClinicalMcpReadPort):
    """Porta MCP de leitura servida pelos dados que o `ServicoClinico` entregou ao motor.

    Assim os especialistas enxergam exatamente o mesmo histórico, fila e estoque que a API
    leu, sem uma segunda ida ao banco no meio da análise.
    """

    def __init__(
        self,
        historico: HistoricoOut,
        fila: Sequence[ItemFilaOut] = (),
        estoque: Sequence[EstoqueItemOut] = (),
    ) -> None:
        self._historico = historico_para_dominio(historico)
        self._fila = [item_fila_para_dominio(i) for i in fila]
        self._estoque = [item_estoque_para_dominio(i) for i in estoque]

    def consultar_historico_paciente(self, paciente_token: str) -> HistoricoPaciente:
        if paciente_token == self._historico.paciente_token:
            return self._historico
        return HistoricoPaciente(paciente_token=paciente_token)

    def listar_fila_atendimento(self) -> list[ItemFilaAtendimento]:
        return list(self._fila)

    def verificar_estoque_e_demanda(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[ItemEstoqueMedicamento]:
        if not principio_ativo:
            return list(self._estoque)
        chave = principio_ativo.strip().casefold()
        return [i for i in self._estoque if i.principio_ativo.strip().casefold() == chave]


# ------------------------------------------------------------------ API -> domínio
def historico_para_dominio(historico: HistoricoOut) -> HistoricoPaciente:
    return HistoricoPaciente(
        paciente_token=historico.paciente_token,
        alergias=tuple(historico.alergias),
        comorbidades=tuple(historico.comorbidades),
        medicacoes_em_uso=tuple(historico.medicacoes_em_uso),
        atendimentos_previos=tuple(historico.atendimentos_previos),
        gestante=historico.gestante,
        idoso_ou_vulneravel=historico.idoso_ou_vulneravel,
    )


def item_fila_para_dominio(item: ItemFilaOut) -> ItemFilaAtendimento:
    return ItemFilaAtendimento(
        paciente_token=item.paciente_token,
        cor=CorManchester(item.cor),
        posicao_atual=item.posicao,
        tempo_espera_minutos=item.tempo_espera_minutos,
        vulnerabilidade=item.vulnerabilidade,
    )


def item_estoque_para_dominio(item: EstoqueItemOut) -> ItemEstoqueMedicamento:
    return ItemEstoqueMedicamento(
        medicamento_id=item.medicamento_id,
        principio_ativo=item.principio_ativo,
        apresentacao=item.apresentacao,
        quantidade_estoque=item.quantidade_estoque,
        disponivel=item.disponivel,
        estoque_minimo=item.estoque_minimo,
        abaixo_do_minimo=item.abaixo_do_minimo,
        consumo_por_faixa=dict(item.consumo_por_faixa),
        media_diaria=item.media_diaria,
        dias_de_cobertura=item.dias_de_cobertura,
    )


def ficha_para_dominio(ficha: FichaIn) -> FichaTecnicaTriagem:
    sinais = SinaisVitais(**ficha.sinais_vitais.model_dump()) if ficha.sinais_vitais else None
    return FichaTecnicaTriagem(
        paciente_token=ficha.paciente_token,
        queixa_principal=ficha.queixa_principal,
        idade=ficha.idade,
        sexo=ficha.sexo,
        gestante_ou_puerpera=ficha.gestante_ou_puerpera,
        semanas_gestacao=ficha.semanas_gestacao,
        observacoes_enfermagem=ficha.observacoes_enfermagem,
        sinais_vitais=sinais,
        medicacoes_relatadas=tuple(ficha.medicacoes_relatadas),
        alergias_relatadas_triagem=tuple(ficha.alergias_relatadas_triagem),
        nega_alergias=ficha.nega_alergias,
        comorbidades_relatadas=tuple(ficha.comorbidades_relatadas),
    )


def ficha_da_prescricao(historico: HistoricoOut, medicamento: str) -> FichaTecnicaTriagem:
    """Ficha mínima para a fase 2: o contrato do motor não traz a ficha da triagem.

    Alergias, comorbidades, medicações em uso e gestação chegam pelo histórico (MCP);
    a idade não chega, então a faixa etária depende de `idoso_ou_vulneravel`.
    """
    return FichaTecnicaTriagem(
        paciente_token=historico.paciente_token,
        queixa_principal=f"Checagem de segurança da prescrição de {medicamento}",
        gestante_ou_puerpera=historico.gestante,
        nega_alergias=historico.alergias_status == "nega",
    )


# ------------------------------------------------------------------ domínio -> API
def alerta_para_api(alerta: AlertaSegurancaClinica) -> AlertaOut:
    return AlertaOut(
        tipo=alerta.tipo.value,
        gravidade=alerta.gravidade.value,
        titulo=alerta.titulo,
        descricao=alerta.descricao,
        medicamentos_envolvidos=list(alerta.medicamentos_envolvidos),
        conduta_recomendada=alerta.conduta_recomendada,
    )


def rotulo_vulnerabilidade(ficha: FichaTecnicaTriagem) -> str:
    """Mesmo critério da posição na fila calculada pelo especialista de triagem."""
    if ficha.gestante_ou_puerpera:
        return "gestante"
    if ficha.idade is not None and ficha.idade < 14:
        return "criança"
    if ficha.idade is not None and ficha.idade >= 60:
        return "idoso"
    return ""


def _juntar(*partes: str) -> str:
    return " ".join(p.strip() for p in partes if p and p.strip())


def proposta_fila_para_api(
    ficha: FichaTecnicaTriagem, triagem: ResultadoTriagemFila, parecer: ParecerSeguranca
) -> PropostaFilaOut:
    rotulo = rotulo_vulnerabilidade(ficha)
    justificativa = _juntar(
        triagem.justificativa_triagem,
        f"Fila: {triagem.proposta_fila.justificativa_ordenacao}"
        if triagem.proposta_fila.justificativa_ordenacao
        else "",
        f"Segurança: {parecer.resumo_seguranca_triagem}"
        if parecer.resumo_seguranca_triagem
        else "",
    )
    return PropostaFilaOut(
        paciente_token=triagem.paciente_token,
        cor=triagem.cor.value,
        tempo_alvo_minutos=triagem.tempo_alvo_minutos,
        posicao_sugerida=triagem.proposta_fila.posicao_sugerida,
        paciente_vulneravel=bool(rotulo),
        vulnerabilidade=rotulo,
        justificativa=justificativa or "Classificação pelo Protocolo de Manchester.",
        alertas=[alerta_para_api(a) for a in parecer.alertas],
    )


def analise_prescricao_para_api(
    atendimento_id: int,
    analise: AnaliseMedicamentos,
    parecer: ParecerSeguranca,
    estoque: Sequence[EstoqueItemOut],
) -> AnalisePrescricaoOut:
    por_id = {i.medicamento_id: i for i in estoque}
    estoque_prescrito = (
        por_id.get(analise.estoque_do_prescrito.medicamento_id)
        if analise.estoque_do_prescrito is not None
        else None
    )
    reserva = analise.proposta_reserva
    reserva_out = (
        ReservaPropostaOut(
            medicamento_id=reserva.medicamento_id,
            medicamento=reserva.principio_ativo,
            quantidade=reserva.quantidade,
            motivo=reserva.motivo,
        )
        if reserva is not None
        else None
    )
    # O modelo costuma terminar cada ponto com ponto final; sem isso viraria ".;" e "..".
    pontos = [p.strip().rstrip(".;").strip() for p in parecer.pontos_atencao]
    pontos = [p for p in pontos if p]
    texto = _juntar(
        parecer.resumo_seguranca_triagem,
        "Pontos de atenção: " + "; ".join(pontos) + "." if pontos else "",
        f"Farmácia: {analise.cobertura_por_faixa_resumo}"
        if analise.cobertura_por_faixa_resumo
        else "",
        analise.observacoes_farmacia,
    )
    return AnalisePrescricaoOut(
        atendimento_id=atendimento_id,
        medicamento_prescrito=analise.medicamento_prescrito,
        estoque_do_prescrito=estoque_prescrito,
        alertas=[alerta_para_api(a) for a in parecer.alertas],
        substitutos_sugeridos=list(analise.substitutos_sugeridos),
        reserva_proposta=reserva_out,
        parecer=texto,
    )
