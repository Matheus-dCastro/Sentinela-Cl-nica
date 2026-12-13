"""Auxiliares dos testes de tela."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[3] / "src/sentinela/controllers/ui/app.py")


def botao(at: AppTest, rotulo: str):  # type: ignore[no-untyped-def]
    return next(b for b in at.button if b.label == rotulo)


def entrar_na_fila(api: TestClient, token: str = "PAC-0002", **ficha: object) -> dict:  # type: ignore[type-arg]
    """Triagem aprovada pela API, para as telas seguintes terem um paciente na fila."""
    corpo = {"paciente_token": token, "queixa_principal": "dor de garganta", "idade": 38, **ficha}
    triagem = api.post("/triagens", json=corpo).json()
    return api.post(  # type: ignore[no-any-return]
        f"/triagens/{triagem['triagem_id']}/fila",
        json={"acao": "APROVAR", "responsavel": "enf. Ana"},
    ).json()


def prescrever(api: TestClient, token: str, medicamento: str, medico: str = "dr. Bruno") -> dict:  # type: ignore[type-arg]
    """Paciente na fila e prescrição registrada pela API (fica aguardando a farmácia)."""
    triagem = entrar_na_fila(api, token)
    resposta = api.post(
        f"/atendimentos/{triagem['atendimento_id']}/prescricao",
        json={
            "paciente_token": token,
            "medicamento": medicamento,
            "posologia": "1 comprimido de 8/8h",
            "prescrito_por": medico,
        },
    )
    return resposta.json()  # type: ignore[no-any-return]
