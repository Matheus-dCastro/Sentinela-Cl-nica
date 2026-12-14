"""Serviço que liga a API ao repositório (banco) e ao motor clínico.

Regras de ouro do projeto, que este serviço faz valer:
- a triagem só é gravada, e o paciente só entra na fila, depois da decisão humana;
- reservar não baixa o estoque, só a confirmação da administração baixa;
- o motor (IA) nunca recebe nome nem CPF;
- todo texto livre passa pelo guardrail quando entra no sistema, antes de chegar à IA
  ou ao histórico (que a IA lê depois).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from sentinela.controllers.http.schemas import (
    AdministracaoIn,
    AnalisePrescricaoIn,
    AnalisePrescricaoOut,
    AprovarReservaIn,
    DecisaoFilaIn,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    MotorOut,
    PacienteIn,
    PacienteOut,
    PacienteResumoOut,
    PrescricaoIn,
    PrescricaoOut,
    PrescricaoPendenteOut,
    PropostaFilaOut,
    ReservaDetalheOut,
    ReservaOut,
    StatusTriagem,
    TriagemOut,
    TrocaMotorIn,
)
from sentinela.controllers.http.servico import (
    EntradaInvalida,
    ErroDeNegocio,
    EstadoInvalido,
    NaoEncontrado,
)
from sentinela.domain.entities import HistoricoPaciente, ItemEstoqueMedicamento
from sentinela.domain.exceptions import (
    FerramentaMcpError,
    ValidacaoClinicaError,
    ViolacaoHitlError,
)
from sentinela.main.conversoes_motor import item_estoque_para_dominio
from sentinela.main.motor_clinico import MotorClinico
from sentinela.main.motor_mascarado import MotorMascarado
from sentinela.main.motor_selecionavel import MotorSelecionavel

_log = logging.getLogger(__name__)
# Depois de uma falha do modelo, espera antes de tentar de novo (a tela repete o pedido).
_ESPERA_APOS_FALHA_S = 60.0


class Repositorio(Protocol):
    """O que o serviço usa de `RepositorioClinico` (ou do repositório em memória)."""

    def cadastrar_paciente(
        self,
        nome: str,
        cpf: str | None = None,
        data_nascimento: date | None = None,
        sexo: str | None = None,
    ) -> str: ...

    def buscar_paciente(self, termo: str) -> list[dict[str, Any]]: ...

    def obter_paciente(self, paciente_token: str) -> dict[str, Any]: ...

    def consultar_historico(self, paciente_token: str) -> tuple[HistoricoPaciente, str]: ...

    def consultar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[dict[str, Any]]: ...

    def consultar_consumo_diario(self, dias: int = 30) -> dict[int, dict[date, int]]: ...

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
    ) -> dict[str, Any]: ...

    def listar_fila(self) -> list[dict[str, Any]]: ...

    def inserir_na_fila(
        self, atendimento_id: int, posicao: int, aprovado_por: str, vulnerabilidade: str = ""
    ) -> None: ...

    def reservar_medicamento(
        self, prescricao_id: int, medicamento_id: int, quantidade: int, aprovado_por: str
    ) -> int: ...

    def listar_prescricoes_sem_reserva(self) -> list[dict[str, Any]]: ...

    def listar_reservas(self, status: str = "reservada") -> list[dict[str, Any]]: ...

    def confirmar_administracao(self, reserva_id: int, enfermeiro: str, tomou: bool) -> str: ...


class VerificadorEntrada(Protocol):
    """Guardrail de entrada: lança `ValidacaoClinicaError` se um texto tentar comandar a IA.

    `nomes` são os do paciente, para o verificador mascará-los antes de usar um modelo.
    """

    def __call__(self, *textos: str | None, nomes: Sequence[str] = ()) -> None: ...


def _sem_verificacao(*textos: str | None, nomes: Sequence[str] = ()) -> None:
    """Para o modo simulado e os testes, que rodam sem chave de LLM."""


class PrevisorEstoque(Protocol):
    """Agente de medicamentos estimando em quantos dias cada estoque acaba."""

    def __call__(
        self,
        estoque: Sequence[ItemEstoqueMedicamento],
        consumo_diario: dict[int, dict[date, int]],
        hoje: date,
    ) -> dict[int, int]: ...


@dataclass
class _Triagem:
    ficha: FichaIn
    proposta: PropostaFilaOut
    status: StatusTriagem = "aguardando_aprovacao_fila"
    atendimento_id: int | None = None
    posicao_final: int | None = None


@contextmanager
def _traduzindo_erros() -> Iterator[None]:
    """Converte os erros do repositório nos erros que a API sabe responder."""
    try:
        yield
    except ErroDeNegocio:
        raise
    except (ValidacaoClinicaError, ViolacaoHitlError) as erro:
        raise EntradaInvalida(str(erro)) from None
    except FerramentaMcpError as erro:
        texto = str(erro).casefold()
        if "já " not in texto and any(
            t in texto for t in ("não encontrado", "inexistente", "não existe", "não cadastrado")
        ):
            raise NaoEncontrado(str(erro)) from None
        raise EstadoInvalido(str(erro)) from None


class ServicoClinico:
    """Implementa `ServicoAtendimento` sobre um repositório e um motor clínico."""

    def __init__(
        self,
        repositorio: Repositorio,
        motor: MotorClinico,
        verificador: VerificadorEntrada | None = None,
        previsor: PrevisorEstoque | None = None,
    ) -> None:
        self._repo = repositorio
        self._previsor = previsor
        # (dados usados, previsões, validade): só chama o modelo quando os dados mudam.
        self._previsao: tuple[object, dict[int, int], float] | None = None
        self._lock_previsao = threading.Lock()
        # Um motor avulso vira um seletor de uma opção só, para a API sempre saber qual roda.
        self._seletor = (
            motor
            if isinstance(motor, MotorSelecionavel)
            else MotorSelecionavel({"padrao": motor}, "padrao")
        )
        # Qualquer motor recebe os dados já sem nome e CPF.
        self._motor = MotorMascarado(self._seletor, self._nome_do_paciente)
        self._verificador = verificador or _sem_verificacao
        self._lock = threading.RLock()
        # A triagem aguardando decisão humana ainda não existe no banco; fica aqui.
        # Quando o grafo da P3 tiver checkpointer, este estado passa para lá.
        self._triagens: dict[str, _Triagem] = {}

    # ------------------------------------------------------------------ pacientes
    def cadastrar_paciente(self, paciente: PacienteIn) -> PacienteOut:
        with _traduzindo_erros():
            token = self._repo.cadastrar_paciente(
                paciente.nome, paciente.cpf, paciente.data_nascimento, paciente.sexo
            )
        return PacienteOut(paciente_token=token)

    def buscar_pacientes(self, termo: str) -> list[PacienteResumoOut]:
        with _traduzindo_erros():
            return [PacienteResumoOut(**linha) for linha in self._repo.buscar_paciente(termo)]

    def obter_paciente(self, paciente_token: str) -> PacienteResumoOut:
        with _traduzindo_erros():
            return PacienteResumoOut(**self._repo.obter_paciente(paciente_token))

    def historico_paciente(self, paciente_token: str) -> HistoricoOut:
        with _traduzindo_erros():
            historico, status = self._repo.consultar_historico(paciente_token)
        return HistoricoOut(
            paciente_token=historico.paciente_token,
            alergias_status=status,  # type: ignore[arg-type]
            alergias=list(historico.alergias),
            comorbidades=list(historico.comorbidades),
            medicacoes_em_uso=list(historico.medicacoes_em_uso),
            atendimentos_previos=list(historico.atendimentos_previos),
            gestante=historico.gestante,
            idoso_ou_vulneravel=historico.idoso_ou_vulneravel,
        )

    # ------------------------------------------------------------ fase 1: triagem
    def iniciar_triagem(self, ficha: FichaIn) -> TriagemOut:
        historico = self.historico_paciente(ficha.paciente_token)
        fila = self.listar_fila()
        if any(item.paciente_token == ficha.paciente_token for item in fila):
            raise EstadoInvalido("Este paciente já está na fila de atendimento.")
        self._verificar(
            ficha.paciente_token,
            ficha.queixa_principal,
            ficha.observacoes_enfermagem,
            *ficha.medicacoes_relatadas,
            *ficha.alergias_relatadas_triagem,
            *ficha.comorbidades_relatadas,
        )
        proposta = self._motor.classificar(ficha, historico, fila)
        with self._lock:
            triagem_id = f"TRI-{len(self._triagens) + 1:04d}"
            self._triagens[triagem_id] = _Triagem(ficha=ficha, proposta=proposta)
            return self._triagem_out(triagem_id)

    def decidir_fila(self, triagem_id: str, decisao: DecisaoFilaIn) -> TriagemOut:
        if decisao.acao != "REJEITAR" and decisao.observacao:
            # A observação vai para o histórico. Verificada fora do lock: chama um modelo.
            with self._lock:
                paciente_token = self._obter_triagem(triagem_id).ficha.paciente_token
            self._verificar(paciente_token, decisao.observacao)
        with self._lock:
            triagem = self._obter_triagem(triagem_id)
            if triagem.status != "aguardando_aprovacao_fila":
                raise EstadoInvalido("Esta triagem já teve a fila decidida.")
            if decisao.acao == "REJEITAR":
                triagem.status = "fila_rejeitada"
                return self._triagem_out(triagem_id)

            ficha, proposta = triagem.ficha, triagem.proposta
            tamanho_fila = len(self._repo.listar_fila())
            alvo = (
                proposta.posicao_sugerida if decisao.acao == "APROVAR" else decisao.posicao_manual
            )
            assert alvo is not None  # garantido pelo validador de DecisaoFilaIn
            posicao = max(1, min(alvo, tamanho_fila + 1))

            sinais = (
                ficha.sinais_vitais.model_dump(exclude_none=True) if ficha.sinais_vitais else None
            )
            observacoes = ficha.observacoes_enfermagem
            if decisao.observacao:
                observacoes = f"{observacoes}\nDecisão da fila: {decisao.observacao}".strip()
            with _traduzindo_erros():
                registro = self._repo.registrar_no_historico(
                    ficha.paciente_token,
                    "enfermeiro",
                    decisao.responsavel,
                    alergias=ficha.alergias_relatadas_triagem,
                    nega_alergias=ficha.nega_alergias,
                    comorbidades=ficha.comorbidades_relatadas,
                    medicacoes_em_uso=ficha.medicacoes_relatadas,
                    queixa_principal=ficha.queixa_principal,
                    sinais_vitais=sinais,
                    gestante=ficha.gestante_ou_puerpera,
                    observacoes=observacoes,
                    cor=proposta.cor,
                )
                atendimento_id = int(registro["atendimento_id"])
                triagem.atendimento_id = atendimento_id
                self._repo.inserir_na_fila(
                    atendimento_id, posicao, decisao.responsavel, proposta.vulnerabilidade
                )
            triagem.status = "fila_aprovada"
            triagem.posicao_final = posicao
            return self._triagem_out(triagem_id)

    def listar_fila(self) -> list[ItemFilaOut]:
        with _traduzindo_erros():
            return [ItemFilaOut(**linha) for linha in self._repo.listar_fila()]

    # ----------------------------------------------- fase 2: prescrição e reserva
    def analisar_prescricao(
        self, atendimento_id: int, dados: AnalisePrescricaoIn
    ) -> AnalisePrescricaoOut:
        self._exigir_na_fila(atendimento_id, dados.paciente_token)
        self._verificar(dados.paciente_token, dados.medicamento)
        historico = self.historico_paciente(dados.paciente_token)
        estoque = self.prever_estoque()
        analise = self._motor.analisar_prescricao(
            atendimento_id, dados.medicamento, historico, estoque
        )
        return analise

    def analisar_reserva(self, prescricao_id: int) -> AnalisePrescricaoOut:
        """Mesma análise do médico, para o farmacêutico: parte de uma prescrição já gravada."""
        prescricao = next(
            (p for p in self.prescricoes_sem_reserva() if p.prescricao_id == prescricao_id),
            None,
        )
        if prescricao is None:
            raise NaoEncontrado(f"Prescrição {prescricao_id} não está aguardando reserva.")
        return self._motor.analisar_prescricao(
            prescricao.atendimento_id,
            prescricao.medicamento,
            self.historico_paciente(prescricao.paciente_token),
            self.prever_estoque(),
        )

    def registrar_prescricao(self, atendimento_id: int, prescricao: PrescricaoIn) -> PrescricaoOut:
        self._exigir_na_fila(atendimento_id, prescricao.paciente_token)
        # Não passa pela IA agora, mas vai para o histórico, que a IA lê nos próximos
        # atendimentos: é o caminho da injeção indireta.
        self._verificar(
            prescricao.paciente_token,
            prescricao.medicamento,
            prescricao.posologia,
            prescricao.indicacoes_medicas,
        )
        with _traduzindo_erros():
            registro = self._repo.registrar_no_historico(
                prescricao.paciente_token,
                "medico",
                prescricao.prescrito_por,
                atendimento_id=atendimento_id,
                indicacoes_medicas=prescricao.indicacoes_medicas,
                prescricoes=[
                    {"medicamento": prescricao.medicamento, "posologia": prescricao.posologia}
                ],
            )
        nome = prescricao.medicamento.casefold()
        medicamento_id = next(
            (
                i.medicamento_id
                for i in self.listar_estoque()
                if i.principio_ativo.casefold() == nome
            ),
            None,
        )
        return PrescricaoOut(
            prescricao_id=int(registro["prescricao_ids"][0]),
            atendimento_id=atendimento_id,
            medicamento=prescricao.medicamento,
            medicamento_id=medicamento_id,
        )

    def aprovar_reserva(self, prescricao_id: int, dados: AprovarReservaIn) -> ReservaOut:
        with _traduzindo_erros():
            reserva_id = self._repo.reservar_medicamento(
                prescricao_id, dados.medicamento_id, dados.quantidade, dados.aprovado_por
            )
        return ReservaOut(reserva_id=reserva_id, status="reservada")

    def prescricoes_sem_reserva(self) -> list[PrescricaoPendenteOut]:
        with _traduzindo_erros():
            linhas = self._repo.listar_prescricoes_sem_reserva()
        return [PrescricaoPendenteOut(**linha) for linha in linhas]

    def listar_reservas(self, status: str = "reservada") -> list[ReservaDetalheOut]:
        with _traduzindo_erros():
            linhas = self._repo.listar_reservas(status)
        return [ReservaDetalheOut(**linha) for linha in linhas]

    # ----------------------------------------------- fase 3: administração e estoque
    def confirmar_administracao(self, reserva_id: int, dados: AdministracaoIn) -> ReservaOut:
        with _traduzindo_erros():
            status = self._repo.confirmar_administracao(reserva_id, dados.enfermeiro, dados.tomou)
        return ReservaOut(reserva_id=reserva_id, status=status)  # type: ignore[arg-type]

    def listar_estoque(
        self, principio_ativo: str | None = None, dias: int = 30
    ) -> list[EstoqueItemOut]:
        with _traduzindo_erros():
            linhas = self._repo.consultar_estoque(principio_ativo, dias)
        return [
            EstoqueItemOut(**linha, reservado=linha["quantidade_estoque"] - linha["disponivel"])
            for linha in linhas
        ]

    def prever_estoque(self) -> list[EstoqueItemOut]:
        """O estoque com a previsão de quantos dias cada medicamento ainda dura.

        Sem unidade disponível a previsão é sempre 0. Sem agente (sem chave) ou com o modelo
        fora do ar, os demais ficam sem previsão e o estoque continua sendo mostrado.
        """
        estoque = self.listar_estoque()
        previsoes = self._prever(estoque)
        return [
            item.model_copy(
                update={
                    "previsao_dias": 0
                    if item.disponivel <= 0
                    else previsoes.get(item.medicamento_id)
                }
            )
            for item in estoque
        ]

    def _prever(self, estoque: list[EstoqueItemOut]) -> dict[int, int]:
        if self._previsor is None:
            return {}
        with _traduzindo_erros():
            consumo = self._repo.consultar_consumo_diario()
        hoje = date.today()
        dados = (
            hoje,
            tuple((i.medicamento_id, i.disponivel, i.estoque_minimo) for i in estoque),
            tuple(sorted((m, tuple(sorted(d.items()))) for m, d in consumo.items())),
        )
        with self._lock_previsao:
            if self._previsao is not None:
                anteriores, previsoes, validade = self._previsao
                if anteriores == dados and time.monotonic() < validade:
                    return previsoes
            try:
                previsoes = self._previsor(
                    [item_estoque_para_dominio(i) for i in estoque], consumo, hoje
                )
                validade = float("inf")
            except Exception:
                _log.warning("Previsão de estoque indisponível.", exc_info=True)
                previsoes, validade = {}, time.monotonic() + _ESPERA_APOS_FALHA_S
            self._previsao = (dados, previsoes, validade)
            return previsoes

    # ------------------------------------------------------- arquitetura agêntica
    def motor_atual(self) -> MotorOut:
        return MotorOut(atual=self._seletor.atual, opcoes=self._seletor.opcoes)

    def trocar_motor(self, dados: TrocaMotorIn) -> MotorOut:
        try:
            self._seletor.selecionar(dados.motor)
        except KeyError:
            raise EntradaInvalida(
                f"Motor {dados.motor!r} indisponível. Opções: {', '.join(self._seletor.opcoes)}."
            ) from None
        return self.motor_atual()

    # ---------------------------------------------------------------- auxiliares
    def _nome_do_paciente(self, paciente_token: str) -> str:
        """Só para mascarar: o nome nunca segue para a IA."""
        with _traduzindo_erros():
            return str(self._repo.obter_paciente(paciente_token)["nome"])

    def _verificar(self, paciente_token: str, *textos: str | None) -> None:
        """Recusa (HTTP 422) o texto livre que tenta dar ordens ao sistema."""
        with _traduzindo_erros():
            self._verificador(*textos, nomes=[self._nome_do_paciente(paciente_token)])

    def _obter_triagem(self, triagem_id: str) -> _Triagem:
        triagem = self._triagens.get(triagem_id)
        if triagem is None:
            raise NaoEncontrado(f"Triagem {triagem_id} não encontrada.")
        return triagem

    def _triagem_out(self, triagem_id: str) -> TriagemOut:
        t = self._triagens[triagem_id]
        return TriagemOut(
            triagem_id=triagem_id,
            status=t.status,
            proposta=t.proposta,
            atendimento_id=t.atendimento_id,
            posicao_final=t.posicao_final,
        )

    def _exigir_na_fila(self, atendimento_id: int, paciente_token: str) -> None:
        """A prescrição parte de um atendimento que está na fila, do paciente informado."""
        for item in self.listar_fila():
            if item.atendimento_id == atendimento_id:
                if item.paciente_token != paciente_token:
                    raise EstadoInvalido("Este atendimento não é do paciente informado.")
                return
        raise NaoEncontrado(f"Atendimento {atendimento_id} não está na fila de atendimento.")
