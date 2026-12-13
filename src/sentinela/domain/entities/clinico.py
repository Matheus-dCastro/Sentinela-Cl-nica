"""Entidades e agregados puros do domínio clínico (zero dependências externas)."""

from __future__ import annotations

from dataclasses import dataclass, field

from sentinela.domain.value_objects.triagem import (
    ColecaoNormativa,
    CorManchester,
    EscopoManchester,
    GravidadeAlerta,
    NivelLegibilidade,
    SinaisVitais,
    StatusHitl,
    TipoAlertaClinico,
)


@dataclass(frozen=True, slots=True)
class FichaTecnicaTriagem:
    """Dados de entrada já anonimizados por tokens reversíveis (ex.: [PACIENTE_1] ou PAC-0001)."""

    paciente_token: str
    queixa_principal: str
    idade: int | None = None
    sexo: str | None = None
    gestante_ou_puerpera: bool = False
    semanas_gestacao: int | None = None
    observacoes_enfermagem: str = ""
    sinais_vitais: SinaisVitais | None = None
    medicacoes_relatadas: tuple[str, ...] = ()
    alergias_relatadas_triagem: tuple[str, ...] = ()
    nega_alergias: bool = False
    comorbidades_relatadas: tuple[str, ...] = ()

    def inferir_escopo_manchester(self) -> EscopoManchester:
        """Infere o escopo prioritário do Protocolo de Manchester a partir da ficha."""
        if self.gestante_ou_puerpera:
            return EscopoManchester.OBSTETRICIA
        if self.idade is not None and self.idade < 14:
            return EscopoManchester.PEDIATRIA
        return EscopoManchester.ADULTO


@dataclass(frozen=True, slots=True)
class TrechoNormativo:
    """Chunk normativo recuperado da base RAG (pgvector)."""

    chunk_id: str
    conteudo: str
    colecao: ColecaoNormativa
    arquivo: str
    escopo_ou_tema: str
    secao: str
    score: float | None = None


@dataclass(frozen=True, slots=True)
class ResultadoExtracaoVisao:
    """Dados clínicos extraídos da ficha e da foto de receita/laudo pelo VLM/OCR."""

    sintomas_identificados: tuple[str, ...] = ()
    cids_identificados: tuple[str, ...] = ()
    medicacoes_citadas: tuple[str, ...] = ()
    dosagens_citadas: tuple[str, ...] = ()
    texto_transcrito: str = ""
    nivel_legibilidade: NivelLegibilidade = NivelLegibilidade.AUSENTE
    observacoes_visao: str = ""


@dataclass(frozen=True, slots=True)
class ClassificacaoRiscoPreliminar:
    """Saída do Especialista 1 (Agente de Triagem & Visão)."""

    cor: CorManchester
    escopo_aplicado: EscopoManchester
    fluxograma_manchester: str
    discriminadores_positivos: tuple[str, ...]
    tempo_alvo_minutos: int
    justificativa_clinica: str
    fontes_rag: tuple[str, ...] = ()
    extracao_visao: ResultadoExtracaoVisao = field(default_factory=ResultadoExtracaoVisao)


@dataclass(frozen=True, slots=True)
class HistoricoPaciente:
    """Histórico longitudinal retornado pela ferramenta MCP consultar_historico_paciente (P1)."""

    paciente_token: str
    alergias: tuple[str, ...] = ()
    comorbidades: tuple[str, ...] = ()
    medicacoes_em_uso: tuple[str, ...] = ()
    atendimentos_previos: tuple[str, ...] = ()
    gestante: bool = False
    idoso_ou_vulneravel: bool = False


@dataclass(frozen=True, slots=True)
class AlertaSegurancaClinica:
    """Alerta estruturado de alergia, reação cruzada, interação ou contraindicação."""

    tipo: TipoAlertaClinico
    gravidade: GravidadeAlerta
    titulo: str
    descricao: str
    medicamentos_envolvidos: tuple[str, ...] = ()
    conduta_recomendada: str = ""
    fonte_normativa: str = ""


@dataclass(frozen=True, slots=True)
class AvaliacaoSegurancaHistorico:
    """Saída do Especialista 2 (Agente de Histórico & Segurança Clínica)."""

    paciente_token: str
    historico: HistoricoPaciente
    alertas: tuple[AlertaSegurancaClinica, ...]
    risco_reclassificado: CorManchester | None = None
    motivo_reclassificacao: str | None = None
    resumo_seguranca: str = ""
    fontes_rag: tuple[str, ...] = ()

    @property
    def possui_alerta_critico(self) -> bool:
        return any(a.gravidade == GravidadeAlerta.CRITICA for a in self.alertas)


@dataclass(frozen=True, slots=True)
class SlotAgendaMedica:
    """Horário disponível consultado via MCP consultar_agenda_medica (P1)."""

    slot_id: str
    especialidade: str
    profissional: str
    data_hora_iso: str
    disponivel: bool = True


