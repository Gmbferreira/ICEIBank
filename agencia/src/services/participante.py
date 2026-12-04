import asyncio

import httpx

import src.config as config
from src.services.falhas import falhar
from src.services.saldo import saldo_disponivel

TIMEOUT_SEGUNDOS = 2.0
INTERVALO_RESOLUCAO_SEGUNDOS = 3.0


class Participante:
    """Papel de PARTICIPANTE no 2PC (Sprint 4, Parte B).

    Cada agencia envolvida numa transferencia - a do debito e a do credito -
    responde a "preparar" (fase 1, votacao) e "decidir" (fase 2, decisao).

    As participacoes ficam em estado.participacoes, gravadas em disco junto com
    as contas: um voto SIM e uma PROMESSA, e a promessa precisa sobreviver a uma
    queda. Estados: PREPARADO (votou SIM, aguardando a decisao), COMMITADO e
    ABORTADO.

    Concorrencia: preparar() e decidir() rodam nas threads da pool do FastAPI
    (rotas "def") e a resolucao de duvida no event loop. Tudo que le e altera
    contas/participacoes acontece dentro de `with estado.lock:`, e o salvar()
    tambem - assim duas transferencias simultaneas da mesma conta nunca reservam
    o mesmo dinheiro (secao 11 do roteiro: o erro mais provavel de quem adapta).
    """

    def __init__(self, id_agencia, relogio, registro, estado):
        self.id_agencia = id_agencia
        self.relogio = relogio
        self.registro = registro
        self.estado = estado
        self._avisou_bloqueio = set()
        self._tarefa = None

    # ------------------------------------------------------------ fase 1

    def preparar(self, tx_id, operacao, coordenador, vetor_envio=None):
        """Vota SIM ou NAO. So vota SIM se tem certeza de que conseguira aplicar
        a operacao quando o coordenador mandar - e, ao votar SIM, grava a
        promessa em disco ANTES de responder."""
        if vetor_envio:
            self.relogio.ao_receber(vetor_envio)

        tipo = operacao["tipo"]
        id_conta = operacao["idConta"]
        valor = operacao["valor"]
        # A chave inclui o tipo porque, numa transferencia entre contas da MESMA
        # agencia, ela participa duas vezes da mesma transacao (debito e credito).
        chave = f"{tx_id}:{tipo}"

        with self.estado.lock:
            existente = self.estado.participacoes.get(chave)
            if existente is not None:
                # Idempotencia: o coordenador pode repetir a pergunta (rede).
                # Responde o mesmo voto de antes, sem reservar de novo.
                voto = "NAO" if existente["estado"] == "ABORTADO" else "SIM"
                return {"voto": voto, "motivo": existente.get("motivo"), "vetorEnvio": self.relogio.ao_enviar()}

            conta = self.estado.contas.get(id_conta)
            motivo = None
            if config.agencia_responsavel(id_conta) != self.id_agencia or conta is None:
                motivo = f"Conta {id_conta} nao encontrada nesta agencia."
            elif tipo not in ("DEBITO", "CREDITO"):
                motivo = f"Operacao desconhecida: {tipo}."
            elif valor <= 0:
                motivo = "Valor deve ser maior que zero."
            elif tipo == "DEBITO" and saldo_disponivel(conta) < valor:
                motivo = "Saldo insuficiente."

            participacao = {
                "txId": tx_id,
                "coordenador": coordenador,
                "operacao": {"tipo": tipo, "idConta": id_conta, "valor": valor},
            }
            if motivo:
                participacao.update(estado="ABORTADO", motivo=motivo)
                self.estado.participacoes[chave] = participacao
                self.estado.salvar()
                vetor = self.relogio.evento_local()
            else:
                if tipo == "DEBITO":
                    conta.reservado += valor  # o dinheiro fica "travado"
                participacao["estado"] = "PREPARADO"
                self.estado.participacoes[chave] = participacao
                self.estado.salvar()  # promessa duravel ANTES de responder SIM
                vetor = self.relogio.evento_local()

        if motivo:
            self.registro.registrar("2PC_VOTO_NAO", vetor, {"txId": tx_id, "tipo": tipo, "idConta": id_conta, "valor": valor, "motivo": motivo})
            return {"voto": "NAO", "motivo": motivo, "vetorEnvio": self.relogio.ao_enviar()}

        self.registro.registrar("2PC_VOTO_SIM", vetor, {"txId": tx_id, "tipo": tipo, "idConta": id_conta, "valor": valor})
        falhar("participante-apos-votar")  # caiu depois de se comprometer, antes de responder
        return {"voto": "SIM", "vetorEnvio": self.relogio.ao_enviar()}

    # ------------------------------------------------------------ fase 2

    def decidir(self, tx_id, decisao, vetor_envio=None):
        """Aplica (COMMIT) ou descarta (ABORT) as operacoes preparadas desta
        transacao. Idempotente: receber a mesma decisao duas vezes e seguro,
        porque so participacoes ainda PREPARADO sao alteradas."""
        if vetor_envio:
            self.relogio.ao_receber(vetor_envio)
        if decisao not in ("COMMIT", "ABORT"):
            return {"erro": f"Decisao invalida: {decisao}."}

        aplicadas = []
        with self.estado.lock:
            minhas = [p for p in self.estado.participacoes.values() if p["txId"] == tx_id]
            if not minhas:
                # Nunca votou nesta transacao (ex.: caiu antes de gravar o voto).
                # ABORT nao tem nada a desfazer; COMMIT seria uma promessa que este
                # participante nunca fez.
                if decisao == "ABORT":
                    return {"ok": True, "vetorEnvio": self.relogio.ao_enviar()}
                return {"erro": "Transacao desconhecida por este participante."}

            # Uma decisao que contradiz o que ja foi aplicado (COMMIT para quem ja
            # abortou, ou o contrario) nunca acontece no protocolo: o coordenador
            # decide uma unica vez. Aparece em testes manuais - ex.: o participante
            # consultou o coordenador, recebeu ABORT (transacao desconhecida) e
            # depois chega um COMMIT a mao. Recusa (409) em vez de fingir que aplicou.
            esperado = "COMMITADO" if decisao == "COMMIT" else "ABORTADO"
            conflitantes = [p for p in minhas if p["estado"] not in ("PREPARADO", esperado)]
            if conflitantes:
                self.registro.registrar("2PC_DECISAO_CONFLITANTE", self.relogio.evento_local(), {
                    "txId": tx_id, "decisao": decisao, "estadoAtual": conflitantes[0]["estado"],
                })
                return {"erro": f"Decisao {decisao} conflita com o estado {conflitantes[0]['estado']} desta transacao."}

            falhar("participante-antes-de-aplicar")  # caiu com a decisao em maos, sem aplica-la
            for p in minhas:
                if p["estado"] != "PREPARADO":
                    continue
                conta = self.estado.contas[p["operacao"]["idConta"]]
                tipo = p["operacao"]["tipo"]
                valor = p["operacao"]["valor"]
                if decisao == "COMMIT":
                    if tipo == "DEBITO":
                        conta.saldo -= valor
                        conta.reservado -= valor
                    else:
                        conta.saldo += valor
                    p["estado"] = "COMMITADO"
                else:
                    if tipo == "DEBITO":
                        conta.reservado -= valor
                    p["estado"] = "ABORTADO"
                aplicadas.append((tipo, p["operacao"]["idConta"], valor, conta.saldo, self.relogio.evento_local()))
            if aplicadas:
                # saldo, reserva e estado da transacao mudam juntos, de forma atomica
                self.estado.salvar()

        for tipo, id_conta, valor, novo_saldo, vetor in aplicadas:
            self.registro.registrar(f"2PC_{decisao}_APLICADO", vetor, {
                "txId": tx_id, "tipo": tipo, "idConta": id_conta, "valor": valor, "novoSaldo": novo_saldo,
            })
        return {"ok": True, "vetorEnvio": self.relogio.ao_enviar()}

    # ------------------------------------------------- resolucao de duvida

    async def resolver_em_duvida(self):
        """Participante que votou SIM e nunca recebeu a decisao (o coordenador
        caiu, a rede falhou...) esta "em duvida": NAO pode decidir sozinho. Se
        abortasse por conta propria, o coordenador poderia ja ter decidido COMMIT
        e a outra agencia ter aplicado o credito. So resta perguntar ao
        coordenador, repetidamente, ate conseguir resposta."""
        with self.estado.lock:
            em_duvida = {p["txId"]: p["coordenador"] for p in self.estado.participacoes.values() if p["estado"] == "PREPARADO"}
        if not em_duvida:
            return

        async with httpx.AsyncClient(
            timeout=TIMEOUT_SEGUNDOS,
            headers={config.CABECALHO_TOKEN_INTERNO: config.TOKEN_INTERNO},
        ) as cliente:
            for tx_id, id_coordenador in em_duvida.items():
                url = next(a["url"] for a in config.AGENCIAS if a["id"] == id_coordenador)
                try:
                    resposta = await cliente.get(f"{url}/2pc/status/{tx_id}")
                    resposta.raise_for_status()
                    decisao = resposta.json().get("decisao")
                except (httpx.HTTPError, ValueError):
                    if tx_id not in self._avisou_bloqueio:
                        self._avisou_bloqueio.add(tx_id)
                        self.registro.registrar("2PC_BLOQUEADA_AGUARDANDO_COORDENADOR", self.relogio.evento_local(), {
                            "txId": tx_id, "coordenador": id_coordenador,
                        })
                    continue
                if decisao in ("COMMIT", "ABORT"):
                    self.registro.registrar("2PC_RESOLVIDA_POR_CONSULTA", self.relogio.evento_local(), {
                        "txId": tx_id, "decisao": decisao, "coordenador": id_coordenador,
                    })
                    # decidir() pega a lock e faz fsync: vai para uma thread, para
                    # nao travar o event loop (Bully, rotas async) enquanto isso.
                    await asyncio.to_thread(self.decidir, tx_id, decisao)
                    self._avisou_bloqueio.discard(tx_id)
                # EM_ANDAMENTO: o coordenador ainda esta na fase 1; pergunta de novo depois.

    async def _loop(self):
        # Como o heartbeat do Bully: a proxima rodada so comeca quando a atual
        # termina, e um erro inesperado nao mata o loop para sempre.
        while True:
            try:
                await self.resolver_em_duvida()
            except Exception as erro:  # noqa: BLE001
                print(f"[2PC participante] erro na resolucao de duvida: {erro!r}", flush=True)
            await asyncio.sleep(INTERVALO_RESOLUCAO_SEGUNDOS)

    def iniciar_resolucao(self):
        self._tarefa = asyncio.create_task(self._loop())

    def encerrar(self):
        if self._tarefa:
            self._tarefa.cancel()
