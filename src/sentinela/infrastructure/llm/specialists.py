"""Os 3 Especialistas de P2 (plugáveis nos grafos LangGraph de P3).

Alinhados à PROPOSTA.md atual, com foco reforçado em triagem e restrição explícita
de NÃO clinicar (sem diagnóstico médico, sem prescrição e sem conduta clínica):
1. TriagemFilaSpecialist: Triagem Manchester + proposta determinística de fila (HITL).
2. MedicamentosSpecialist: Estoque, previsão de duração, substituto e reserva (HITL).
3. SegurancaParecerSpecialist: Histórico + Bulário/Diretrizes -> alertas e parecer de segurança
   (não altera classificação de risco nem fila).

Dependem apenas de Portas. Jamais executam escritas autônomas via MCP.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

from sentinela.application.ports import (
    ClinicalMcpReadPort,
    MedicamentosSpecialistPort,
    NormativeRagPort,
    SegurancaParecerSpecialistPort,
    TriagemFilaSpecialistPort,
)
from sentinela.domain.entities import (
    AnaliseMedicamentos,
    ExtracaoTriagem,
    FichaTecnicaTriagem,
    HistoricoPaciente,
    ItemEstoqueMedicamento,
    ItemFilaAtendimento,
    ParecerSeguranca,
    ResultadoTriagemFila,
    TrechoNormativo,
)
from sentinela.domain.exceptions import ValidacaoClinicaError
from sentinela.domain.value_objects import (
    CorManchester,
    TemaBulario,
)
from sentinela.infrastructure.llm.gemini_adapter import StructuredLlmPort
from sentinela.infrastructure.llm.schemas_llm import (
    AnaliseMedicamentosSchema,
    DecisaoTriagemFilaSchema,
    ExtracaoTriagemSchema,
    ParecerSegurancaSchema,
    PrevisaoEstoqueSchema,
)
from sentinela.infrastructure.llm.xml_isolation import (
    XML_SECURITY_SYSTEM_GUARDRAIL,
    formatar_contexto_normativo_xml,
    isolar_estoque_farmacia_xml,
    isolar_extracao_triagem_xml,
    isolar_ficha_tecnica_xml,
    isolar_fila_mcp_xml,
    isolar_historico_paciente_xml,
    isolar_resultado_triagem_xml,
    sanitizar_texto_para_xml,
)


def _unicos(itens: Sequence[str]) -> list[str]:
    """Desduplica strings preservando ordem e ignorando diferenças de caixa/espaços."""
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


def _paciente_vulneravel(
    ficha: FichaTecnicaTriagem,
    historico: HistoricoPaciente | None = None,
) -> bool:
    """Identifica vulnerabilidade objetiva para priorização dentro da mesma cor de Manchester."""
    return bool(
        ficha.gestante_ou_puerpera
        or (ficha.idade is not None and (ficha.idade < 14 or ficha.idade >= 60))
        or (historico is not None and (historico.gestante or historico.idoso_ou_vulneravel))
    )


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


class TriagemFilaSpecialist(TriagemFilaSpecialistPort):
    """Especialista 1: Triagem & Fila (foco reforçado em Manchester + proposta HITL)."""

    def __init__(
        self,
        rag_port: NormativeRagPort,
        mcp_port: ClinicalMcpReadPort,
        llm_port: StructuredLlmPort,
        *,
        top_k: int = 5,
    ) -> None:
        self._rag = rag_port
        self._mcp = mcp_port
        self._llm = llm_port
        self._top_k = top_k

    def _extrair_dados_triagem(self, ficha: FichaTecnicaTriagem) -> ExtracaoTriagem:
        """Extrai sintomas, medicações citadas e sinais de alerta objetivos da ficha."""
        sistema = (
            "Você é um assistente especializado exclusivamente na etapa de TRIAGEM de urgência.\n"
            "Extraia em JSON estruturado a partir da ficha preenchida pelo enfermeiro:\n"
            "- sintomas_identificados: sintomas e sinais objetivos relatados;\n"
            "- medicacoes_citadas: medicações em uso ou relatadas na ficha;\n"
            "- sinais_alerta_triagem: sinais vitais críticos, dor intensa, gestação de risco ou "
            "outros red flags relevantes para classificação de Manchester;\n"
            "- observacoes_triagem: lacunas objetivas ou dados faltantes na ficha.\n"
            "NÃO formule hipóteses diagnósticas, NÃO prescreva e NÃO sugira conduta médica.\n\n"
            + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        prompt = "\n\n".join(
            [
                isolar_ficha_tecnica_xml(ficha),
                (
                    "Extraia os sintomas, medicações citadas e sinais de alerta "
                    "objetivos para triagem."
                ),
            ]
        )
        extracao_schema = self._llm.generate_structured(sistema, prompt, ExtracaoTriagemSchema)
        extracao = extracao_schema.to_domain()

        sintomas = tuple(
            _unicos(
                [
                    *extracao.sintomas_identificados,
                    *([ficha.queixa_principal] if ficha.queixa_principal.strip() else []),
                ]
            )
        )
        medicacoes = tuple(_unicos([*extracao.medicacoes_citadas, *ficha.medicacoes_relatadas]))
        return ExtracaoTriagem(
            sintomas_identificados=sintomas,
            medicacoes_citadas=medicacoes,
            sinais_alerta_triagem=extracao.sinais_alerta_triagem,
            observacoes_triagem=extracao.observacoes_triagem,
        )

    @staticmethod
    def _montar_consulta_manchester(
        ficha: FichaTecnicaTriagem, extracao: ExtracaoTriagem
    ) -> str:
        """Monta consulta semântica rica para recuperar fluxogramas e discriminadores Manchester."""
        partes: list[str] = [
            ficha.queixa_principal,
            *extracao.sintomas_identificados,
            *extracao.sinais_alerta_triagem,
            *ficha.comorbidades_relatadas,
        ]
        if ficha.gestante_ou_puerpera:
            partes.append(
                f"gestante {ficha.semanas_gestacao} semanas"
                if ficha.semanas_gestacao is not None
                else "gestante ou puérpera"
            )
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
        return " ; ".join(_unicos([p for p in partes if p])) or "classificação de risco geral"

    def triar_e_propor_fila(self, ficha: FichaTecnicaTriagem) -> ResultadoTriagemFila:
        """Executa triagem Manchester com RAG e propõe posição determinística na fila (HITL)."""
        if not ficha.queixa_principal or not ficha.queixa_principal.strip():
            raise ValidacaoClinicaError("A ficha de triagem deve conter queixa_principal.")

        extracao = self._extrair_dados_triagem(ficha)
        escopo = ficha.inferir_escopo_manchester()
        consulta = self._montar_consulta_manchester(ficha, extracao)

        trechos = _desduplicar_trechos(
            self._rag.buscar_protocolo_manchester(
                consulta, escopo=escopo, k=self._top_k, incluir_geral=True
            )
        )
        fila_atual = self._mcp.listar_fila_atendimento()

        sistema = (
            "Você é o Especialista de TRIAGEM & FILA baseado estritamente no Protocolo de "
            "Manchester.\n"
            "Seu papel é APENAS classificar o risco (VERMELHO, LARANJA, AMARELO, VERDE ou AZUL) "
            "avaliando sempre da cor mais grave para a menos grave, identificar o fluxograma e "
            "os discriminadores positivos e justificar a priorização na fila.\n"
            "NÃO emita diagnóstico médico, NÃO prescreva medicamentos e NÃO recomende conduta "
            "terapêutica clínica. Sua proposta de fila NÃO é efetivada sem aprovação humana.\n\n"
            + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        prompt = "\n\n".join(
            [
                isolar_ficha_tecnica_xml(ficha),
                isolar_extracao_triagem_xml(extracao),
                formatar_contexto_normativo_xml(trechos),
                isolar_fila_mcp_xml(fila_atual, posicao_sugerida=1),
                f"Classifique a prioridade conforme o Protocolo de Manchester "
                f"(escopo: {escopo.value}). "
                "Avalie da cor mais grave (VERMELHO) para a menos grave (AZUL) usando apenas os "
                "parâmetros objetivos da triagem e os discriminadores recuperados no RAG.",
            ]
        )
        decisao = self._llm.generate_structured(sistema, prompt, DecisaoTriagemFilaSchema)

        vulneravel = _paciente_vulneravel(ficha)
        posicao_deterministica = calcular_posicao_fila_sugerida(
            decisao.cor, fila_atual, vulneravel=vulneravel
        )

        return decisao.to_domain(
            paciente_token=ficha.paciente_token,
            escopo_aplicado=escopo,
            extracao_triagem=extracao,
            posicao_fila_sugerida=posicao_deterministica,
            fontes_rag=_fontes(trechos),
        )


class MedicamentosSpecialist(MedicamentosSpecialistPort):
    """Especialista 2: Medicamentos (MCP Estoque + RAG Bulário -> Substituto e Reserva HITL)."""

    def __init__(
        self,
        rag_port: NormativeRagPort,
        mcp_port: ClinicalMcpReadPort,
        llm_port: StructuredLlmPort,
        *,
        top_k: int = 4,
    ) -> None:
        self._rag = rag_port
        self._mcp = mcp_port
        self._llm = llm_port
        self._top_k = top_k

    @staticmethod
    def prever_duracao_estoque(
        llm: StructuredLlmPort,
        estoque: Sequence[ItemEstoqueMedicamento],
        consumo_diario: Mapping[int, Mapping[date, int]],
        hoje: date,
    ) -> dict[int, int]:
        """Estima, por medicamento, em quantos dias o estoque disponível acaba.

        Uma só chamada ao modelo para todos. Não depende do RAG nem do MCP, por isso é
        estático. Quem não tem unidade disponível recebe 0 sem consultar o modelo.
        """
        previsoes = {i.medicamento_id: 0 for i in estoque if i.disponivel <= 0}
        pendentes = [i for i in estoque if i.disponivel > 0]
        if not pendentes:
            return previsoes

        linhas = [f'<estoque_para_previsao hoje="{hoje.isoformat()}">']
        for item in pendentes:
            dias = consumo_diario.get(item.medicamento_id, {})
            historico = "; ".join(f"{d.isoformat()}: {q}" for d, q in sorted(dias.items()))
            linhas.append(
                f'  <medicamento id="{item.medicamento_id}" '
                f'principio_ativo="{sanitizar_texto_para_xml(item.principio_ativo)}" '
                f'apresentacao="{sanitizar_texto_para_xml(item.apresentacao)}" '
                f'disponivel="{item.disponivel}" minimo="{item.estoque_minimo}">'
                f"<consumo_por_dia>{historico or 'sem_historico'}</consumo_por_dia>"
                "</medicamento>"
            )
        linhas.append("</estoque_para_previsao>")

        sistema = (
            "Você é o Especialista de MEDICAMENTOS E FARMÁCIA da unidade.\n"
            "Estime em quantos dias, a partir de hoje, o estoque DISPONÍVEL de cada medicamento "
            "vai acabar.\n"
            "Analise o histórico de uso por dia: ritmo recente, tendência e picos. Data sem "
            "registro dentro do período significa que não houve uso.\n"
            "Sem histórico, estime assim mesmo, pela quantidade disponível, pelo medicamento e "
            "pela apresentação, considerando o uso típico em uma UBS ou UPA.\n"
            "Responda um número inteiro de dias para TODOS os ids recebidos. Não sugira conduta "
            "clínica.\n\n" + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        saida = llm.generate_structured(sistema, "\n".join(linhas), PrevisaoEstoqueSchema)

        ids = {i.medicamento_id for i in pendentes}
        for previsao in saida.previsoes:
            if previsao.medicamento_id in ids and previsao.dias_restantes >= 0:
                previsoes[previsao.medicamento_id] = previsao.dias_restantes
        return previsoes

    def analisar_medicamento(
        self,
        medicamento_prescrito: str,
        *,
        paciente_token: str | None = None,
        alergias_conhecidas: Sequence[str] = (),
        comorbidades: Sequence[str] = (),
        gestante: bool = False,
        idade: int | None = None,
        quantidade: int = 1,
        dias_demanda: int = 30,
    ) -> AnaliseMedicamentos:
        """Verifica estoque, consumo, substitutos e propõe reserva (HITL)."""
        med_limpo = (medicamento_prescrito or "").strip()
        if not med_limpo:
            raise ValidacaoClinicaError("Informe o medicamento prescrito para análise de estoque.")
        if quantidade < 1:
            raise ValidacaoClinicaError("A quantidade solicitada para reserva deve ser >= 1.")

        alergias_list = list(alergias_conhecidas)
        comorbidades_list = list(comorbidades)
        eh_gestante = gestante

        if paciente_token:
            historico = self._mcp.consultar_historico_paciente(paciente_token)
            alergias_list.extend(historico.alergias)
            comorbidades_list.extend(historico.comorbidades)
            eh_gestante = eh_gestante or historico.gestante

        alergias = _unicos(alergias_list)
        comorbidades_norm = _unicos(comorbidades_list)

        estoque_completo = self._mcp.verificar_estoque_e_demanda(
            principio_ativo=None, dias=dias_demanda
        )
        chave_prescrito = med_limpo.casefold()
        estoque_prescrito: ItemEstoqueMedicamento | None = next(
            (
                i
                for i in estoque_completo
                if i.principio_ativo.strip().casefold() == chave_prescrito
            ),
            None,
        )
        disponiveis_por_id = {
            item.medicamento_id: item for item in estoque_completo if item.disponivel >= quantidade
        }

        trechos: list[TrechoNormativo] = []
        trechos += self._rag.buscar_diretrizes_bulario(
            f"{med_limpo} substituto alternativa terapêutica equivalente",
            tema=TemaBulario.MONOGRAFIAS_ANTIMICROBIANOS,
            k=self._top_k,
        )
        if alergias:
            trechos += self._rag.buscar_diretrizes_bulario(
                f"alergia {' '.join(alergias)} reação cruzada alternativa {med_limpo}",
                tema=TemaBulario.ALERGIAS_REACOES_CRUZADAS,
                k=self._top_k,
            )
        if eh_gestante or comorbidades_norm or (idade is not None and (idade < 14 or idade >= 60)):
            grupos = [
                g
                for g, ativo in (
                    ("gestante", eh_gestante),
                    ("criança", idade is not None and idade < 14),
                    ("idoso", idade is not None and idade >= 60),
                )
                if ativo
            ]
            trechos += self._rag.buscar_diretrizes_bulario(
                f"contraindicação {' '.join(grupos)} {' '.join(comorbidades_norm)} {med_limpo}",
                tema=TemaBulario.CONTRAINDICACOES_GRUPOS_RISCO,
                k=self._top_k,
            )
        trechos = _desduplicar_trechos(trechos)

        sistema = (
            "Você é o Especialista de MEDICAMENTOS E FARMÁCIA da unidade.\n"
            "Seu papel é verificar a disponibilidade no estoque, informar a previsão de duração "
            "(previsao_dias) e o consumo por faixa etária, "
            "sugerir alternativas/substitutos farmacológicos DISPONÍVEIS em "
            "estoque quando houver falta ou incompatibilidade com alergias registradas e propor "
            "uma reserva sujeita a aprovação humana (HITL).\n"
            "REGRAS ESTRITAS:\n"
            "- NÃO realize ato médico (não prescreva, não diagnostique, não defina tratamento);\n"
            "- Escolha `medicamento_id_reserva` SOMENTE dentre os IDs presentes em "
            "<estoque_farmacia_mcp> com `disponivel` suficiente;\n"
            "- A reserva nunca dá baixa no estoque; a baixa só ocorre após confirmação de "
            "administração pelo enfermeiro.\n\n"
            + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        prompt = "\n\n".join(
            [
                isolar_estoque_farmacia_xml(
                    med_limpo,
                    estoque_completo,
                    alergias_conhecidas=alergias,
                    comorbidades=comorbidades_norm,
                    gestante=eh_gestante,
                    idade=idade,
                ),
                formatar_contexto_normativo_xml(trechos),
                f"Quantidade solicitada: {quantidade}. Analise o estoque do medicamento "
                f"'{sanitizar_texto_para_xml(med_limpo)}', resuma a previsão de duração e o "
                "consumo e "
                "proponha substituto/reserva apenas se seguro e disponível em estoque.",
            ]
        )
        saida = self._llm.generate_structured(sistema, prompt, AnaliseMedicamentosSchema)
        return saida.to_domain(
            medicamento_prescrito=med_limpo,
            estoque_do_prescrito=estoque_prescrito,
            estoque_disponivel_por_id=disponiveis_por_id,
            quantidade=quantidade,
            fontes_rag=_fontes(trechos),
        )


class SegurancaParecerSpecialist(SegurancaParecerSpecialistPort):
    """Especialista 3: Segurança & Parecer (MCP Histórico + RAG Bulário).

    Cruza dados da triagem, histórico e medicações (em uso, prescritas e substitutas).
    Não altera a classificação de risco nem a fila e não clinica.
    """

    def __init__(
        self,
        rag_port: NormativeRagPort,
        mcp_port: ClinicalMcpReadPort,
        llm_port: StructuredLlmPort,
        *,
        top_k: int = 4,
    ) -> None:
        self._rag = rag_port
        self._mcp = mcp_port
        self._llm = llm_port
        self._top_k = top_k

    def analisar_seguranca_e_parecer(
        self,
        ficha: FichaTecnicaTriagem,
        triagem: ResultadoTriagemFila | None = None,
        *,
        medicamento_prescrito: str | None = None,
        substitutos_sugeridos: Sequence[str] = (),
        alergias_status: str = "nao_informado",
    ) -> ParecerSeguranca:
        """Cruza triagem, histórico e medicações com diretrizes/bulário sem alterar risco/fila."""
        historico: HistoricoPaciente = self._mcp.consultar_historico_paciente(ficha.paciente_token)

        meds_triagem = triagem.extracao_triagem.medicacoes_citadas if triagem is not None else ()
        medicamentos = _unicos(
            [
                *ficha.medicacoes_relatadas,
                *meds_triagem,
                *historico.medicacoes_em_uso,
                *([medicamento_prescrito] if medicamento_prescrito else []),
                *substitutos_sugeridos,
            ]
        )
        alergias = _unicos([*ficha.alergias_relatadas_triagem, *historico.alergias])
        comorbidades = _unicos([*ficha.comorbidades_relatadas, *historico.comorbidades])
        idoso = (ficha.idade is not None and ficha.idade >= 60) or historico.idoso_ou_vulneravel
        crianca = ficha.idade is not None and ficha.idade < 14
        gestante = ficha.gestante_ou_puerpera or historico.gestante

        alergias_nao_informadas = (
            alergias_status == "nao_informado" and not ficha.nega_alergias and len(alergias) == 0
        )

        trechos: list[TrechoNormativo] = []
        base_meds = " ".join(medicamentos)
        if alergias:
            trechos += self._rag.buscar_diretrizes_bulario(
                f"alergia {' '.join(alergias)} reação cruzada {base_meds}".strip(),
                tema=TemaBulario.ALERGIAS_REACOES_CRUZADAS,
                k=self._top_k,
            )
        if len(medicamentos) >= 2:
            trechos += self._rag.buscar_diretrizes_bulario(
                f"interação medicamentosa {base_meds}",
                tema=TemaBulario.INTERACOES,
                k=self._top_k,
            )
        if gestante or crianca or idoso or comorbidades:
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
                f"contraindicação {' '.join(grupos)} {' '.join(comorbidades)} {base_meds}".strip(),
                tema=TemaBulario.CONTRAINDICACOES_GRUPOS_RISCO,
                k=self._top_k,
            )
        if medicamentos:
            trechos += self._rag.buscar_diretrizes_bulario(
                f"segurança precauções {base_meds}",
                tema=TemaBulario.MONOGRAFIAS_ANTIMICROBIANOS,
                k=max(2, self._top_k // 2),
            )
        trechos = _desduplicar_trechos(trechos)

        blocos_prompt = [
            isolar_ficha_tecnica_xml(ficha),
            isolar_historico_paciente_xml(historico, alergias_status=alergias_status),
        ]
        if triagem is not None:
            blocos_prompt.append(isolar_resultado_triagem_xml(triagem))
        if medicamento_prescrito or substitutos_sugeridos:
            meds_avaliacao = ", ".join(
                _unicos(
                    [
                        *([f"prescrito: {medicamento_prescrito}"] if medicamento_prescrito else []),
                        *[f"substituto: {s}" for s in substitutos_sugeridos],
                    ]
                )
            )
            blocos_prompt.append(
                "<medicamentos_em_avaliacao>"
                f"{sanitizar_texto_para_xml(meds_avaliacao)}"
                "</medicamentos_em_avaliacao>"
            )
        blocos_prompt.append(formatar_contexto_normativo_xml(trechos))
        blocos_prompt.append(
            "Emita alertas de segurança fundamentados SOMENTE no contexto normativo e nos dados "
            "fornecidos, além de um resumo objetivo de triagem e segurança. "
            "Se alergias_status='nao_informado' e não houver negação explícita, sinalize em "
            "pontos_atencao que alergias ainda não foram confirmadas. "
            "NÃO altere cor/fila e NÃO emita diagnóstico médico ou prescrição."
        )

        sistema = (
            "Você é o Especialista de SEGURANÇA DO PACIENTE & PARECER.\n"
            "Cruze os dados da triagem, histórico do paciente e medicações (em uso, prescritas e "
            "substitutas) com o bulário/diretrizes para emitir alertas objetivos de alergias, "
            "reações cruzadas, interações, contraindicações por comorbidades/grupos de risco.\n"
            "REGRAS ESTRITAS:\n"
            "- NÃO altere a classificação de risco de Manchester nem a posição na fila;\n"
            "- NÃO realize ato médico (proibido diagnosticar, prescrever ou ditar conduta).\n\n"
            + XML_SECURITY_SYSTEM_GUARDRAIL
        )
        saida = self._llm.generate_structured(
            sistema, "\n\n".join(blocos_prompt), ParecerSegurancaSchema
        )
        return saida.to_domain(
            paciente_token=ficha.paciente_token,
            historico=historico,
            alergias_nao_informadas=alergias_nao_informadas,
            fontes_rag=_fontes(trechos),
        )