@dataclass(frozen=True, slots=True)
class ItemFilaAtendimento:
    """Posição atual de um paciente na fila da unidade consultada via MCP (P1)."""

    paciente_token: str
    cor: CorManchester
    posicao_atual: int
    tempo_espera_minutos: int = 0
    vulnerabilidade: str = ""


@dataclass(frozen=True, slots=True)
class PropostaFila:
    """Sugestão de posicionamento na fila (sujeita a aprovação HITL antes de escrita MCP)."""

    paciente_token: str
    cor_final: CorManchester
    posicao_sugerida: int
    justificativa_ordenacao: str
    requer_atendimento_imediato: bool = False


@dataclass(frozen=True, slots=True)
class PropostaAgendamento:
    """Sugestão de consulta/retorno (sujeita a aprovação HITL antes de reservar_consulta)."""

    necessario: bool
    slot_sugerido: SlotAgendaMedica | None = None
    tipo_atendimento: str = ""
    justificativa: str = ""


@dataclass(frozen=True, slots=True)
class ParecerApoioClinico:
    """Saída consolidada legada (mantida para compatibilidade de contrato)."""

    paciente_token: str
    cor_final: CorManchester
    tempo_alvo_minutos: int
    resumo_quadro_clinico: str
    alertas_criticos: tuple[AlertaSegurancaClinica, ...]
    recomendacoes_conduta: tuple[str, ...]
    proposta_fila: PropostaFila
    proposta_agendamento: PropostaAgendamento
    status_hitl: StatusHitl = StatusHitl.PENDENTE_APROVACAO


@dataclass(frozen=True, slots=True)
class ExtracaoTriagem:
    """Sintomas, medicações e sinais de alerta extraídos da ficha de triagem preenchida."""

    sintomas_identificados: tuple[str, ...] = ()
    medicacoes_citadas: tuple[str, ...] = ()
    sinais_alerta_triagem: tuple[str, ...] = ()
    observacoes_triagem: str = ""


@dataclass(frozen=True, slots=True)
class ResultadoTriagemFila:
    """Saída do Especialista 1 (Agente de Triagem & Fila — Manchester + proposta HITL)."""

    paciente_token: str
    cor: CorManchester
    escopo_aplicado: EscopoManchester
    fluxograma_manchester: str
    discriminadores_positivos: tuple[str, ...]
    tempo_alvo_minutos: int
    justificativa_triagem: str
    extracao_triagem: ExtracaoTriagem
    proposta_fila: PropostaFila
    sinais_alerta_identificados: tuple[str, ...] = ()
    fontes_rag: tuple[str, ...] = ()
    status_hitl: StatusHitl = StatusHitl.PENDENTE_APROVACAO


@dataclass(frozen=True, slots=True)
class ItemEstoqueMedicamento:
    """Situação de estoque e demanda por faixa etária via MCP verificar_estoque_e_demanda (P1)."""

    medicamento_id: int
    principio_ativo: str
    apresentacao: str
    quantidade_estoque: int
    disponivel: int
    estoque_minimo: int
    abaixo_do_minimo: bool
    consumo_por_faixa: dict[str, int] = field(default_factory=dict)
    media_diaria: float = 0.0
    dias_de_cobertura: float | None = None


@dataclass(frozen=True, slots=True)
class PropostaReservaMedicamento:
    """Sugestão de reserva de medicamento na farmácia (sujeita a aprovação humana HITL)."""

    medicamento_id: int
    principio_ativo: str
    quantidade: int = 1
    eh_substituto: bool = False
    motivo: str = ""
    status_hitl: StatusHitl = StatusHitl.PENDENTE_APROVACAO


@dataclass(frozen=True, slots=True)
class AnaliseMedicamentos:
    """Saída do Especialista 2 (Medicamentos: estoque, cobertura, substitutos e reserva)."""

    medicamento_prescrito: str
    estoque_do_prescrito: ItemEstoqueMedicamento | None
    disponivel_em_estoque: bool
    cobertura_por_faixa_resumo: str
    substitutos_sugeridos: tuple[str, ...] = ()
    proposta_reserva: PropostaReservaMedicamento | None = None
    observacoes_farmacia: str = ""
    fontes_rag: tuple[str, ...] = ()
    status_hitl: StatusHitl = StatusHitl.PENDENTE_APROVACAO


@dataclass(frozen=True, slots=True)
class ParecerSeguranca:
    """Saída do Especialista 3 (Agente de Segurança & Parecer).

    Focado estritamente em segurança do paciente e apoio à triagem/medicação:
    não altera classificação de risco nem fila e não realiza ato médico (sem clinicar).
    """

    paciente_token: str
    historico: HistoricoPaciente
    alertas: tuple[AlertaSegurancaClinica, ...]
    resumo_seguranca_triagem: str
    pontos_atencao: tuple[str, ...] = ()
    alergias_nao_informadas: bool = False
    fontes_rag: tuple[str, ...] = ()

    @property
    def possui_alerta_critico(self) -> bool:
        return any(a.gravidade == GravidadeAlerta.CRITICA for a in self.alertas)
