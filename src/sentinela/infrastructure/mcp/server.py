"""Servidor MCP do Sentinela Clínica (stdio).

Uso: `uv run python -m sentinela.infrastructure.mcp.server`
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from sentinela.domain.exceptions import FerramentaMcpError
from sentinela.infrastructure.db.repository import RepositorioClinico
from sentinela.infrastructure.mcp.schemas import EstoqueResposta, HistoricoResposta
from sentinela.main.config import load_settings


def criar_servidor(repositorio: RepositorioClinico) -> FastMCP:
    # mask_error_details: erros do banco não vazam detalhes para o modelo.
    mcp = FastMCP("sentinela", mask_error_details=True)

    @mcp.tool()
    def consultar_historico_paciente(
        paciente_token: Annotated[str, Field(pattern=r"^PAC-\d{4,}$")],
    ) -> HistoricoResposta:
        """Alergias, comorbidades, medicações em uso e atendimentos de um paciente, pelo código.

        `alergias_status` igual a `nao_informado` significa que ninguém perguntou:
        não trate como ausência de alergias.
        """
        try:
            historico, alergias_status = repositorio.consultar_historico(paciente_token)
        except FerramentaMcpError as erro:
            raise ToolError(str(erro)) from erro
        return HistoricoResposta(alergias_status=alergias_status, **asdict(historico))

    @mcp.tool()
    def verificar_estoque_e_demanda(
        principio_ativo: str | None = None,
        dias: Annotated[int, Field(ge=1, le=365)] = 30,
    ) -> EstoqueResposta:
        """Estoque da farmácia, consumo por faixa etária e dias de cobertura.

        Sem `principio_ativo`, lista todos os medicamentos.
        """
        try:
            itens = repositorio.consultar_estoque(principio_ativo, dias)
        except FerramentaMcpError as erro:
            raise ToolError(str(erro)) from erro
        return EstoqueResposta(periodo_dias=dias, medicamentos=itens)

    return mcp


def main() -> None:
    repositorio = RepositorioClinico(load_settings().psycopg_dsn)
    criar_servidor(repositorio).run(show_banner=False)


if __name__ == "__main__":
    main()
