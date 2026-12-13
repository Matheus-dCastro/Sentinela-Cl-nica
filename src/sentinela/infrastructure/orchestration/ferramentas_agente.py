"""Ferramentas do agente único: leitura do MCP (P1) e busca no RAG (P2).

Só leitura. As escritas (histórico, fila, reserva, administração) continuam com a API,
depois da aprovação humana, como nas outras arquiteturas. Toda saída que contém texto
vindo de fora é isolada em XML, porque é dado e nunca instrução.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from langchain_core.tools import BaseTool, tool
from langgraph.prebuilt import InjectedState

from sentinela.application.ports import ClinicalMcpReadPort, NormativeRagPort
from sentinela.domain.value_objects import EscopoManchester, TemaBulario
from sentinela.infrastructure.llm.xml_isolation import (
    formatar_contexto_normativo_xml,
    isolar_historico_paciente_xml,
    sanitizar_texto_para_xml,
)

EscopoLiteral = Literal["adulto", "pediatria", "obstetricia", "geral"]
TemaLiteral = Literal[
    "interacoes",
    "alergias_reacoes_cruzadas",
    "contraindicacoes_grupos_risco",
    "monografias_antimicrobianos",
]


def criar_ferramentas(
    mcp: ClinicalMcpReadPort, rag: NormativeRagPort, *, top_k: int = 5
) -> list[BaseTool]:
    """Monta as ferramentas sobre as portas da chamada atual."""

    @tool
    def consultar_historico_paciente(
        paciente_token: str, estado: Annotated[dict[str, Any], InjectedState]
    ) -> str:
        """Histórico do paciente: alergias, comorbidades, medicações em uso, gestação,
        vulnerabilidade e atendimentos anteriores."""
        historico = mcp.consultar_historico_paciente(paciente_token)
        status = estado.get("alergias_status") or "nao_informado"
        return isolar_historico_paciente_xml(historico, alergias_status=status)

    @tool
    def listar_fila_atendimento() -> str:
        """Fila de atendimento atual: cor, posição, tempo de espera e vulnerabilidade."""
        linhas = ["<fila_atendimento_mcp>"]
        for item in mcp.listar_fila_atendimento():
            linhas.append(
                f'  <paciente token="{sanitizar_texto_para_xml(item.paciente_token)}" '
                f'cor="{item.cor.value}" posicao="{item.posicao_atual}" '
                f'espera_min="{item.tempo_espera_minutos}" '
                f'vulnerabilidade="{sanitizar_texto_para_xml(item.vulnerabilidade)}" />'
            )
        linhas.append("</fila_atendimento_mcp>")
        return "\n".join(linhas)

    @tool
    def verificar_estoque_e_demanda(principio_ativo: str | None = None) -> str:
        """Estoque da farmácia: id, disponível, mínimo, consumo por faixa etária e dias de
        cobertura. Sem princípio ativo, devolve o estoque inteiro."""
        linhas = ["<estoque_farmacia_mcp>"]
        for item in mcp.verificar_estoque_e_demanda(principio_ativo=principio_ativo):
            consumo = ", ".join(f"{faixa}: {qtd}" for faixa, qtd in item.consumo_por_faixa.items())
            linhas.append(
                f'  <item id="{item.medicamento_id}" '
                f'principio_ativo="{sanitizar_texto_para_xml(item.principio_ativo)}" '
                f'apresentacao="{sanitizar_texto_para_xml(item.apresentacao)}" '
                f'disponivel="{item.disponivel}" estoque_minimo="{item.estoque_minimo}" '
                f'abaixo_do_minimo="{str(item.abaixo_do_minimo).lower()}" '
                f'media_diaria="{item.media_diaria}" '
                f'dias_de_cobertura="{item.dias_de_cobertura}" '
                f'consumo_por_faixa="{sanitizar_texto_para_xml(consumo)}" />'
            )
        linhas.append("</estoque_farmacia_mcp>")
        return "\n".join(linhas)

    @tool
    def buscar_protocolo_manchester(consulta: str, escopo: EscopoLiteral = "adulto") -> str:
        """Busca fluxogramas e discriminadores do Protocolo de Manchester."""
        trechos = rag.buscar_protocolo_manchester(
            consulta, escopo=EscopoManchester(escopo), k=top_k, incluir_geral=True
        )
        return formatar_contexto_normativo_xml(trechos)

    @tool
    def buscar_diretrizes_bulario(consulta: str, tema: TemaLiteral | None = None) -> str:
        """Busca no bulário e nas diretrizes: interações, alergias e reações cruzadas,
        contraindicações em grupos de risco e monografias."""
        trechos = rag.buscar_diretrizes_bulario(
            consulta, tema=TemaBulario(tema) if tema else None, k=top_k
        )
        return formatar_contexto_normativo_xml(trechos)

    return [
        consultar_historico_paciente,
        listar_fila_atendimento,
        verificar_estoque_e_demanda,
        buscar_protocolo_manchester,
        buscar_diretrizes_bulario,
    ]
