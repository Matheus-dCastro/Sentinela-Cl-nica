"""Motor clínico de demonstração, com regras mínimas.

NÃO usa o grafo da P3, o RAG nem os protocolos. Serve para a interface e os testes
funcionarem enquanto o grafo não está pronto. Para trocar, crie outro objeto que siga
`MotorClinico` e passe-o ao `ServicoClinico`.
"""

from __future__ import annotations

from collections.abc import Sequence

from sentinela.controllers.http.schemas import (
    AlertaOut,
    AnalisePrescricaoOut,
    Cor,
    EstoqueItemOut,
    FichaIn,
    HistoricoOut,
    ItemFilaOut,
    PropostaFilaOut,
    ReservaPropostaOut,
)

_PRIORIDADE: dict[str, int] = {"VERMELHO": 1, "LARANJA": 2, "AMARELO": 3, "VERDE": 4, "AZUL": 5}
_TEMPO_ALVO: dict[str, int] = {
    "VERMELHO": 0,
    "LARANJA": 10,
    "AMARELO": 60,
    "VERDE": 120,
    "AZUL": 240,
}
_TEMPO_ALVO_OBSTETRICO: dict[str, int] = {"LARANJA": 15, "AMARELO": 30}

# Mapa fixo só para a demonstração; o parecer real vem do agente com RAG.
_SUBSTITUTOS: dict[str, tuple[str, ...]] = {
    "ibuprofeno": ("paracetamol", "dipirona"),
    "dipirona": ("paracetamol",),
    "paracetamol": ("dipirona",),
    "amoxicilina": ("azitromicina",),
    "cefalexina": ("azitromicina",),
}
# Classes que o paciente pode citar na alergia.
_CLASSES: dict[str, tuple[str, ...]] = {
    "anti-inflamatórios": ("ibuprofeno", "ácido acetilsalicílico", "diclofenaco"),
    "penicilina": ("amoxicilina", "ampicilina"),
}


def _normalizar(texto: str) -> str:
    return texto.strip().casefold()


