"""Consultas e gravações no banco relacional."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from sentinela.domain.entities import HistoricoPaciente
from sentinela.domain.exceptions import (
    FerramentaMcpError,
    ValidacaoClinicaError,
    ViolacaoHitlError,
)

_FAIXAS = ("crianca", "adulto", "idoso", "nao_informada")


class RepositorioClinico:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @contextmanager
    def _leitura(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            conn.read_only = True
            yield conn

    def cadastrar_paciente(
        self,
        nome: str,
        cpf: str | None = None,
        data_nascimento: date | None = None,
        sexo: str | None = None,
    ) -> str:
        """Devolve o código do paciente, criando o cadastro se o CPF for novo.

        Para a tela do profissional. Não é ferramenta MCP: a IA não vê nome nem CPF.
        """
        if not nome.strip():
            raise ValidacaoClinicaError("Informe o nome do paciente.")
        # Tira só a pontuação; quem confere o CPF é o banco.
        cpf = re.sub(r"[.\-\s]", "", cpf or "") or None

        try:
            # O bloco é uma transação: ou grava tudo, ou nada.
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                # Impede que dois cadastros simultâneos recebam o mesmo código.
                conn.execute("LOCK TABLE pacientes IN SHARE ROW EXCLUSIVE MODE")
                if cpf:
                    existente = conn.execute(
                        "SELECT token FROM pacientes WHERE cpf = %s", (cpf,)
                    ).fetchone()
                    if existente:
                        return existente["token"]
                numero = conn.execute(
                    "SELECT COALESCE(MAX(substr(token, 5)::INTEGER), 0) + 1 AS n "
                    "FROM pacientes WHERE token ~ '^PAC-[0-9]+$'"
                ).fetchone()["n"]
                token = f"PAC-{numero:04d}"
                conn.execute(
                    "INSERT INTO pacientes (token, nome, cpf, data_nascimento, sexo) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (token, nome.strip(), cpf, data_nascimento, sexo),
                )
        except psycopg.errors.CheckViolation as erro:
            # `from None`: o erro original do banco mostra o CPF digitado.
            if erro.diag.constraint_name == "pacientes_cpf_check":
                mensagem = "CPF inválido: confira os 11 números digitados."
            else:
                mensagem = "Cadastro recusado: o sexo deve ser F ou M."
            raise ValidacaoClinicaError(mensagem) from None
        return token

    @contextmanager
    def _gravacao(self) -> Iterator[psycopg.Connection]:
        """Uma transação: ou grava tudo, ou nada. Erros saem sem os dados da linha."""
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                yield conn
        except psycopg.errors.RaiseException as erro:
            # Mensagens escritas por nós nas funções do schema.sql.
            raise FerramentaMcpError(erro.diag.message_primary) from None
        except psycopg.errors.IntegrityError:
            raise FerramentaMcpError(
                "Gravação recusada: confira os códigos e valores informados."
            ) from None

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
        """Enfermeiro registra a triagem; médico, as indicações e prescrições."""
        _exigir_aprovador(profissional)
        queixa = (queixa_principal or "").strip()
        indicacoes = indicacoes_medicas.strip()
        if registrado_por == "enfermeiro" and (indicacoes or prescricoes):
            raise FerramentaMcpError("Indicações e prescrições são registradas pelo médico.")
        if registrado_por == "medico" and (queixa or cor):
            raise FerramentaMcpError("A triagem é registrada pelo enfermeiro.")
        # Uma chamada vazia do médico não pode tirar o paciente da fila.
        if registrado_por == "medico" and not (
            indicacoes or prescricoes or nega_alergias
            or _limpos(alergias) or _limpos(comorbidades) or _limpos(medicacoes_em_uso)
        ):
            raise FerramentaMcpError("Não há nada para registrar.")
        if atendimento_id is None:
            if indicacoes or prescricoes:
                raise FerramentaMcpError("Informe o atendimento das indicações ou prescrições.")
            if not queixa and (cor or sinais_vitais or gestante or observacoes.strip()):
                raise FerramentaMcpError("Informe a queixa principal para abrir o atendimento.")

        with self._gravacao() as conn:
            paciente = conn.execute(
                "SELECT id FROM pacientes WHERE token = %s FOR UPDATE", (paciente_token,)
            ).fetchone()
            if paciente is None:
                raise FerramentaMcpError(f"Paciente não encontrado: {paciente_token}")
            pid = paciente["id"]

            for item in _limpos(alergias):
                # Aceita "substância" ou "substância: reação".
                substancia, _, reacao = item.partition(":")
                conn.execute(
                    "INSERT INTO alergias (paciente_id, substancia, reacao, registrado_por) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (pid, substancia.strip(), reacao.strip(), registrado_por),
                )
            tem_alergia = conn.execute(
                "SELECT 1 FROM alergias WHERE paciente_id = %s LIMIT 1", (pid,)
            ).fetchone()
            if nega_alergias and tem_alergia:
                raise FerramentaMcpError(
                    "Paciente tem alergia registrada: confira antes de marcar que nega."
                )
            if tem_alergia or nega_alergias:
                conn.execute(
                    "UPDATE pacientes SET alergias_status = %s WHERE id = %s",
                    ("possui" if tem_alergia else "nega", pid),
                )
            for descricao in _limpos(comorbidades):
                conn.execute(
                    "INSERT INTO comorbidades (paciente_id, descricao, registrado_por) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (pid, descricao, registrado_por),
                )
            for nome in _limpos(medicacoes_em_uso):
                conn.execute(
                    "INSERT INTO medicacoes_em_uso (paciente_id, nome, registrado_por) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (pid, nome, registrado_por),
                )

            if atendimento_id is not None:
                # A cor define a fila, então não muda depois que o paciente entrou nela.
                if cor and conn.execute(
                    "SELECT 1 FROM fila_atendimento WHERE atendimento_id = %s",
                    (atendimento_id,),
                ).fetchone():
                    raise FerramentaMcpError("A classificação não muda depois da entrada na fila.")
                atualizado = conn.execute(
                    "UPDATE atendimentos SET cor = COALESCE(%s, cor), "
                    "indicacoes_medicas = concat_ws('; ', "
                    "NULLIF(indicacoes_medicas, ''), NULLIF(%s, '')) "
                    "WHERE id = %s AND paciente_id = %s RETURNING id",
                    (cor, indicacoes, atendimento_id, pid),
                ).fetchone()
                if atualizado is None:
                    raise FerramentaMcpError("Este atendimento não é deste paciente.")
            elif queixa:
                atendimento_id = conn.execute(
                    "INSERT INTO atendimentos (paciente_id, queixa_principal, "
                    "sinais_vitais, gestante, observacoes, cor) "
                    "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                    (pid, queixa, Jsonb(sinais_vitais or {}),
                     gestante, observacoes.strip(), cor),
                ).fetchone()["id"]

            # medicamento_id fica vazio se a farmácia não cadastra o que foi prescrito.
            ids_prescricoes = [
                conn.execute(
                    "INSERT INTO prescricoes (atendimento_id, medicamento_id, descricao, "
                    "posologia, prescrito_por) VALUES (%s, "
                    "(SELECT id FROM medicamentos WHERE lower(principio_ativo) = lower(%s) "
                    "ORDER BY id LIMIT 1), %s, %s, %s) RETURNING id",
                    (atendimento_id, p["medicamento"], p["medicamento"],
                     p.get("posologia", ""), profissional),
                ).fetchone()["id"]
                for p in prescricoes
            ]

            # Registro do médico significa que o paciente foi atendido: sai da fila.
            if registrado_por == "medico":
                _retirar_da_fila(conn, pid)
        return {"atendimento_id": atendimento_id, "prescricao_ids": ids_prescricoes}

    def listar_fila(self) -> list[dict[str, Any]]:
        with self._leitura() as conn:
            return conn.execute(
                "SELECT f.atendimento_id, p.token AS paciente_token, a.cor, f.posicao, "
                "(EXTRACT(EPOCH FROM NOW() - f.entrada_em) / 60)::INTEGER "
                "AS tempo_espera_minutos, f.vulnerabilidade "
                "FROM fila_atendimento f "
                "JOIN atendimentos a ON a.id = f.atendimento_id "
                "JOIN pacientes p ON p.id = a.paciente_id "
                "WHERE f.status = 'aguardando' ORDER BY f.posicao"
            ).fetchall()

    def inserir_na_fila(
        self, atendimento_id: int, posicao: int, aprovado_por: str, vulnerabilidade: str = ""
    ) -> None:
        _exigir_aprovador(aprovado_por)
        with self._gravacao() as conn:
            ordem = _ordem_travada(conn)
            atendimento = conn.execute(
                "SELECT a.cor, f.id AS na_fila FROM atendimentos a "
                "LEFT JOIN fila_atendimento f ON f.atendimento_id = a.id WHERE a.id = %s",
                (atendimento_id,),
            ).fetchone()
            if atendimento is None or atendimento["cor"] is None:
                raise FerramentaMcpError("Atendimento inexistente ou sem classificação de risco.")
            if atendimento["na_fila"]:
                raise FerramentaMcpError("Este atendimento já está na fila.")
            conn.execute(
                "INSERT INTO fila_atendimento "
                "(atendimento_id, posicao, vulnerabilidade, aprovado_por) "
                "VALUES (%s, %s, %s, %s)",
                (atendimento_id, len(ordem) + 1, vulnerabilidade, aprovado_por),
            )
            ordem.insert(posicao - 1, atendimento_id)
            _renumerar(conn, ordem)

    def reservar_medicamento(
        self, prescricao_id: int, medicamento_id: int, quantidade: int, aprovado_por: str
    ) -> int:
        _exigir_aprovador(aprovado_por)
        with self._gravacao() as conn:
            return conn.execute(
                "SELECT reservar_medicamento(%s, %s, %s, %s) AS id",
                (prescricao_id, medicamento_id, quantidade, aprovado_por),
            ).fetchone()["id"]

    def confirmar_administracao(self, reserva_id: int, enfermeiro: str, tomou: bool) -> str:
        """Tomou: baixa o estoque. Não tomou: cancela a reserva."""
        _exigir_aprovador(enfermeiro)
        with self._gravacao() as conn:
            if tomou:
                conn.execute("SELECT confirmar_administracao(%s, %s)", (reserva_id, enfermeiro))
                return "administrada"
            conn.execute("SELECT cancelar_reserva(%s)", (reserva_id,))
            return "cancelada"

    def listar_prescricoes_sem_reserva(self) -> list[dict[str, Any]]:
        """Prescrições que a farmácia ainda não tratou, da mais antiga à mais recente."""
        with self._leitura() as conn:
            return conn.execute(
                "SELECT pr.id AS prescricao_id, pr.atendimento_id, p.token AS paciente_token, "
                "pr.descricao AS medicamento, pr.posologia, pr.prescrito_por, "
                "pr.medicamento_id, pr.criado_em "
                "FROM prescricoes pr "
                "JOIN atendimentos a ON a.id = pr.atendimento_id "
                "JOIN pacientes p ON p.id = a.paciente_id "
                "WHERE NOT EXISTS ("
                "SELECT 1 FROM reservas_medicamentos r WHERE r.prescricao_id = pr.id) "
                "ORDER BY pr.criado_em, pr.id"
            ).fetchall()

    def listar_reservas(self, status: str = "reservada") -> list[dict[str, Any]]:
        """Reservas em um status (padrão: aguardando administração), da mais antiga à mais nova."""
        if status not in ("reservada", "administrada", "cancelada"):
            raise FerramentaMcpError(f"Status de reserva inválido: {status}")
        with self._leitura() as conn:
            return conn.execute(
                "SELECT r.id AS reserva_id, r.prescricao_id, p.token AS paciente_token, "
                "r.medicamento_id, m.principio_ativo AS medicamento, m.apresentacao, "
                "r.quantidade, r.status, r.aprovado_por, "
                "pr.descricao AS medicamento_prescrito, pr.posologia, r.criado_em "
                "FROM reservas_medicamentos r "
                "JOIN medicamentos m ON m.id = r.medicamento_id "
                "JOIN prescricoes pr ON pr.id = r.prescricao_id "
                "JOIN atendimentos a ON a.id = pr.atendimento_id "
                "JOIN pacientes p ON p.id = a.paciente_id "
                "WHERE r.status = %s ORDER BY r.criado_em, r.id",
                (status,),
            ).fetchall()

    def nome_do_paciente(self, paciente_token: str) -> str:
        """Usado só para mascarar o nome. Nunca é devolvido à IA."""
        with self._leitura() as conn:
            linha = conn.execute(
                "SELECT nome FROM pacientes WHERE token = %s", (paciente_token,)
            ).fetchone()
        return linha["nome"] if linha else ""

    def buscar_paciente(self, termo: str) -> list[dict[str, Any]]:
        """Procura por CPF ou parte do nome. Para a tela do profissional, nunca para a IA."""
        termo = termo.strip()
        if not termo:
            return []
        if re.fullmatch(r"[0-9.\-]+", termo):
            filtro, valor = "cpf = %s", re.sub(r"[^0-9]", "", termo)
        else:
            escapado = termo.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
            filtro, valor = "nome ILIKE %s", f"%{escapado}%"
        with self._leitura() as conn:
            return conn.execute(
                "SELECT token AS paciente_token, nome, data_nascimento "
                f"FROM pacientes WHERE {filtro} ORDER BY nome, data_nascimento",
                (valor,),
            ).fetchall()

    def obter_paciente(self, paciente_token: str) -> dict[str, Any]:
        """Código, nome e nascimento. Para a tela do profissional, nunca para a IA."""
        with self._leitura() as conn:
            paciente = conn.execute(
                "SELECT token AS paciente_token, nome, data_nascimento "
                "FROM pacientes WHERE token = %s",
                (paciente_token,),
            ).fetchone()
        if paciente is None:
            raise FerramentaMcpError(f"Paciente não encontrado: {paciente_token}")
        return paciente

    def consultar_historico(self, paciente_token: str) -> tuple[HistoricoPaciente, str]:
        """Devolve o histórico e o `alergias_status` do paciente."""
        with self._leitura() as conn:
            paciente = conn.execute(
                "SELECT id, alergias_status, "
                "date_part('year', age(data_nascimento)) AS idade "
                "FROM pacientes WHERE token = %s",
                (paciente_token,),
            ).fetchone()
            if paciente is None:
                # Erro, e não histórico vazio, para não parecer "sem alergias".
                raise FerramentaMcpError(f"Paciente não encontrado: {paciente_token}")
            chave = (paciente["id"],)

            alergias = conn.execute(
                "SELECT substancia, reacao FROM alergias "
                "WHERE paciente_id = %s ORDER BY id",
                chave,
            ).fetchall()
            comorbidades = conn.execute(
                "SELECT descricao FROM comorbidades WHERE paciente_id = %s ORDER BY id",
                chave,
            ).fetchall()
            medicacoes = conn.execute(
                "SELECT nome, posologia FROM medicacoes_em_uso "
                "WHERE paciente_id = %s ORDER BY id",
                chave,
            ).fetchall()
            atendimentos = conn.execute(
                "SELECT criado_em::date AS data, queixa_principal, cor, "
                "indicacoes_medicas, gestante FROM atendimentos "
                "WHERE paciente_id = %s ORDER BY criado_em DESC, id DESC LIMIT 10",
                chave,
            ).fetchall()

        idade = paciente["idade"]
        historico = HistoricoPaciente(
            paciente_token=paciente_token,
            alergias=tuple(
                f"{a['substancia']}: {a['reacao']}" if a["reacao"] else a["substancia"]
                for a in alergias
            ),
            comorbidades=tuple(c["descricao"] for c in comorbidades),
            medicacoes_em_uso=tuple(
                f"{m['nome']} {m['posologia']}".strip() for m in medicacoes
            ),
            atendimentos_previos=tuple(_resumir_atendimento(a) for a in atendimentos),
            # Vem do atendimento mais recente e pode estar desatualizado.
            gestante=bool(atendimentos and atendimentos[0]["gestante"]),
            idoso_ou_vulneravel=idade is not None and idade >= 60,
        )
        return historico, paciente["alergias_status"]

    def consultar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[dict[str, Any]]:
        """Estoque e consumo por faixa etária nos últimos `dias`."""
        filtro = (principio_ativo or "").strip() or None
        with self._leitura() as conn:
            linhas = conn.execute(
                """
                SELECT e.medicamento_id, e.principio_ativo, e.apresentacao,
                       e.quantidade_estoque, e.disponivel, e.estoque_minimo,
                       c.faixa_etaria, COALESCE(SUM(c.quantidade), 0)::INTEGER AS consumo
                FROM estoque_disponivel e
                LEFT JOIN consumo_medicamentos c
                       ON c.medicamento_id = e.medicamento_id
                      AND c.data > CURRENT_DATE - %(dias)s::INTEGER
                WHERE %(filtro)s::TEXT IS NULL
                   OR lower(e.principio_ativo) = lower(%(filtro)s::TEXT)
                GROUP BY e.medicamento_id, e.principio_ativo, e.apresentacao,
                         e.quantidade_estoque, e.disponivel, e.estoque_minimo, c.faixa_etaria
                ORDER BY e.principio_ativo, e.apresentacao
                """,
                {"dias": dias, "filtro": filtro},
            ).fetchall()

        if filtro and not linhas:
            raise FerramentaMcpError(f"Medicamento não cadastrado na farmácia: {filtro}")

        itens: dict[int, dict[str, Any]] = {}
        for linha in linhas:
            faixa, consumo = linha.pop("faixa_etaria"), linha.pop("consumo")
            item = itens.setdefault(
                linha["medicamento_id"],
                {**linha, "consumo_por_faixa": dict.fromkeys(_FAIXAS, 0)},
            )
            if faixa:
                item["consumo_por_faixa"][faixa] = consumo

        for item in itens.values():
            item["abaixo_do_minimo"] = item["disponivel"] < item["estoque_minimo"]
        return list(itens.values())

    def consultar_consumo_diario(self, dias: int = 30) -> dict[int, dict[date, int]]:
        """Consumo de cada medicamento por dia, somando as faixas etárias."""
        with self._leitura() as conn:
            linhas = conn.execute(
                "SELECT medicamento_id, data, SUM(quantidade)::INTEGER AS quantidade "
                "FROM consumo_medicamentos WHERE data > CURRENT_DATE - %(dias)s::INTEGER "
                "GROUP BY medicamento_id, data ORDER BY medicamento_id, data",
                {"dias": dias},
            ).fetchall()
        consumo: dict[int, dict[date, int]] = {}
        for linha in linhas:
            consumo.setdefault(linha["medicamento_id"], {})[linha["data"]] = linha["quantidade"]
        return consumo


def _exigir_aprovador(nome: str | None) -> None:
    if not nome or not nome.strip():
        raise ViolacaoHitlError("Gravação recusada: falta o nome do profissional que aprovou.")


def _limpos(itens: Sequence[str]) -> list[str]:
    return [item.strip() for item in itens if item and item.strip()]


def _ordem_travada(conn: psycopg.Connection) -> list[int]:
    """Trava a fila até o fim da transação e devolve a ordem de quem aguarda."""
    conn.execute("LOCK TABLE fila_atendimento IN EXCLUSIVE MODE")
    linhas = conn.execute(
        "SELECT atendimento_id FROM fila_atendimento "
        "WHERE status = 'aguardando' ORDER BY posicao, entrada_em"
    ).fetchall()
    return [linha["atendimento_id"] for linha in linhas]


def _renumerar(conn: psycopg.Connection, ordem: list[int]) -> None:
    for posicao, atendimento_id in enumerate(ordem, start=1):
        conn.execute(
            "UPDATE fila_atendimento SET posicao = %s WHERE atendimento_id = %s",
            (posicao, atendimento_id),
        )


def _retirar_da_fila(conn: psycopg.Connection, paciente_id: int) -> None:
    """Finaliza a espera do paciente e renumera quem continua aguardando."""
    _ordem_travada(conn)
    conn.execute(
        "UPDATE fila_atendimento SET status = 'finalizado' "
        "WHERE status = 'aguardando' AND atendimento_id IN "
        "(SELECT id FROM atendimentos WHERE paciente_id = %s)",
        (paciente_id,),
    )
    _renumerar(conn, _ordem_travada(conn))


def _resumir_atendimento(a: dict[str, Any]) -> str:
    texto = f"{a['data'].isoformat()}: {a['queixa_principal']}"
    if a["cor"]:
        texto += f" ({a['cor']})"
    if a["indicacoes_medicas"]:
        texto += f"; indicações: {a['indicacoes_medicas']}"
    return texto
