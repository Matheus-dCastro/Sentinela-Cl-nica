"""Cliente HTTP da API para a tela.

A tela nunca fala com o banco nem com a IA: tudo passa pela API. Os erros da API viram
`ErroApi`, com a mensagem pronta para mostrar ao profissional.
"""

from __future__ import annotations

from typing import Any

import httpx


class ErroApi(Exception):
    """Erro devolvido pela API ou falha de conexão (`status` 0)."""

    def __init__(self, status: int, detalhe: str) -> None:
        super().__init__(detalhe)
        self.status = status
        self.detalhe = detalhe


def _detalhe(resposta: httpx.Response) -> str:
    try:
        corpo = resposta.json()
    except ValueError:
        return resposta.text[:200] or f"Erro {resposta.status_code} da API."
    if not isinstance(corpo, dict):
        return str(corpo)
    detalhe = corpo.get("detalhe", corpo.get("detail"))
    if isinstance(detalhe, list):  # validação do FastAPI
        partes = []
        for erro in detalhe:
            campo = ".".join(str(p) for p in erro.get("loc", [])[1:])
            partes.append(f"{campo}: {erro.get('msg', 'valor inválido')}")
        return "; ".join(partes)
    return str(detalhe) if detalhe is not None else f"Erro {resposta.status_code} da API."


class ClienteApi:
    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    @classmethod
    def desde_url(cls, url: str, timeout: float = 30.0) -> ClienteApi:
        return cls(httpx.Client(base_url=url.rstrip("/"), timeout=timeout))

    def _pedir(self, metodo: str, caminho: str, **kwargs: Any) -> Any:
        try:
            resposta = self._http.request(metodo, caminho, **kwargs)
        except httpx.HTTPError:
            raise ErroApi(0, "Não consegui falar com a API. Confira se ela está no ar.") from None
        if resposta.status_code >= 400:
            raise ErroApi(resposta.status_code, _detalhe(resposta))
        return resposta.json()

    # ------------------------------------------------------------------ geral
    def saude(self) -> dict[str, Any]:
        return self._pedir("GET", "/health")  # type: ignore[no-any-return]

    def motor(self) -> dict[str, Any]:
        """Arquitetura em uso (`atual`) e as disponíveis (`opcoes`)."""
        return self._pedir("GET", "/motor")  # type: ignore[no-any-return]

    def trocar_motor(self, nome: str) -> dict[str, Any]:
        return self._pedir("PUT", "/motor", json={"motor": nome})  # type: ignore[no-any-return]

    # ---------------------------------------------------------------- pacientes
    def buscar_pacientes(self, termo: str) -> list[dict[str, Any]]:
        return self._pedir("GET", "/pacientes", params={"busca": termo})  # type: ignore[no-any-return]

    def cadastrar_paciente(self, dados: dict[str, Any]) -> str:
        return str(self._pedir("POST", "/pacientes", json=dados)["paciente_token"])

    def obter_paciente(self, paciente_token: str) -> dict[str, Any]:
        return self._pedir("GET", f"/pacientes/{paciente_token}")  # type: ignore[no-any-return]

    def historico(self, paciente_token: str) -> dict[str, Any]:
        return self._pedir("GET", f"/pacientes/{paciente_token}/historico")  # type: ignore[no-any-return]

    # ------------------------------------------------------------- fase 1: fila
    def iniciar_triagem(self, ficha: dict[str, Any]) -> dict[str, Any]:
        return self._pedir("POST", "/triagens", json=ficha)  # type: ignore[no-any-return]

    def decidir_fila(self, triagem_id: str, decisao: dict[str, Any]) -> dict[str, Any]:
        return self._pedir("POST", f"/triagens/{triagem_id}/fila", json=decisao)  # type: ignore[no-any-return]

    def fila(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/fila")  # type: ignore[no-any-return]

    # -------------------------------------------------- fase 2: prescrição e reserva
    def analisar_prescricao(
        self, atendimento_id: int, paciente_token: str, medicamento: str
    ) -> dict[str, Any]:
        return self._pedir(  # type: ignore[no-any-return]
            "POST",
            f"/atendimentos/{atendimento_id}/prescricao/analise",
            json={"paciente_token": paciente_token, "medicamento": medicamento},
        )

    def registrar_prescricao(self, atendimento_id: int, dados: dict[str, Any]) -> dict[str, Any]:
        return self._pedir("POST", f"/atendimentos/{atendimento_id}/prescricao", json=dados)  # type: ignore[no-any-return]

    def prescricoes_sem_reserva(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/prescricoes/sem-reserva")  # type: ignore[no-any-return]

    def analisar_reserva(self, prescricao_id: int) -> dict[str, Any]:
        return self._pedir("GET", f"/prescricoes/{prescricao_id}/analise")  # type: ignore[no-any-return]

    def aprovar_reserva(self, prescricao_id: int, dados: dict[str, Any]) -> dict[str, Any]:
        return self._pedir("POST", f"/prescricoes/{prescricao_id}/reserva", json=dados)  # type: ignore[no-any-return]

    # ------------------------------------------------ fase 3: administração e estoque
    def reservas(self, status: str = "reservada") -> list[dict[str, Any]]:
        return self._pedir("GET", "/reservas", params={"status": status})  # type: ignore[no-any-return]

    def confirmar_administracao(
        self, reserva_id: int, enfermeiro: str, *, tomou: bool
    ) -> dict[str, Any]:
        return self._pedir(  # type: ignore[no-any-return]
            "POST",
            f"/reservas/{reserva_id}/administracao",
            json={"enfermeiro": enfermeiro, "tomou": tomou},
        )

    def estoque(self, principio_ativo: str | None = None) -> list[dict[str, Any]]:
        params = {"principio_ativo": principio_ativo} if principio_ativo else None
        return self._pedir("GET", "/estoque", params=params)  # type: ignore[no-any-return]

    def previsao_estoque(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/estoque/previsao")  # type: ignore[no-any-return]
