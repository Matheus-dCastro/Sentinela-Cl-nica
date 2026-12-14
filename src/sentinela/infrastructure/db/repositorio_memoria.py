"""Repositório em memória com a mesma interface de `RepositorioClinico`.

Serve para demonstrar a API e rodar testes sem Postgres. As regras copiam as do banco
(`schema.sql`) e do repositório real: reserva não baixa estoque, só a administração baixa,
médico que registra tira o paciente da fila, a cor não muda depois da entrada na fila.

Os dados iniciais espelham o `seed.sql`. O consumo por faixa etária é inventado só para a
demonstração. Nada aqui substitui o banco: os dados somem quando o processo termina.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sentinela.domain.entities import HistoricoPaciente
from sentinela.domain.exceptions import (
    FerramentaMcpError,
    ValidacaoClinicaError,
    ViolacaoHitlError,
)

_FAIXAS = ("crianca", "adulto", "idoso", "nao_informada")

# (token, nome, cpf, nascimento, sexo, alergias_status)
_PACIENTES: tuple[tuple[str, str, str, date, str, str], ...] = (
    ("PAC-0001", "Ana Exemplo", "10000791989", date(1995, 4, 12), "F", "nega"),
    ("PAC-0002", "Bruno Teste", "10001583816", date(1988, 8, 25), "M", "nega"),
    ("PAC-0003", "Carla Modelo", "10002375753", date(2001, 1, 7), "F", "nega"),
    ("PAC-0004", "Diego Amostra", "10003167690", date(1979, 10, 30), "M", "nega"),
    ("PAC-0005", "Elisa Simulada", "10003959520", date(1969, 6, 15), "F", "nega"),
    ("PAC-0006", "Fábio Demo", "10004751400", date(2014, 3, 2), "M", "nega"),
    ("PAC-0007", "Gabriela Fictícia", "10005543339", date(1992, 3, 14), "F", "possui"),
    ("PAC-0008", "Heitor Ensaio", "10006335276", date(1951, 7, 2), "M", "nega"),
    ("PAC-0009", "Iara Protótipo", "10007127103", date(1998, 11, 23), "F", "nega"),
    ("PAC-0010", "João Cenário", "10007919042", date(2020, 5, 9), "M", "possui"),
    ("PAC-0011", "Kátia Genérica", "10008710961", date(1980, 1, 30), "F", "nao_informado"),
    ("PAC-0012", "Lucas Simulado", "10009502807", date(1967, 9, 18), "M", "possui"),
    ("PAC-0013", "Marina Exemplo", "10010294619", date(1996, 2, 20), "F", "possui"),
)
_ALERGIAS = (
    ("PAC-0007", "penicilina: urticária e falta de ar"),
    ("PAC-0010", "dipirona: manchas na pele"),
    ("PAC-0012", "anti-inflamatórios não esteroidais: broncoespasmo"),
    ("PAC-0013", "penicilina: urticária"),
)
_COMORBIDADES = (
    ("PAC-0005", "hipotireoidismo"),
    ("PAC-0008", "hipertensão arterial"),
    ("PAC-0008", "diabetes tipo 2"),
    ("PAC-0008", "insuficiência renal crônica"),
    ("PAC-0012", "asma"),
    ("PAC-0013", "trombose venosa profunda"),
)
_MEDICACOES = (
    ("PAC-0005", "levotiroxina 50 mcg 1x/dia"),
    ("PAC-0008", "losartana 50 mg 12/12h"),
    ("PAC-0008", "metformina 850 mg 12/12h"),
    ("PAC-0008", "varfarina 5 mg 1x/dia"),
    ("PAC-0012", "salbutamol quando necessário"),
    ("PAC-0013", "heparina 5.000 UI 12/12h"),
)
# (token, queixa, gestante, cor, indicações, data)
_ATENDIMENTOS_PREVIOS = (
    ("PAC-0001", "resfriado", False, "AZUL", "repouso e hidratação", date(2026, 6, 2)),
    ("PAC-0002", "entorse de tornozelo", False, "VERDE", "gelo e imobilização", date(2026, 7, 19)),
    (
        "PAC-0003",
        "dor de cabeça",
        False,
        "VERDE",
        "analgésico e retorno se piorar",
        date(2026, 9, 8),
    ),
    ("PAC-0004", "corte pequeno na mão", False, "VERDE", "limpeza e curativo", date(2026, 10, 1)),
    ("PAC-0008", "pico hipertensivo", False, "AMARELO", "ajuste de medicação", date(2026, 8, 10)),
    (
        "PAC-0009",
        "náusea e tontura",
        True,
        "VERDE",
        "hidratação; seguir pré-natal",
        date(2026, 11, 20),
    ),
    (
        "PAC-0012",
        "crise de asma",
        False,
        "LARANJA",
        "broncodilatador e observação",
        date(2025, 5, 4),
    ),
    ("PAC-0013", "consulta de pré-natal", True, "VERDE", "seguir pré-natal", date(2026, 12, 1)),
)
# (principio_ativo, apresentacao, estoque, minimo, consumo em 30 dias: criança, adulto, idoso)
_MEDICAMENTOS: tuple[tuple[str, str, int, int, int, int, int], ...] = (
    ("dipirona", "ampola 500 mg/mL", 120, 40, 20, 80, 30),
    ("paracetamol", "comprimido 500 mg", 300, 100, 40, 150, 60),
    ("ibuprofeno", "comprimido 600 mg", 150, 50, 0, 90, 30),
    ("azitromicina", "comprimido 500 mg", 80, 30, 6, 40, 14),
    ("cefalexina", "cápsula 500 mg", 140, 60, 10, 60, 20),
    ("salbutamol", "spray 100 mcg/dose", 25, 10, 15, 12, 8),
    ("ondansetrona", "ampola 2 mg/mL", 60, 20, 8, 30, 10),
    ("omeprazol", "cápsula 20 mg", 200, 50, 0, 70, 50),
    ("loratadina", "comprimido 10 mg", 90, 30, 12, 40, 8),
    ("cloreto de sódio", "bolsa 0,9% 500 mL", 180, 60, 10, 90, 40),
    ("amoxicilina", "cápsula 500 mg", 0, 60, 30, 100, 20),
    ("ceftriaxona", "frasco-ampola 1 g", 12, 30, 5, 30, 12),
    ("ácido acetilsalicílico", "comprimido 100 mg", 100, 40, 0, 40, 40),
)
# (token, cor, minutos de espera) da fila de demonstração
_FILA_DEMO = (
    ("PAC-0004", "VERMELHO", 0),
    ("PAC-0002", "AMARELO", 25),
    ("PAC-0003", "VERDE", 40),
    ("PAC-0001", "AZUL", 70),
)


def cpf_valido(cpf: str) -> bool:
    """Mesma regra da função `cpf_valido` do schema.sql."""
    if not re.fullmatch(r"[0-9]{11}", cpf) or cpf == cpf[0] * 11:
        return False
    for n in (9, 10):
        soma = sum(int(cpf[i]) * (n + 1 - i) for i in range(n))
        if (soma * 10) % 11 % 10 != int(cpf[n]):
            return False
    return True


def _distribuir(total: int, dias: int = 30) -> dict[date, int]:
    """Espalha o consumo inventado pelos dias anteriores, para haver um histórico diário."""
    por_dia, resto = divmod(total, dias)
    return {
        date.today() - timedelta(days=d): por_dia + (1 if d <= resto else 0)
        for d in range(1, dias + 1)
    }


def _limpos(itens: Sequence[str]) -> list[str]:
    return [i.strip() for i in itens if i and i.strip()]


def _exigir_aprovador(nome: str | None) -> None:
    if not nome or not nome.strip():
        raise ViolacaoHitlError("Gravação recusada: falta o nome do profissional que aprovou.")


class RepositorioEmMemoria:
    """Implementa os mesmos métodos que `RepositorioClinico` usa fora do banco."""

    def __init__(self, *, com_fila_demo: bool = False) -> None:
        self._lock = threading.RLock()
        agora = datetime.now(UTC)
        self._pacientes: dict[str, dict[str, Any]] = {
            token: {
                "nome": nome,
                "cpf": cpf,
                "data_nascimento": nasc,
                "sexo": sexo,
                "alergias_status": status,
                "alergias": [a for t, a in _ALERGIAS if t == token],
                "comorbidades": [c for t, c in _COMORBIDADES if t == token],
                "medicacoes": [m for t, m in _MEDICACOES if t == token],
            }
            for token, nome, cpf, nasc, sexo, status in _PACIENTES
        }
        self._atendimentos: dict[int, dict[str, Any]] = {}
        self._fila: list[dict[str, Any]] = []
        self._prescricoes: dict[int, dict[str, Any]] = {}
        self._reservas: dict[int, dict[str, Any]] = {}
        self._medicamentos: dict[int, dict[str, Any]] = {
            i: {
                "medicamento_id": i,
                "principio_ativo": principio,
                "apresentacao": apresentacao,
                "quantidade_estoque": estoque,
                "estoque_minimo": minimo,
                "consumo": {"crianca": crianca, "adulto": adulto, "idoso": idoso},
                "consumo_diario": _distribuir(crianca + adulto + idoso),
            }
            for i, (principio, apresentacao, estoque, minimo, crianca, adulto, idoso) in enumerate(
                _MEDICAMENTOS, start=1
            )
        }
        for token, queixa, gestante, cor, indicacoes, data in _ATENDIMENTOS_PREVIOS:
            self._novo_atendimento(token, queixa, gestante, cor, indicacoes, data)
        if com_fila_demo:
            for token, cor, espera in _FILA_DEMO:
                atendimento_id = self._novo_atendimento(
                    token, "atendimento de demonstração", False, cor, "", agora.date()
                )
                self._fila.append(
                    {
                        "atendimento_id": atendimento_id,
                        "vulnerabilidade": "",
                        "entrada_em": agora - timedelta(minutes=espera),
                        "status": "aguardando",
                    }
                )

    # ------------------------------------------------------------------ pacientes
    def cadastrar_paciente(
        self,
        nome: str,
        cpf: str | None = None,
        data_nascimento: date | None = None,
        sexo: str | None = None,
    ) -> str:
        if not nome.strip():
            raise ValidacaoClinicaError("Informe o nome do paciente.")
        cpf = re.sub(r"[.\-\s]", "", cpf or "") or None
        if cpf and not cpf_valido(cpf):
            raise ValidacaoClinicaError("CPF inválido: confira os 11 números digitados.")
        if sexo not in (None, "F", "M"):
            raise ValidacaoClinicaError("Cadastro recusado: o sexo deve ser F ou M.")
        with self._lock:
            if cpf:
                for token, p in self._pacientes.items():
                    if p["cpf"] == cpf:
                        return token
            token = f"PAC-{len(self._pacientes) + 1:04d}"
            self._pacientes[token] = {
                "nome": nome.strip(),
                "cpf": cpf,
                "data_nascimento": data_nascimento,
                "sexo": sexo,
                "alergias_status": "nao_informado",
                "alergias": [],
                "comorbidades": [],
                "medicacoes": [],
            }
            return token

    def buscar_paciente(self, termo: str) -> list[dict[str, Any]]:
        termo = termo.strip()
        if not termo:
            return []
        with self._lock:
            if re.fullmatch(r"[0-9.\-]+", termo):
                alvo = re.sub(r"[^0-9]", "", termo)
                achados = [(t, p) for t, p in self._pacientes.items() if p["cpf"] == alvo]
            else:
                achados = [
                    (t, p)
                    for t, p in self._pacientes.items()
                    if termo.casefold() in p["nome"].casefold()
                ]
            achados.sort(key=lambda par: par[1]["nome"])
            return [
                {
                    "paciente_token": t,
                    "nome": p["nome"],
                    "data_nascimento": p["data_nascimento"],
                }
                for t, p in achados
            ]

    def obter_paciente(self, paciente_token: str) -> dict[str, Any]:
        with self._lock:
            p = self._obter_paciente(paciente_token)
            return {
                "paciente_token": paciente_token,
                "nome": p["nome"],
                "data_nascimento": p["data_nascimento"],
            }

    def consultar_historico(self, paciente_token: str) -> tuple[HistoricoPaciente, str]:
        with self._lock:
            p = self._obter_paciente(paciente_token)
            previos = sorted(
                (a for a in self._atendimentos.values() if a["paciente_token"] == paciente_token),
                key=lambda a: (a["data"], a["id"]),
                reverse=True,
            )[:10]
            nasc = p["data_nascimento"]
            idade = (date.today() - nasc).days // 365 if nasc else None
            historico = HistoricoPaciente(
                paciente_token=paciente_token,
                alergias=tuple(p["alergias"]),
                comorbidades=tuple(p["comorbidades"]),
                medicacoes_em_uso=tuple(p["medicacoes"]),
                atendimentos_previos=tuple(_resumir(a) for a in previos),
                gestante=bool(previos and previos[0]["gestante"]),
                idoso_ou_vulneravel=idade is not None and idade >= 60,
            )
            return historico, p["alergias_status"]

    # ---------------------------------------------------------- registro e fila
    def registrar_no_historico(
        self,
        paciente_token: str,
        registrado_por: str,
        profissional: str,
        *,
        alergias: Sequence[str] = (),
        nega_alergias: bool = False,
        comorbidades: Sequence[str] = (),
        medicacoes_em_uso: Sequence[str] = (),
        queixa_principal: str | None = None,
        sinais_vitais: dict[str, float] | None = None,
        gestante: bool = False,
        observacoes: str = "",
        cor: str | None = None,
        atendimento_id: int | None = None,
        indicacoes_medicas: str = "",
        prescricoes: Sequence[dict[str, str]] = (),
    ) -> dict[str, Any]:
        _exigir_aprovador(profissional)
        queixa = (queixa_principal or "").strip()
        indicacoes = indicacoes_medicas.strip()
        if registrado_por == "enfermeiro" and (indicacoes or prescricoes):
            raise FerramentaMcpError("Indicações e prescrições são registradas pelo médico.")
        if registrado_por == "medico" and (queixa or cor):
            raise FerramentaMcpError("A triagem é registrada pelo enfermeiro.")
        if registrado_por == "medico" and not (
            indicacoes
            or prescricoes
            or nega_alergias
            or _limpos(alergias)
            or _limpos(comorbidades)
            or _limpos(medicacoes_em_uso)
        ):
            raise FerramentaMcpError("Não há nada para registrar.")
        if atendimento_id is None:
            if indicacoes or prescricoes:
                raise FerramentaMcpError("Informe o atendimento das indicações ou prescrições.")
            if not queixa and (cor or sinais_vitais or gestante or observacoes.strip()):
                raise FerramentaMcpError("Informe a queixa principal para abrir o atendimento.")

        with self._lock:
            p = self._obter_paciente(paciente_token)
            novas_alergias = [a for a in _limpos(alergias) if a not in p["alergias"]]
            if nega_alergias and (p["alergias"] or novas_alergias):
                raise FerramentaMcpError(
                    "Paciente tem alergia registrada: confira antes de marcar que nega."
                )
            p["alergias"].extend(novas_alergias)
            if p["alergias"]:
                p["alergias_status"] = "possui"
            elif nega_alergias:
                p["alergias_status"] = "nega"
            for chave, itens in (("comorbidades", comorbidades), ("medicacoes", medicacoes_em_uso)):
                p[chave].extend(i for i in _limpos(itens) if i not in p[chave])

            if atendimento_id is not None:
                atendimento = self._atendimentos.get(atendimento_id)
                if atendimento is None or atendimento["paciente_token"] != paciente_token:
                    raise FerramentaMcpError("Este atendimento não é deste paciente.")
                if cor and any(f["atendimento_id"] == atendimento_id for f in self._fila):
                    raise FerramentaMcpError("A classificação não muda depois da entrada na fila.")
                atendimento["cor"] = cor or atendimento["cor"]
                if indicacoes:
                    atendimento["indicacoes"] = "; ".join(
                        filter(None, [atendimento["indicacoes"], indicacoes])
                    )
            elif queixa:
                atendimento_id = self._novo_atendimento(
                    paciente_token, queixa, gestante, cor, "", date.today()
                )

            ids = []
            for prescricao in prescricoes:
                nome = prescricao["medicamento"]
                medicamento_id = next(
                    (
                        m["medicamento_id"]
                        for m in self._medicamentos.values()
                        if m["principio_ativo"].casefold() == nome.casefold()
                    ),
                    None,
                )
                prescricao_id = len(self._prescricoes) + 1
                self._prescricoes[prescricao_id] = {
                    "atendimento_id": atendimento_id,
                    "medicamento_id": medicamento_id,
                    "descricao": nome,
                    "posologia": prescricao.get("posologia", ""),
                    "prescrito_por": profissional,
                    "criado_em": datetime.now(UTC),
                }
                ids.append(prescricao_id)

            if registrado_por == "medico":
                self._retirar_da_fila(paciente_token)
            return {"atendimento_id": atendimento_id, "prescricao_ids": ids}

    def listar_fila(self) -> list[dict[str, Any]]:
        with self._lock:
            agora = datetime.now(UTC)
            return [
                {
                    "atendimento_id": f["atendimento_id"],
                    "paciente_token": self._atendimentos[f["atendimento_id"]]["paciente_token"],
                    "cor": self._atendimentos[f["atendimento_id"]]["cor"],
                    "posicao": posicao,
                    "tempo_espera_minutos": int((agora - f["entrada_em"]).total_seconds() / 60),
                    "vulnerabilidade": f["vulnerabilidade"],
                }
                for posicao, f in enumerate(self._aguardando(), start=1)
            ]

    def inserir_na_fila(
        self, atendimento_id: int, posicao: int, aprovado_por: str, vulnerabilidade: str = ""
    ) -> None:
        _exigir_aprovador(aprovado_por)
        with self._lock:
            atendimento = self._atendimentos.get(atendimento_id)
            if atendimento is None or atendimento["cor"] is None:
                raise FerramentaMcpError("Atendimento inexistente ou sem classificação de risco.")
            if any(f["atendimento_id"] == atendimento_id for f in self._fila):
                raise FerramentaMcpError("Este atendimento já está na fila.")
            novo = {
                "atendimento_id": atendimento_id,
                "vulnerabilidade": vulnerabilidade,
                "entrada_em": datetime.now(UTC),
                "status": "aguardando",
            }
            ordem = self._aguardando()
            ordem.insert(max(0, posicao - 1), novo)
            self._fila = [f for f in self._fila if f["status"] != "aguardando"] + ordem

    # ---------------------------------------------------------------- farmácia
    def reservar_medicamento(
        self, prescricao_id: int, medicamento_id: int, quantidade: int, aprovado_por: str
    ) -> int:
        _exigir_aprovador(aprovado_por)
        with self._lock:
            medicamento = self._medicamentos.get(medicamento_id)
            if medicamento is None:
                raise FerramentaMcpError(f"Medicamento {medicamento_id} não existe")
            if prescricao_id not in self._prescricoes:
                raise FerramentaMcpError(f"Prescrição {prescricao_id} não existe")
            disponivel = self._disponivel(medicamento)
            if quantidade > disponivel:
                raise FerramentaMcpError(
                    f"Estoque insuficiente: disponível {disponivel}, pedido {quantidade}"
                )
            reserva_id = len(self._reservas) + 1
            self._reservas[reserva_id] = {
                "prescricao_id": prescricao_id,
                "medicamento_id": medicamento_id,
                "quantidade": quantidade,
                "status": "reservada",
                "aprovado_por": aprovado_por,
                "criado_em": datetime.now(UTC),
            }
            return reserva_id

    def confirmar_administracao(self, reserva_id: int, enfermeiro: str, tomou: bool) -> str:
        _exigir_aprovador(enfermeiro)
        with self._lock:
            reserva = self._reservas.get(reserva_id)
            if reserva is None:
                raise FerramentaMcpError(f"Reserva {reserva_id} não existe")
            if reserva["status"] != "reservada":
                raise FerramentaMcpError(f"Reserva {reserva_id} já foi encerrada")
            if not tomou:
                reserva["status"] = "cancelada"
                return "cancelada"
            medicamento = self._medicamentos[reserva["medicamento_id"]]
            medicamento["quantidade_estoque"] -= reserva["quantidade"]
            prescricao = self._prescricoes[reserva["prescricao_id"]]
            token = self._atendimentos[prescricao["atendimento_id"]]["paciente_token"]
            faixa = self._faixa(token)
            hoje = date.today()
            diario = medicamento["consumo_diario"]
            diario[hoje] = diario.get(hoje, 0) + reserva["quantidade"]
            if faixa in medicamento["consumo"]:
                medicamento["consumo"][faixa] += reserva["quantidade"]
            reserva["status"] = "administrada"
            return "administrada"

    def listar_prescricoes_sem_reserva(self) -> list[dict[str, Any]]:
        with self._lock:
            tratadas = {r["prescricao_id"] for r in self._reservas.values()}
            return [
                {
                    "prescricao_id": prescricao_id,
                    "atendimento_id": pr["atendimento_id"],
                    "paciente_token": self._atendimentos[pr["atendimento_id"]]["paciente_token"],
                    "medicamento": pr["descricao"],
                    "posologia": pr["posologia"],
                    "prescrito_por": pr["prescrito_por"],
                    "medicamento_id": pr["medicamento_id"],
                    "criado_em": pr["criado_em"],
                }
                for prescricao_id, pr in sorted(self._prescricoes.items())
                if prescricao_id not in tratadas
            ]

    def listar_reservas(self, status: str = "reservada") -> list[dict[str, Any]]:
        if status not in ("reservada", "administrada", "cancelada"):
            raise FerramentaMcpError(f"Status de reserva inválido: {status}")
        with self._lock:
            linhas = []
            for reserva_id, r in sorted(self._reservas.items()):
                if r["status"] != status:
                    continue
                pr = self._prescricoes[r["prescricao_id"]]
                med = self._medicamentos[r["medicamento_id"]]
                token = self._atendimentos[pr["atendimento_id"]]["paciente_token"]
                linhas.append(
                    {
                        "reserva_id": reserva_id,
                        "prescricao_id": r["prescricao_id"],
                        "paciente_token": token,
                        "medicamento_id": r["medicamento_id"],
                        "medicamento": med["principio_ativo"],
                        "apresentacao": med["apresentacao"],
                        "quantidade": r["quantidade"],
                        "status": r["status"],
                        "aprovado_por": r["aprovado_por"],
                        "medicamento_prescrito": pr["descricao"],
                        "posologia": pr["posologia"],
                        "criado_em": r["criado_em"],
                    }
                )
            return linhas

    def consultar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[dict[str, Any]]:
        filtro = (principio_ativo or "").strip().casefold() or None
        with self._lock:
            itens = []
            for m in sorted(self._medicamentos.values(), key=lambda m: m["principio_ativo"]):
                if filtro and m["principio_ativo"].casefold() != filtro:
                    continue
                disponivel = self._disponivel(m)
                consumo = {f: m["consumo"].get(f, 0) for f in _FAIXAS}
                itens.append(
                    {
                        "medicamento_id": m["medicamento_id"],
                        "principio_ativo": m["principio_ativo"],
                        "apresentacao": m["apresentacao"],
                        "quantidade_estoque": m["quantidade_estoque"],
                        "disponivel": disponivel,
                        "estoque_minimo": m["estoque_minimo"],
                        "abaixo_do_minimo": disponivel < m["estoque_minimo"],
                        "consumo_por_faixa": consumo,
                    }
                )
            if filtro and not itens:
                raise FerramentaMcpError(f"Medicamento não cadastrado na farmácia: {filtro}")
            return itens

    def consultar_consumo_diario(self, dias: int = 30) -> dict[int, dict[date, int]]:
        inicio = date.today() - timedelta(days=dias)
        with self._lock:
            return {
                m["medicamento_id"]: {
                    d: q for d, q in m["consumo_diario"].items() if d > inicio and q
                }
                for m in self._medicamentos.values()
            }

    # --------------------------------------------------------------- auxiliares
    def _obter_paciente(self, token: str) -> dict[str, Any]:
        paciente = self._pacientes.get(token)
        if paciente is None:
            raise FerramentaMcpError(f"Paciente não encontrado: {token}")
        return paciente

    def _novo_atendimento(
        self, token: str, queixa: str, gestante: bool, cor: str | None, indicacoes: str, data: date
    ) -> int:
        atendimento_id = len(self._atendimentos) + 1
        self._atendimentos[atendimento_id] = {
            "id": atendimento_id,
            "paciente_token": token,
            "queixa": queixa,
            "gestante": gestante,
            "cor": cor,
            "indicacoes": indicacoes,
            "data": data,
        }
        return atendimento_id

    def _aguardando(self) -> list[dict[str, Any]]:
        return [f for f in self._fila if f["status"] == "aguardando"]

    def _retirar_da_fila(self, token: str) -> None:
        for f in self._fila:
            if (
                f["status"] == "aguardando"
                and self._atendimentos[f["atendimento_id"]]["paciente_token"] == token
            ):
                f["status"] = "finalizado"

    def _disponivel(self, medicamento: dict[str, Any]) -> int:
        reservado = sum(
            r["quantidade"]
            for r in self._reservas.values()
            if r["status"] == "reservada" and r["medicamento_id"] == medicamento["medicamento_id"]
        )
        return int(medicamento["quantidade_estoque"]) - reservado

    def _faixa(self, token: str) -> str:
        nasc = self._pacientes[token]["data_nascimento"]
        if nasc is None:
            return "nao_informada"
        idade = (date.today() - nasc).days // 365
        return "crianca" if idade < 14 else "idoso" if idade >= 60 else "adulto"


def _resumir(a: dict[str, Any]) -> str:
    texto = f"{a['data'].isoformat()}: {a['queixa']}"
    if a["cor"]:
        texto += f" ({a['cor']})"
    if a["indicacoes"]:
        texto += f"; indicações: {a['indicacoes']}"
    return texto
