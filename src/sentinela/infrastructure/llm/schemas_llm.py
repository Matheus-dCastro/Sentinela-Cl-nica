"""Schemas Pydantic v2 de fronteira com o LLM e mapeamento para Entidades de Domínio.

Mantém o Pydantic estritamente na camada de infraestrutura (Arquitetura Hexagonal),
convertendo respostas validadas em dataclasses imutáveis de `sentinela.domain`.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from sentinela.domain.entities import (
    AlertaSegurancaClinica,
    AnaliseMedicamentos,
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    ExtracaoTriagem,
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ParecerApoioClinico,
    ParecerSeguranca,
    PropostaAgendamento,
    PropostaFila,
    PropostaReservaMedicamento,
    ResultadoExtracaoVisao,
    ResultadoTriagemFila,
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


# ---------------------------------------------------------------------------
# Especialista 1: Triagem & Fila (foco reforçado na triagem Manchester, sem clinicar)
# ---------------------------------------------------------------------------
class ExtracaoTriagemSchema(BaseModel):
    """Extração estruturada da ficha de triagem preenchida pelo enfermeiro."""

    model_config = ConfigDict(extra="ignore")

    sintomas_identificados: list[str] = Field(
        default_factory=list,
        description="Sintomas e sinais objetivos relatados na queixa e observações da triagem.",
    )
    medicacoes_citadas: list[str] = Field(
        default_factory=list,
        description="Medicamentos em uso ou relatados na ficha de triagem.",
    )
    sinais_alerta_triagem: list[str] = Field(
        default_factory=list,
        description=(
            "Sinais de alerta objetivos para triagem (red flags de Manchester, sinais vitais "
            "alterados, dor intensa, fatores de vulnerabilidade)."
        ),
    )
    observacoes_triagem: str = Field(
        default="",
        description="Observações operacionais concisas sobre lacunas ou pontos críticos da ficha.",
    )

    def to_domain(self) -> ExtracaoTriagem:
        """Converte o schema validado para a entidade imutável ExtracaoTriagem."""
        return ExtracaoTriagem(
            sintomas_identificados=_clean_tuple(self.sintomas_identificados),
            medicacoes_citadas=_clean_tuple(self.medicacoes_citadas),
            sinais_alerta_triagem=_clean_tuple(self.sinais_alerta_triagem),
            observacoes_triagem=self.observacoes_triagem.strip(),
        )


class DecisaoTriagemFilaSchema(BaseModel):
    """Classificação de risco Manchester + justificativa de ordenação de fila (sem clinicar)."""

    model_config = ConfigDict(extra="ignore")

    cor: CorManchester = Field(
        description=(
            "Cor atribuída no Protocolo de Manchester "
            "(VERMELHO, LARANJA, AMARELO, VERDE, AZUL)."
        )
    )
    fluxograma_manchester: str = Field(
        description=(
            "Nome oficial do fluxograma de apresentação selecionado no Protocolo de Manchester."
        )
    )
    discriminadores_positivos: list[str] = Field(
        default_factory=list,
        description="Discriminadores objetivos positivos do protocolo que justificaram a cor.",
    )
    sinais_alerta_identificados: list[str] = Field(
        default_factory=list,
        description="Sinais de alerta da triagem relevantes para prioridade e reavaliação.",
    )
    justificativa_triagem: str = Field(
        description=(
            "Fundamentação objetiva baseada estritamente no Protocolo de Manchester e sinais "
            "da triagem (NÃO incluir diagnóstico médico nem prescrição/conduta clínica)."
        )
    )
    justificativa_ordenacao_fila: str = Field(
        description="Justificativa objetiva da posição sugerida na fila de atendimento."
    )

    def to_domain(
        self,
        *,
        paciente_token: str,
        escopo_aplicado: EscopoManchester,
        extracao_triagem: ExtracaoTriagem,
        posicao_fila_sugerida: int,
        fontes_rag: Sequence[str] = (),
    ) -> ResultadoTriagemFila:
        """Converte a decisão estruturada para ResultadoTriagemFila pendente de HITL."""
        tempo_alvo = self.cor.tempo_alvo_minutos(
            obstetricia=(escopo_aplicado == EscopoManchester.OBSTETRICIA)
        )
        proposta_fila = PropostaFila(
            paciente_token=paciente_token,
            cor_final=self.cor,
            posicao_sugerida=max(1, posicao_fila_sugerida),
            justificativa_ordenacao=self.justificativa_ordenacao_fila.strip(),
            requer_atendimento_imediato=(self.cor == CorManchester.VERMELHO or tempo_alvo == 0),
        )
        return ResultadoTriagemFila(
            paciente_token=paciente_token,
            cor=self.cor,
            escopo_aplicado=escopo_aplicado,
            fluxograma_manchester=self.fluxograma_manchester.strip() or "Fluxograma Geral",
            discriminadores_positivos=_clean_tuple(self.discriminadores_positivos),
            tempo_alvo_minutos=tempo_alvo,
            justificativa_triagem=self.justificativa_triagem.strip(),
            extracao_triagem=extracao_triagem,
            proposta_fila=proposta_fila,
            sinais_alerta_identificados=_clean_tuple(
                [*extracao_triagem.sinais_alerta_triagem, *self.sinais_alerta_identificados]
            ),
            fontes_rag=_clean_tuple(fontes_rag),
            status_hitl=StatusHitl.PENDENTE_APROVACAO,
        )


# ---------------------------------------------------------------------------
# Especialista 2: Medicamentos (estoque, cobertura por faixa etária, substituto e reserva HITL)
# ---------------------------------------------------------------------------
class AnaliseMedicamentosSchema(BaseModel):
    """Contrato estruturado do Especialista de Medicamentos (sem prescrever/clinicar)."""

    model_config = ConfigDict(extra="ignore")

    cobertura_por_faixa_resumo: str = Field(
        description=(
            "Resumo objetivo da disponibilidade em estoque, média diária, dias de cobertura e "
            "consumo por faixa etária a partir dos dados do MCP."
        )
    )
    substitutos_sugeridos: list[str] = Field(
        default_factory=list,
        description=(
            "Princípios ativos disponíveis em estoque sugeridos como alternativas farmacológicas "
            "quando o item prescrito estiver em falta ou incompatível com alergias conhecidas."
        ),
    )
    medicamento_id_reserva: int | None = Field(
        default=None,
        description=(
            "ID exato (dentre os itens disponíveis no MCP) para propor reserva humana HITL, "
            "ou null se não houver item seguro/disponível."
        ),
    )
    motivo_reserva: str = Field(
        default="",
        description="Justificativa objetiva da proposta de reserva ou da ausência de proposta.",
    )
    observacoes_farmacia: str = Field(
        default="",
        description=(
            "Observações operacionais para a farmácia/gestor (ex.: estoque abaixo do mínimo, "
            "item substituto sujeito a validação humana). Sem ato médico."
        ),
    )

    def to_domain(
        self,
        *,
        medicamento_prescrito: str,
        estoque_do_prescrito: ItemEstoqueMedicamento | None,
        estoque_disponivel_por_id: dict[int, ItemEstoqueMedicamento],
        quantidade: int = 1,
        fontes_rag: Sequence[str] = (),
    ) -> AnaliseMedicamentos:
        """Converte a análise garantindo que a reserva só aponta para item disponível."""
        qtd_segura = max(1, int(quantidade))
        disponivel_prescrito = bool(
            estoque_do_prescrito is not None and estoque_do_prescrito.disponivel >= qtd_segura
        )

        # Filtra substitutos garantindo que não repete o prescrito e removendo vazios.
        chave_prescrito = medicamento_prescrito.strip().casefold()
        substitutos_limpos = tuple(
            s
            for s in _clean_tuple(self.substitutos_sugeridos)
            if s.casefold() != chave_prescrito
        )

        proposta_reserva: PropostaReservaMedicamento | None = None
        if (
            self.medicamento_id_reserva is not None
            and self.medicamento_id_reserva in estoque_disponivel_por_id
        ):
            item_escolhido = estoque_disponivel_por_id[self.medicamento_id_reserva]
            if item_escolhido.disponivel >= qtd_segura:
                eh_substituto = (
                    estoque_do_prescrito is None
                    or item_escolhido.medicamento_id != estoque_do_prescrito.medicamento_id
                )
                proposta_reserva = PropostaReservaMedicamento(
                    medicamento_id=item_escolhido.medicamento_id,
                    principio_ativo=item_escolhido.principio_ativo,
                    quantidade=qtd_segura,
                    eh_substituto=eh_substituto,
                    motivo=self.motivo_reserva.strip()
                    or "Proposta de reserva sujeita a aprovação humana.",
                    status_hitl=StatusHitl.PENDENTE_APROVACAO,
                )

        return AnaliseMedicamentos(
            medicamento_prescrito=medicamento_prescrito.strip(),
            estoque_do_prescrito=estoque_do_prescrito,
            disponivel_em_estoque=disponivel_prescrito,
            cobertura_por_faixa_resumo=self.cobertura_por_faixa_resumo.strip(),
            substitutos_sugeridos=substitutos_limpos,
            proposta_reserva=proposta_reserva,
            observacoes_farmacia=self.observacoes_farmacia.strip(),
            fontes_rag=_clean_tuple(fontes_rag),
            status_hitl=StatusHitl.PENDENTE_APROVACAO,
        )


# ---------------------------------------------------------------------------
# Especialista 3: Segurança & Parecer (sem alterar risco/fila e sem clinicar)
# ---------------------------------------------------------------------------
class AlertaSegurancaSchema(BaseModel):
    """Contrato estruturado de alerta de segurança do paciente."""

    model_config = ConfigDict(extra="ignore")

    tipo: TipoAlertaClinico = Field(
        description="Categoria do alerta (ALERGIA, REACAO_CRUZADA, INTERACAO_MEDICAMENTOSA, etc.)."
    )
    gravidade: GravidadeAlerta = Field(
        description="Severidade do alerta (CRITICA, ALTA, MODERADA ou BAIXA)."
    )
    titulo: str = Field(description="Título curto e direto do alerta de segurança.")
    descricao: str = Field(
        description="Explicação objetiva do risco baseado no bulário/diretrizes."
    )
    medicamentos_envolvidos: list[str] = Field(
        default_factory=list,
        description="Fármacos ou classes farmacológicas envolvidas no alerta.",
    )
    conduta_recomendada: str = Field(
        default="",
        description=(
            "Ponto de atenção operacional/segurança para validação pela equipe "
            "(ex.: confirmar alergia, revisar compatibilidade no bulário; sem prescrever)."
        ),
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


class ParecerSegurancaSchema(BaseModel):
    """Contrato estruturado do Especialista 3 (Segurança & Parecer — sem clinicar)."""

    model_config = ConfigDict(extra="ignore")

    alertas: list[AlertaSegurancaSchema] = Field(
        default_factory=list,
        description="Lista de alertas de alergia, reação cruzada, interação ou contraindicação.",
    )
    resumo_seguranca_triagem: str = Field(
        description=(
            "Resumo estruturado dos dados da triagem, histórico e checagem de segurança "
            "(NÃO inclui diagnóstico médico, prescrição nem alteração de cor/fila)."
        )
    )
    pontos_atencao: list[str] = Field(
        default_factory=list,
        description=(
            "Pontos de atenção objetivos para conferência da equipe (ex.: alergias não informadas, "
            "interações relevantes, vulnerabilidades registradas)."
        ),
    )

    def to_domain(
        self,
        *,
        paciente_token: str,
        historico: HistoricoPaciente,
        alergias_nao_informadas: bool = False,
        fontes_rag: Sequence[str] = (),
    ) -> ParecerSeguranca:
        """Converte para ParecerSeguranca imutável."""
        return ParecerSeguranca(
            paciente_token=paciente_token,
            historico=historico,
            alertas=tuple(alerta.to_domain() for alerta in self.alertas),
            resumo_seguranca_triagem=self.resumo_seguranca_triagem.strip(),
            pontos_atencao=_clean_tuple(self.pontos_atencao),
            alergias_nao_informadas=alergias_nao_informadas,
            fontes_rag=_clean_tuple(fontes_rag),
        )


# ---------------------------------------------------------------------------
# Schemas legados mantidos para compatibilidade de imports
# ---------------------------------------------------------------------------
class ExtracaoVisaoSchema(BaseModel):
    """Schema legado (mantido para compatibilidade)."""

    model_config = ConfigDict(extra="ignore")

    sintomas_identificados: list[str] = Field(default_factory=list)
    cids_identificados: list[str] = Field(default_factory=list)
    medicacoes_citadas: list[str] = Field(default_factory=list)
    dosagens_citadas: list[str] = Field(default_factory=list)
    texto_transcrito: str = Field(default="")
    nivel_legibilidade: NivelLegibilidade = Field(default=NivelLegibilidade.AUSENTE)
    observacoes_visao: str = Field(default="")

    def to_domain(self) -> ResultadoExtracaoVisao:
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
    """Schema legado de classificação preliminar Manchester."""

    model_config = ConfigDict(extra="ignore")

    cor: CorManchester
    fluxograma_manchester: str
    discriminadores_positivos: list[str] = Field(default_factory=list)
    justificativa_clinica: str

    def to_domain(
        self,
        *,
        escopo_aplicado: EscopoManchester,
        fontes_rag: Sequence[str] = (),
        extracao_visao: ResultadoExtracaoVisao | None = None,
    ) -> ClassificacaoRiscoPreliminar:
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


class AvaliacaoSegurancaSchema(BaseModel):
    """Schema legado de avaliação de segurança."""

    model_config = ConfigDict(extra="ignore")

    alertas: list[AlertaSegurancaSchema] = Field(default_factory=list)
    risco_reclassificado: CorManchester | None = Field(default=None)
    motivo_reclassificacao: str | None = Field(default=None)
    resumo_seguranca: str

    def to_domain(
        self,
        *,
        paciente_token: str,
        historico: HistoricoPaciente,
        cor_preliminar: CorManchester,
        fontes_rag: Sequence[str] = (),
    ) -> AvaliacaoSegurancaHistorico:
        risco_validado = self.risco_reclassificado
        motivo_validado = (
            self.motivo_reclassificacao.strip()
            if self.motivo_reclassificacao and self.motivo_reclassificacao.strip()
            else None
        )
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
    """Schema legado (mantido para compatibilidade)."""

    model_config = ConfigDict(extra="ignore")

    resumo_quadro_clinico: str
    recomendacoes_conduta: list[str] = Field(default_factory=list)
    justificativa_ordenacao_fila: str
    agendamento_necessario: bool = Field(default=False)
    slot_id_sugerido: str | None = Field(default=None)
    tipo_atendimento_sugerido: str = Field(default="")
    justificativa_agendamento: str = Field(default="")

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
