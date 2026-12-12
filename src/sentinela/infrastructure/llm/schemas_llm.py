"""Schemas Pydantic v2 de fronteira com o VLM/LLM e mapeamento para Entidades de Domínio.

Mantém o Pydantic estritamente na camada de infraestrutura (Clean/Hexagonal Architecture),
convertendo respostas validadas em dataclasses imutáveis de `sentinela.domain`.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from sentinela.domain.entities import (
    AlertaSegurancaClinica,
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    HistoricoPaciente,
    ParecerApoioClinico,
    PropostaAgendamento,
    PropostaFila,
    ResultadoExtracaoVisao,
    SlotAgendaMedica,
)
from sentinela.domain.value_objects import (
    CorManchester,
    EscopoManchester,
    GravidadeAlerta,
    NivelLegibilidade,
    StatusHitl,
    TipoAlertaClinico,
)


def _clean_tuple(values: Sequence[str]) -> tuple[str, ...]:
    """Normaliza lista de strings removendo entradas vazias e duplicatas exatas."""
    vistos: dict[str, None] = {}
    for item in values:
        limpo = item.strip()
        if limpo:
            vistos.setdefault(limpo, None)
    return tuple(vistos.keys())


class ExtracaoVisaoSchema(BaseModel):
    """Contrato estruturado de extração multimodal (VLM) de receitas, laudos e encaminhamentos."""

    model_config = ConfigDict(extra="ignore")

    sintomas_identificados: list[str] = Field(
        default_factory=list,
        description="Sintomas ou sinais clínicos identificados na ficha e/ou documento de imagem.",
    )
    cids_identificados: list[str] = Field(
        default_factory=list,
        description="Códigos CID-10/CID-11 explicitamente legíveis no laudo ou encaminhamento.",
    )
    medicacoes_citadas: list[str] = Field(
        default_factory=list,
        description="Princípios ativos ou nomes comerciais de medicamentos identificados.",
    )
    dosagens_citadas: list[str] = Field(
        default_factory=list,
        description="Posologias, concentrações e vias de administração associadas aos medicamentos.",
    )
    texto_transcrito: str = Field(
        default="",
        description="Transcrição fiel dos trechos legíveis do documento anexado.",
    )
    nivel_legibilidade: NivelLegibilidade = Field(
        default=NivelLegibilidade.AUSENTE,
        description="Grau de legibilidade visual do documento (ALTA, PARCIAL, BAIXA ou AUSENTE).",
    )
    observacoes_visao: str = Field(
        default="",
        description="Observações técnicas sobre rasuras, carimbos ilegíveis ou ambiguidades.",
    )

    def to_domain(self) -> ResultadoExtracaoVisao:
        """Converte o schema validado para a entidade imutável ResultadoExtracaoVisao."""
        return ResultadoExtracaoVisao(
            sintomas_identificados=_clean_tuple(self.sintomas_identificados),
            cids_identificados=_clean_tuple(self.cids_identificados),
            medicacoes_citadas=_clean_tuple(self.medicacoes_citadas),
            dosagens_citadas=_clean_tuple(self.dosagens_citadas),
            texto_transcrito=self.texto_transcrito.strip(),
            nivel_legibilidade=self.nivel_legibilidade,
            observacoes_visao=self.observacoes_visao.strip(),
        )


class DecisaoManchesterSchema(BaseModel):
    """Contrato estruturado de classificação preliminar pelo Sistema Manchester."""

    model_config = ConfigDict(extra="ignore")

    cor: CorManchester = Field(
        description="Cor atribuída no Protocolo de Manchester (VERMELHO, LARANJA, AMARELO, VERDE, AZUL)."
    )
    fluxograma_manchester: str = Field(
        description="Nome oficial do fluxograma clínico de apresentação selecionado."
    )
    discriminadores_positivos: list[str] = Field(
        default_factory=list,
        description="Discriminadores objetivos positivos que determinaram a cor selecionada.",
    )
    justificativa_clinica: str = Field(
        description="Fundamentação clínica objetiva relacionando sinais/queixa aos discriminadores."
    )

    def to_domain(
        self,
        *,
        escopo_aplicado: EscopoManchester,
        fontes_rag: Sequence[str] = (),
        extracao_visao: ResultadoExtracaoVisao | None = None,
    ) -> ClassificacaoRiscoPreliminar:
        """Converte a decisão estruturada para ClassificacaoRiscoPreliminar com tempo-alvo oficial."""
        tempo_alvo = self.cor.tempo_alvo_minutos(
            obstetricia=(escopo_aplicado == EscopoManchester.OBSTETRICIA)
        )
        return ClassificacaoRiscoPreliminar(
            cor=self.cor,
            escopo_aplicado=escopo_aplicado,
            fluxograma_manchester=self.fluxograma_manchester.strip() or "Fluxograma Geral",
            discriminadores_positivos=_clean_tuple(self.discriminadores_positivos),
            tempo_alvo_minutos=tempo_alvo,
            justificativa_clinica=self.justificativa_clinica.strip(),
            fontes_rag=_clean_tuple(fontes_rag),
            extracao_visao=extracao_visao or ResultadoExtracaoVisao(),
        )


class AlertaSegurancaSchema(BaseModel):
    """Contrato estruturado de alerta farmacológico ou clínico."""

    model_config = ConfigDict(extra="ignore")

    tipo: TipoAlertaClinico = Field(
        description="Categoria do risco (ALERGIA, REACAO_CRUZADA, INTERACAO_MEDICAMENTOSA, etc.)."
    )
    gravidade: GravidadeAlerta = Field(
        description="Severidade clínica do alerta (CRITICA, ALTA, MODERADA ou BAIXA)."
    )
    titulo: str = Field(description="Título curto e direto do alerta clínico.")
    descricao: str = Field(description="Explicação fisiopatológica/farmacológica concisa do risco.")
    medicamentos_envolvidos: list[str] = Field(
        default_factory=list,
        description="Fármacos ou classes farmacológicas envolvidas no alerta.",
    )
    conduta_recomendada: str = Field(
        default="",
        description="Recomendação prática de manejo, suspensão, substituição ou monitoramento.",
    )
    fonte_normativa: str = Field(
        default="",
        description="Referência normativa do bulário/diretriz utilizada como evidência.",
    )

    def to_domain(self) -> AlertaSegurancaClinica:
        """Converte para a entidade imutável AlertaSegurancaClinica."""
        return AlertaSegurancaClinica(
            tipo=self.tipo,
            gravidade=self.gravidade,
            titulo=self.titulo.strip(),
            descricao=self.descricao.strip(),
            medicamentos_envolvidos=_clean_tuple(self.medicamentos_envolvidos),
            conduta_recomendada=self.conduta_recomendada.strip(),
            fonte_normativa=self.fonte_normativa.strip(),
        )


class AvaliacaoSegurancaSchema(BaseModel):
    """Contrato estruturado emitido pelo Especialista 2 (Histórico & Segurança Clínica)."""

    model_config = ConfigDict(extra="ignore")

    alertas: list[AlertaSegurancaSchema] = Field(
        default_factory=list,
        description="Lista de alertas de alergia, reação cruzada, interação ou contraindicação.",
    )
    risco_reclassificado: CorManchester | None = Field(
        default=None,
        description="Nova cor sugerida APENAS se for mais urgente/grave que a cor preliminar.",
    )
    motivo_reclassificacao: str | None = Field(
        default=None,
        description="Justificativa clínica caso haja elevação do nível de urgência.",
    )
    resumo_seguranca: str = Field(
        description="Síntese executiva da revisão farmacológica e de comorbidades/grupos de risco."
    )

    def to_domain(
        self,
        *,
        paciente_token: str,
        historico: HistoricoPaciente,
        cor_preliminar: CorManchester,
        fontes_rag: Sequence[str] = (),
    ) -> AvaliacaoSegurancaHistorico:
        """Converte para AvaliacaoSegurancaHistorico aplicando invariante de não-rebaixamento."""
        risco_validado = self.risco_reclassificado
        motivo_validado = (
            self.motivo_reclassificacao.strip()
            if self.motivo_reclassificacao and self.motivo_reclassificacao.strip()
            else None
        )

        # Invariante clínica inegociável: Especialista 2 NUNCA pode rebaixar a urgência de Manchester.
        if (
            risco_validado is not None
            and risco_validado.prioridade_numerica >= cor_preliminar.prioridade_numerica
        ):
            risco_validado = None
            motivo_validado = None

        return AvaliacaoSegurancaHistorico(
            paciente_token=paciente_token,
            historico=historico,
            alertas=tuple(alerta.to_domain() for alerta in self.alertas),
            risco_reclassificado=risco_validado,
            motivo_reclassificacao=motivo_validado,
            resumo_seguranca=self.resumo_seguranca.strip(),
            fontes_rag=_clean_tuple(fontes_rag),
        )


class SinteseApoioClinicoSchema(BaseModel):
    """Contrato estruturado emitido pelo Especialista 3 (Apoio Clínico, Fila & Agenda)."""

    model_config = ConfigDict(extra="ignore")

    resumo_quadro_clinico: str = Field(
        description="Resumo estruturado e conciso do caso para apoio à decisão médica."
    )
    recomendacoes_conduta: list[str] = Field(
        default_factory=list,
        description="Recomendações práticas de avaliação, monitorização e segurança farmacológica.",
    )
    justificativa_ordenacao_fila: str = Field(
        description="Fundamentação clínica para a posição sugerida na fila de atendimento."
    )
    agendamento_necessario: bool = Field(
        default=False,
        description="Indica se há indicação de reservar slot de consulta médica ou retorno.",
    )
    slot_id_sugerido: str | None = Field(
        default=None,
        description="Identificador exato (slot_id) dentre os slots disponíveis consultados via MCP.",
    )
    tipo_atendimento_sugerido: str = Field(
        default="",
        description="Modalidade sugerida (ex.: Atendimento Médico Imediato, Consulta Prioritária, Retorno).",
    )
    justificativa_agendamento: str = Field(
        default="",
        description="Motivo clínico da escolha do slot ou da dispensa de agendamento ambulatorial.",
    )

    def to_domain(
        self,
        *,
        paciente_token: str,
        cor_final: CorManchester,
        tempo_alvo_minutos: int,
        alertas_criticos: Sequence[AlertaSegurancaClinica],
        posicao_fila_sugerida: int,
        slots_disponiveis: Sequence[SlotAgendaMedica],
    ) -> ParecerApoioClinico:
        """Converte para ParecerApoioClinico sempre pendente de aprovação humana (HITL)."""
        mapa_slots = {slot.slot_id: slot for slot in slots_disponiveis if slot.disponivel}
        slot_selecionado: SlotAgendaMedica | None = None

        if self.agendamento_necessario and mapa_slots:
            if self.slot_id_sugerido and self.slot_id_sugerido in mapa_slots:
                slot_selecionado = mapa_slots[self.slot_id_sugerido]
            else:
                slot_selecionado = next(iter(mapa_slots.values()))

        proposta_fila = PropostaFila(
            paciente_token=paciente_token,
            cor_final=cor_final,
            posicao_sugerida=max(1, posicao_fila_sugerida),
            justificativa_ordenacao=self.justificativa_ordenacao_fila.strip(),
            requer_atendimento_imediato=(
                cor_final == CorManchester.VERMELHO or tempo_alvo_minutos == 0
            ),
        )

        proposta_agendamento = PropostaAgendamento(
            necessario=bool(self.agendamento_necessario and slot_selecionado is not None),
            slot_sugerido=slot_selecionado,
            tipo_atendimento=self.tipo_atendimento_sugerido.strip(),
            justificativa=self.justificativa_agendamento.strip(),
        )

        return ParecerApoioClinico(
            paciente_token=paciente_token,
            cor_final=cor_final,
            tempo_alvo_minutos=tempo_alvo_minutos,
            resumo_quadro_clinico=self.resumo_quadro_clinico.strip(),
            alertas_criticos=tuple(alertas_criticos),
            recomendacoes_conduta=_clean_tuple(self.recomendacoes_conduta),
            proposta_fila=proposta_fila,
            proposta_agendamento=proposta_agendamento,
            status_hitl=StatusHitl.PENDENTE_APROVACAO,
        )
