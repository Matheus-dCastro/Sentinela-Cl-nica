"""Os 3 Especialistas Clínicos da P2 (plugáveis nos grafos LangGraph de P3).

Dependem apenas de Portas. Jamais escrevem em fila/agenda: apenas propõem (HITL).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from sentinela.application.ports import (
    ClinicalMcpReadPort,
    ClinicalVisionPort,
    ColabVisionPreprocessPort,
    NormativeRagPort,
)
from sentinela.domain.entities import (
    AlertaSegurancaClinica,
    AvaliacaoSegurancaHistorico,
    ClassificacaoRiscoPreliminar,
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ItemFilaAtendimento,
    ParecerApoioClinico,
    ResultadoExtracaoVisao,
    TrechoNormativo,
)
from sentinela.domain.exceptions import SentinelaDomainError
from sentinela.domain.value_objects import (
    CorManchester,
    EscopoManchester,
    GravidadeAlerta,
    NivelLegibilidade,
    TemaBulario,
)
from sentinela.infrastructure.llm.gemini_adapter import StructuredLlmPort
from sentinela.infrastructure.llm.schemas_llm import (
    AvaliacaoSegurancaSchema,
    DecisaoManchesterSchema,
    SinteseApoioClinicoSchema,
)
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    formatar_contexto_normativo_xml,
    isolar_extracao_visao_xml,
    isolar_ficha_tecnica_xml,
    isolar_fila_agenda_xml,
    isolar_historico_paciente_xml,
    isolar_resumo_triagem_seguranca_xml,
)

logger = logging.getLogger(__name__)


def _mais_grave(a: CorManchester, b: CorManchester | None) -> CorManchester:
    if b is None:
        return a
    return a if a.prioridade_numerica <= b.prioridade_numerica else b


def _unicos(itens: Sequence[str]) -> list[str]:
    vistos: dict[str, str] = {}
    for item in itens:
        chave = item.strip().casefold()
        if chave and chave not in vistos:
            vistos[chave] = item.strip()
    return list(vistos.values())


def _desduplicar_trechos(trechos: Sequence[TrechoNormativo]) -> list[TrechoNormativo]:
    vistos: set[str] = set()
    saida: list[TrechoNormativo] = []
    for t in trechos:
        if t.chunk_id not in vistos:
            vistos.add(t.chunk_id)
            saida.append(t)
    return saida


def _fontes(trechos: Sequence[TrechoNormativo]) -> tuple[str, ...]:
    return tuple(_unicos([f"{t.arquivo} ({t.secao})" for t in trechos]))


def calcular_posicao_fila_sugerida(
    cor_final: CorManchester,
    fila: Sequence[ItemFilaAtendimento],
    *,
    vulneravel: bool = False,
) -> int:
    """Posição (1-based) determinística: antes de todos menos graves; na mesma cor,
    vulneráveis passam à frente de quem não é, respeitando o tempo de espera."""
    ordenada = sorted(fila, key=lambda i: i.posicao_atual)
    posicao = 1
    for item in ordenada:
        if item.cor.prioridade_numerica < cor_final.prioridade_numerica:
            posicao += 1
        elif item.cor == cor_final:
            item_vuln = bool(item.vulnerabilidade.strip())
            if item_vuln and not vulneravel:
                posicao += 1
            elif item_vuln == vulneravel and item.tempo_espera_minutos > 0:
                posicao += 1
    return posicao


class TriagemVisaoSpecialist:
    """Especialista 1: Triagem & Visão (VLM + RAG Manchester)."""

    def __init__(
        self,
        rag_port: NormativeRagPort,
        vision_port: ClinicalVisionPort,
        llm_port: StructuredLlmPort,
        preprocess_port: ColabVisionPreprocessPort | None = None,
        top_k: int = 5,
    ) -> None:
        self._rag = rag_port
        self._vision = vision_port
        self._llm = llm_port
        self._pre = preprocess_port
        self._top_k = top_k

    def _extrair(
        self, ficha: FichaTecnicaTriagem, image_bytes: bytes | None, mime_type: str
    ) -> ResultadoExtracaoVisao:
        if not image_bytes:
            return ResultadoExtracaoVisao(
                sintomas_identificados=(ficha.queixa_principal,) if ficha.queixa_principal else (),
                medicacoes_citadas=ficha.medicacoes_relatadas,
                nivel_legibilidade=NivelLegibilidade.AUSENTE,
                observacoes_visao="Sem imagem anexada; dados derivados exclusivamente da ficha.",
            )
        ocr_hint: str | None = None
        if self._pre is not None:
            try:
                meta = self._pre.preprocess_or_ocr(image_bytes, mime_type)
                texto = meta.get("ocr_text")
                ocr_hint = texto if isinstance(texto, str) and texto.strip() else None
            except SentinelaDomainError as exc:
                logger.warning("Pré-processamento Colab falhou; seguindo sem OCR auxiliar: %s", exc)
        return self._vision.extrair_dados_documento(
            ficha_xml_isolada=isolar_ficha_tecnica_xml(ficha),
            image_bytes=image_bytes,
            mime_type=mime_type,
            ocr_hint=ocr_hint,
        )

    def classificar(
        self,
        ficha: FichaTecnicaTriagem,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
    ) -> ClassificacaoRiscoPreliminar:
        extracao = self._extrair(ficha, image_bytes, mime_type)
        escopo = ficha.inferir_escopo_manchester()

        partes = [ficha.queixa_principal, *extracao.sintomas_identificados]
        sv = ficha.sinais_vitais
        if sv is not None:
            for nome, val in (
                ("PAS", sv.pas_mmhg),
                ("PAD", sv.pad_mmhg),
                ("FC", sv.fc_bpm),
                ("FR", sv.fr_irpm),
                ("temperatura", sv.temperatura_c),
                ("SpO2", sv.spo2_percent),
                ("glicemia", sv.glicemia_mg_dl),
                ("Glasgow", sv.glasgow),
                ("dor EVA", sv.eva_dor),
            ):
                if val is not None:
                    partes.append(f"{nome} {val}")
        consulta = " ; ".join(_unicos([p for p in partes if p])) or "classificação de risco geral"

        trechos = _desduplicar_trechos(
            self._rag.buscar_protocolo_manchester(
                consulta, escopo=escopo, k=self._top_k, incluir_geral=True
            )
        )
        prompt = "\n\n".join(
            [
                isolar_ficha_tecnica_xml(ficha),
                isolar_extracao_visao_xml(extracao),
                formatar_contexto_normativo_xml(trechos),
                "Classifique a prioridade conforme o Protocolo de Manchester "
                f"(escopo: {escopo.value}). Avalie da cor mais grave para a menos grave.",
            ]
        )
        sistema = (
            "Você é o Especialista de Triagem do Protocolo de Manchester. "
            "Não emite diagnóstico médico; apenas classifica a prioridade.\n"
            + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        decisao = self._llm.generate_structured(sistema, prompt, DecisaoManchesterSchema)
        return decisao.to_domain(
            escopo_aplicado=escopo, fontes_rag=_fontes(trechos), extracao_visao=extracao
        )


class HistoricoSegurancaSpecialist:
    """Especialista 2: Histórico & Segurança Clínica (MCP + RAG Bulário)."""

    def __init__(
        self,
        rag_port: NormativeRagPort,
        mcp_port: ClinicalMcpReadPort,
        llm_port: StructuredLlmPort,
        top_k: int = 4,
    ) -> None:
        self._rag = rag_port
        self._mcp = mcp_port
        self._llm = llm_port
        self._top_k = top_k

    def analisar_seguranca(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ClassificacaoRiscoPreliminar,
    ) -> AvaliacaoSegurancaHistorico:
        historico: HistoricoPaciente = self._mcp.consultar_historico_paciente(ficha.paciente_token)
        extr = triagem.extracao_visao

        medicamentos = _unicos(
            [*ficha.medicacoes_relatadas, *extr.medicacoes_citadas, *historico.medicacoes_em_uso]
        )
        alergias = _unicos([*ficha.alergias_relatadas_triagem, *historico.alergias])
        idoso = (ficha.idade is not None and ficha.idade >= 60) or historico.idoso_ou_vulneravel
        crianca = ficha.idade is not None and ficha.idade < 14
        gestante = ficha.gestante_ou_puerpera or historico.gestante

        trechos: list[TrechoNormativo] = []
        base = " ".join(medicamentos)
        if alergias and (medicamentos or alergias):
            trechos += self._rag.buscar_diretrizes_bulario(
                f"alergia {' '.join(alergias)} reação cruzada {base}".strip(),
                tema=TemaBulario.ALERGIAS_REACOES_CRUZADAS,
                k=self._top_k,
            )
        if len(medicamentos) >= 2:
            trechos += self._rag.buscar_diretrizes_bulario(
                f"interação medicamentosa {base}",
                tema=TemaBulario.INTERACOES,
                k=self._top_k,
            )
        if gestante or crianca or idoso or historico.comorbidades:
            grupos = [
                g
                for g, ativo in (
                    ("gestante", gestante),
                    ("criança", crianca),
                    ("idoso", idoso),
                )
                if ativo
            ]
            trechos += self._rag.buscar_diretrizes_bulario(
                f"contraindicação {' '.join(grupos)} {' '.join(historico.comorbidades)} {base}",
                tema=TemaBulario.CONTRAINDICACOES_GRUPOS_RISCO,
                k=self._top_k,
            )
        if medicamentos:
            trechos += self._rag.buscar_diretrizes_bulario(
                f"dose máxima segurança {base}",
                tema=TemaBulario.MONOGRAFIAS_ANTIMICROBIANOS,
                k=max(2, self._top_k // 2),
            )
        trechos = _desduplicar_trechos(trechos)

        prompt = "\n\n".join(
            [
                isolar_ficha_tecnica_xml(ficha),
                isolar_historico_paciente_xml(historico),
                isolar_resumo_triagem_seguranca_xml(triagem),
                formatar_contexto_normativo_xml(trechos),
                "Emita alertas de segurança fundamentados SOMENTE no contexto normativo e nos "
                "dados clínicos. Só sugira reclassificação se for MAIS urgente que a cor atual.",
            ]
        )
        sistema = (
            "Você é o Especialista de Histórico e Segurança Clínica. Cruze medicações, alergias, "
            "comorbidades e grupos de risco com o bulário.\n" + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        saida = self._llm.generate_structured(sistema, prompt, AvaliacaoSegurancaSchema)
        return saida.to_domain(
            paciente_token=ficha.paciente_token,
            historico=historico,
            cor_preliminar=triagem.cor,
            fontes_rag=_fontes(trechos),
        )


class ApoioClinicoFilaAgendaSpecialist:
    """Especialista 3: Apoio Clínico, Agenda & Fila (somente leitura MCP + proposta HITL)."""

    def __init__(self, mcp_port: ClinicalMcpReadPort, llm_port: StructuredLlmPort) -> None:
        self._mcp = mcp_port
        self._llm = llm_port

    def consolidar_parecer(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ClassificacaoRiscoPreliminar,
        seguranca: AvaliacaoSegurancaHistorico,
    ) -> ParecerApoioClinico:
        cor_final = _mais_grave(triagem.cor, seguranca.risco_reclassificado)
        obst = triagem.escopo_aplicado == EscopoManchester.OBSTETRICIA
        tempo_alvo = cor_final.tempo_alvo_minutos(obstetricia=obst)

        fila = self._mcp.listar_fila_atendimento()
        slots = self._mcp.consultar_agenda_medica(urgencia=cor_final.value)
        criticos: tuple[AlertaSegurancaClinica, ...] = tuple(
            a
            for a in seguranca.alertas
            if a.gravidade in (GravidadeAlerta.CRITICA, GravidadeAlerta.ALTA)
        )
        vulneravel = bool(
            seguranca.possui_alerta_critico
            or ficha.gestante_ou_puerpera
            or seguranca.historico.idoso_ou_vulneravel
            or (ficha.idade is not None and (ficha.idade < 14 or ficha.idade >= 60))
        )
        posicao = calcular_posicao_fila_sugerida(cor_final, fila, vulneravel=vulneravel)

        prompt = "\n\n".join(
            [
                isolar_ficha_tecnica_xml(ficha),
                isolar_resumo_triagem_seguranca_xml(triagem, seguranca),
                isolar_fila_agenda_xml(fila, slots, posicao),
                f"Cor final: {cor_final.value}; tempo-alvo: {tempo_alvo} min. "
                "Redija o parecer ao médico. Escolha slot_id SOMENTE dentre os slots listados.",
            ]
        )
        sistema = (
            "Você é o Especialista de Apoio Clínico. Suas propostas de fila e agenda NÃO são "
            "efetivadas sem aprovação humana.\n" + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        sintese = self._llm.generate_structured(sistema, prompt, SinteseApoioClinicoSchema)
        return sintese.to_domain(
            paciente_token=ficha.paciente_token,
            cor_final=cor_final,
            tempo_alvo_minutos=tempo_alvo,
            alertas_criticos=criticos,
            posicao_fila_sugerida=posicao,
            slots_disponiveis=slots,
        )
