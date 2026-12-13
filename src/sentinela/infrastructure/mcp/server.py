"""Servidor MCP do Sentinela Clínica (stdio).

Uso: `uv run python -m sentinela.infrastructure.mcp.server`
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from sentinela.domain.exceptions import SentinelaDomainError
from sentinela.infrastructure.db.repository import RepositorioClinico
from sentinela.infrastructure.mcp.schemas import (
    EstoqueResposta,
    FilaResposta,
    HistoricoResposta,
    Prescricao,
    RegistroResposta,
    ReservaResposta,
)
from sentinela.infrastructure.security import mascarar_entrada
from sentinela.main.config import load_settings

Token = Annotated[str, Field(pattern=r"^PAC-\d{4,}$")]


@contextmanager
def _erros_visiveis() -> Iterator[None]:
    """Repassa ao cliente só as mensagens escritas pelo próprio sistema."""
    try:
        yield
    except SentinelaDomainError as erro:
        raise ToolError(str(erro)) from erro


def criar_servidor(
    repositorio: RepositorioClinico, *, somente_leitura: bool = False
) -> FastMCP:
    """`somente_leitura=True` é o servidor a entregar a um modelo sem aprovação humana."""
    # mask_error_details: erros do banco não vazam detalhes para o modelo.
    mcp = FastMCP("sentinela", mask_error_details=True)

    @mcp.tool()
    def consultar_historico_paciente(paciente_token: Token) -> HistoricoResposta:
        """Alergias, comorbidades, medicações em uso e atendimentos de um paciente, pelo código.

        `alergias_status` igual a `nao_informado` significa que ninguém perguntou:
        não trate como ausência de alergias.
        """
        with _erros_visiveis():
            historico, alergias_status = repositorio.consultar_historico(paciente_token)
        nome = repositorio.nome_do_paciente(paciente_token)
        # A IA não vê nome nem CPF escritos em texto livre; a tela lê o repositório.
        dados = {
            campo: [mascarar_entrada(t, [nome])[0] for t in valor]
            if isinstance(valor, tuple) else valor
            for campo, valor in asdict(historico).items()
        }
        return HistoricoResposta(alergias_status=alergias_status, **dados)

    @mcp.tool()
    def verificar_estoque_e_demanda(
        principio_ativo: str | None = None,
        dias: Annotated[int, Field(ge=1, le=365)] = 30,
    ) -> EstoqueResposta:
        """Estoque da farmácia, consumo por faixa etária e dias de cobertura.

        Sem `principio_ativo`, lista todos os medicamentos.
        """
        with _erros_visiveis():
            itens = repositorio.consultar_estoque(principio_ativo, dias)
        return EstoqueResposta(periodo_dias=dias, medicamentos=itens)

    if somente_leitura:
        return mcp

    # Gravações: chamar somente depois da aprovação humana (HITL).

    @mcp.tool()
    def registrar_no_historico(
        paciente_token: Token,
        registrado_por: Literal["enfermeiro", "medico"],
        profissional: str,
        alergias: list[str] | None = None,
        nega_alergias: bool = False,
        comorbidades: list[str] | None = None,
        medicacoes_em_uso: list[str] | None = None,
        queixa_principal: str | None = None,
        sinais_vitais: dict[str, float] | None = None,
        gestante: bool = False,
        observacoes: str = "",
        cor: Literal["VERMELHO", "LARANJA", "AMARELO", "VERDE", "AZUL"] | None = None,
        atendimento_id: int | None = None,
        indicacoes_medicas: str = "",
        prescricoes: list[Prescricao] | None = None,
    ) -> RegistroResposta:
        """Grava a triagem (enfermeiro) ou as indicações e prescrições (médico).

        Um registro do médico tira o paciente da fila.
        """
        with _erros_visiveis():
            resultado = repositorio.registrar_no_historico(
                paciente_token,
                registrado_por,
                profissional,
                alergias=alergias or [],
                nega_alergias=nega_alergias,
                comorbidades=comorbidades or [],
                medicacoes_em_uso=medicacoes_em_uso or [],
                queixa_principal=queixa_principal,
                sinais_vitais=sinais_vitais,
                gestante=gestante,
                observacoes=observacoes,
                cor=cor,
                atendimento_id=atendimento_id,
                indicacoes_medicas=indicacoes_medicas,
                prescricoes=[p.model_dump() for p in prescricoes or []],
            )
        return RegistroResposta(**resultado)

    @mcp.tool()
    def gerenciar_fila_atendimento(
        acao: Literal["listar", "inserir"],
        atendimento_id: int | None = None,
        posicao: Annotated[int, Field(ge=1)] | None = None,
        vulnerabilidade: str = "",
        aprovado_por: str = "",
    ) -> FilaResposta:
        """Lista a fila ou, na triagem e com aprovação, insere um paciente. Devolve a fila."""
        with _erros_visiveis():
            if acao == "inserir":
                if atendimento_id is None or posicao is None:
                    raise ToolError("Para inserir, informe atendimento_id e posicao.")
                repositorio.inserir_na_fila(
                    atendimento_id, posicao, aprovado_por, vulnerabilidade
                )
            fila = repositorio.listar_fila()
        for item in fila:
            nome = repositorio.nome_do_paciente(item["paciente_token"])
            item["vulnerabilidade"] = mascarar_entrada(item["vulnerabilidade"], [nome])[0]
        return FilaResposta(fila=fila)

    @mcp.tool()
    def reservar_medicamento(
        prescricao_id: int,
        medicamento_id: int,
        quantidade: Annotated[int, Field(ge=1)],
        aprovado_por: str,
    ) -> ReservaResposta:
        """Separa o medicamento (pode ser um substituto do prescrito). Não baixa o estoque."""
        with _erros_visiveis():
            reserva_id = repositorio.reservar_medicamento(
                prescricao_id, medicamento_id, quantidade, aprovado_por
            )
        return ReservaResposta(reserva_id=reserva_id, status="reservada")

    @mcp.tool()
    def confirmar_administracao(
        reserva_id: int, enfermeiro: str, tomou: bool
    ) -> ReservaResposta:
        """O paciente tomou: baixa o estoque. Não tomou: cancela a reserva."""
        with _erros_visiveis():
            status = repositorio.confirmar_administracao(reserva_id, enfermeiro, tomou)
        return ReservaResposta(reserva_id=reserva_id, status=status)

    return mcp


def main() -> None:
    repositorio = RepositorioClinico(load_settings().psycopg_dsn)
    criar_servidor(repositorio).run(show_banner=False)


if __name__ == "__main__":
    main()