class MotorSimulado:
    def classificar(
        self, ficha: FichaIn, historico: HistoricoOut, fila: Sequence[ItemFilaOut]
    ) -> PropostaFilaOut:
        cor, motivo, alertas = self._cor(ficha)
        gestante = ficha.gestante_ou_puerpera
        crianca = ficha.idade is not None and ficha.idade < 14
        idoso = (ficha.idade is not None and ficha.idade >= 60) or historico.idoso_ou_vulneravel
        vulneravel = gestante or crianca or idoso
        rotulo = "gestante" if gestante else "criança" if crianca else "idoso" if idoso else ""
        tempo = _TEMPO_ALVO[cor]
        if gestante:
            tempo = _TEMPO_ALVO_OBSTETRICO.get(cor, tempo)
        return PropostaFilaOut(
            paciente_token=ficha.paciente_token,
            cor=cor,
            tempo_alvo_minutos=tempo,
            posicao_sugerida=self._posicao(fila, cor, vulneravel),
            paciente_vulneravel=vulneravel,
            vulnerabilidade=rotulo,
            justificativa=(
                f"Classificação simulada ({motivo}). O grafo real (Manchester + RAG) "
                "vai substituir esta etapa."
            ),
            alertas=alertas,
        )

    def analisar_prescricao(
        self,
        atendimento_id: int,
        medicamento: str,
        historico: HistoricoOut,
        estoque: Sequence[EstoqueItemOut],
    ) -> AnalisePrescricaoOut:
        chave = _normalizar(medicamento)
        por_nome = {_normalizar(i.principio_ativo): i for i in estoque}
        item = por_nome.get(chave)
        alergico = self._alergico(historico, chave)

        alertas: list[AlertaOut] = []
        if alergico:
            alertas.append(
                AlertaOut(
                    tipo="ALERGIA",
                    gravidade="ALTA",
                    titulo=f"Alergia registrada relacionada a {medicamento}",
                    descricao="O histórico registra alergia a este medicamento ou à sua classe.",
                    medicamentos_envolvidos=[medicamento],
                    conduta_recomendada="Não dispensar; decidir alternativa com o médico.",
                )
            )

        disponivel = item.disponivel if item else 0
        substitutos: list[str] = []
        if item is None or disponivel <= 0 or alergico:
            substitutos = [
                s
                for s in _SUBSTITUTOS.get(chave, ())
                if s in por_nome and por_nome[s].disponivel > 0 and not self._alergico(historico, s)
            ]

        reserva: ReservaPropostaOut | None = None
        if item is not None and disponivel > 0 and not alergico:
            reserva = ReservaPropostaOut(
                medicamento_id=item.medicamento_id,
                medicamento=item.principio_ativo,
                quantidade=1,
                motivo="Medicamento prescrito disponível em estoque.",
            )
        elif substitutos:
            sub = por_nome[substitutos[0]]
            reserva = ReservaPropostaOut(
                medicamento_id=sub.medicamento_id,
                medicamento=sub.principio_ativo,
                quantidade=1,
                motivo="Substituto sugerido: o prescrito está indisponível ou contraindicado.",
            )
        return AnalisePrescricaoOut(
            atendimento_id=atendimento_id,
            medicamento_prescrito=medicamento,
            estoque_do_prescrito=item,
            alertas=alertas,
            substitutos_sugeridos=substitutos,
            reserva_proposta=reserva,
            parecer=(
                "Parecer simulado: alertas e estoque calculados por regras mínimas. "
                "O agente real cruza histórico, diretrizes e bulário."
            ),
        )

    # ---------------------------------------------------------------- auxiliares
    @staticmethod
    def _alergico(historico: HistoricoOut, medicamento: str) -> bool:
        for texto in historico.alergias:
            substancia = _normalizar(texto.partition(":")[0])
            if not substancia:
                continue
            if substancia in medicamento or medicamento in substancia:
                return True
            for classe, membros in _CLASSES.items():
                if classe in substancia and medicamento in membros:
                    return True
        return False

    @staticmethod
    def _posicao(fila: Sequence[ItemFilaOut], cor: Cor, vulneravel: bool) -> int:
        """Mesma regra da fila do código atual, reescrita aqui para não acoplar a simulação."""
        posicao = 1
        for item in fila:
            if _PRIORIDADE[item.cor] < _PRIORIDADE[cor]:
                posicao += 1
            elif item.cor == cor:
                item_vulneravel = bool(item.vulnerabilidade.strip())
                if item_vulneravel and not vulneravel:
                    posicao += 1
                elif item_vulneravel == vulneravel and item.tempo_espera_minutos > 0:
                    posicao += 1
        return posicao

    @staticmethod
    def _cor(ficha: FichaIn) -> tuple[Cor, str, list[AlertaOut]]:
        sv = ficha.sinais_vitais
        spo2 = sv.spo2_percent if sv else None
        pas = sv.pas_mmhg if sv else None
        eva = sv.eva_dor if sv else None
        if (spo2 is not None and spo2 < 85) or (pas is not None and 0 < pas <= 80):
            alerta = AlertaOut(
                tipo="SINAL_VITAL_CRITICO",
                gravidade="ALTA",
                titulo="Sinal vital crítico",
                descricao="Saturação abaixo de 85% ou pressão sistólica muito baixa.",
                conduta_recomendada="Atendimento imediato.",
            )
            return "VERMELHO", "sinal vital crítico", [alerta]
        if eva is not None and eva >= 7:
            return "LARANJA", "dor intensa", []
        if (eva is not None and eva >= 4) or (pas is not None and pas > 160):
            return "AMARELO", "dor moderada ou pressão elevada", []
        if eva == 0:
            return "AZUL", "sem dor", []
        return "VERDE", "dor leve ou sem critério de maior gravidade", []
