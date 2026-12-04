import asyncio
import uuid

import httpx

import src.config as config
from src.services.falhas import falhar

TIMEOUT_SEGUNDOS = 2.0
INTERVALO_REENTREGA_SEGUNDOS = 3.0


class Coordenador:
    """Papel de COORDENADOR no 2PC (Sprint 4, Parte C): quem conduz a transacao
    e decide. No ICEIBank, e a agencia que o Bully elegeu como lider.

    Estados de uma coordenacao (estado.coordenacoes, gravado em disco):
      PREPARANDO -> fase 1 em andamento, sem decisao ainda;
      DECIDIDA   -> decisao gravada (COMMIT ou ABORT), entregando aos participantes;
      CONCLUIDA  -> todos os participantes confirmaram a decisao.

    Concorrencia: tudo aqui roda no event loop. As alteracoes nas coordenacoes
    sao feitas dentro de `with estado.lock:` (sem nenhum await dentro), porque
    o salvar() de outra thread (uma rota "def" de conta, por exemplo) serializa
    estes mesmos dicionarios.
    """

    def __init__(self, id_agencia, relogio, registro, estado, eventos_nuvem=None):
        self.id_agencia = id_agencia
        self.relogio = relogio
        self.registro = registro
        self.estado = estado
        self.eventos_nuvem = eventos_nuvem  # Parte F (SNS); None ate la
        self._tarefa = None

    @staticmethod
    def _url(id_agencia):
        return next(a["url"] for a in config.AGENCIAS if a["id"] == id_agencia)

    @staticmethod
    def _cliente():
        return httpx.AsyncClient(
            timeout=TIMEOUT_SEGUNDOS,
            headers={config.CABECALHO_TOKEN_INTERNO: config.TOKEN_INTERNO},
        )

    # ------------------------------------------------------------ fase 1

    async def _pedir_voto(self, cliente, tx_id, p):
        vetor_envio = self.relogio.ao_enviar()
        self.registro.registrar("2PC_PREPARAR_ENVIADO", vetor_envio, {
            "txId": tx_id, "para": p["agencia"], **p["operacao"],
        })
        try:
            resposta = await cliente.post(f"{self._url(p['agencia'])}/2pc/preparar", json={
                "txId": tx_id,
                "operacao": p["operacao"],
                "coordenador": self.id_agencia,
                "vetorEnvio": vetor_envio,
            })
            resposta.raise_for_status()
            corpo = resposta.json()
            self.relogio.ao_receber(corpo["vetorEnvio"])
            voto, motivo = corpo["voto"], corpo.get("motivo")
        except (httpx.HTTPError, ValueError, KeyError):
            # Sem resposta dentro do prazo conta como voto NAO.
            voto, motivo = "NAO", f"Agencia {p['agencia']} nao respondeu a tempo."
            self.registro.registrar("2PC_VOTO_TIMEOUT", self.relogio.evento_local(), {
                "txId": tx_id, "agencia": p["agencia"],
            })
        with self.estado.lock:
            p["voto"] = voto
            p["motivo"] = motivo

    # ------------------------------------------------------------ fase 2

    async def _entregar_decisao(self, cliente, coord, p):
        if p["confirmou"]:
            return
        vetor_envio = self.relogio.ao_enviar()
        self.registro.registrar("2PC_DECISAO_ENVIADA", vetor_envio, {
            "txId": coord["txId"], "para": p["agencia"], "decisao": coord["decisao"],
        })
        try:
            resposta = await cliente.post(f"{self._url(p['agencia'])}/2pc/decidir", json={
                "txId": coord["txId"],
                "decisao": coord["decisao"],
                "vetorEnvio": vetor_envio,
            })
            resposta.raise_for_status()
            corpo = resposta.json()
            if corpo.get("vetorEnvio"):
                self.relogio.ao_receber(corpo["vetorEnvio"])
        except (httpx.HTTPError, ValueError):
            # Participante fora do ar (ou ainda sem a transacao): a reentrega
            # periodica tenta de novo.
            return
        with self.estado.lock:
            p["confirmou"] = True
            self.estado.salvar()

    def _concluir_se_tudo_confirmado(self, coord):
        with self.estado.lock:
            if coord["estado"] != "DECIDIDA" or not all(p["confirmou"] for p in coord["participantes"]):
                return
            coord["estado"] = "CONCLUIDA"
            self.estado.salvar()
            vetor = self.relogio.evento_local()
        self.registro.registrar("2PC_CONCLUIDA", vetor, {"txId": coord["txId"], "decisao": coord["decisao"]})

    @staticmethod
    def resumo(coord):
        """Resposta ao cliente. Alem dos campos do roteiro (txId, resultado,
        motivos, pendentesDeConfirmacao), leva "mensagem" (sucesso) ou "erro"
        (abortada): sao os campos que o frontend e o app ja exibem."""
        motivos = [p["motivo"] for p in coord["participantes"] if p["voto"] != "SIM" and p["motivo"]]
        pendentes = [p["agencia"] for p in coord["participantes"] if not p["confirmou"]]
        corpo = {
            "txId": coord["txId"],
            "resultado": coord["decisao"],
            "motivos": motivos,
            "pendentesDeConfirmacao": pendentes,
            "coordenador": coord["coordenador"],
        }
        if coord["decisao"] == "COMMIT":
            corpo["mensagem"] = "Transferencia concluida (2PC: COMMIT)."
        else:
            corpo["erro"] = "Transferencia nao realizada (2PC: ABORT). " + " ".join(motivos)
        return corpo

    # ------------------------------------------------------------ transacao

    async def coordenar(self, id_origem, id_destino, valor):
        tx_id = str(uuid.uuid4())
        coord = {
            "txId": tx_id,
            "coordenador": self.id_agencia,
            "estado": "PREPARANDO",
            "decisao": None,
            "idOrigem": id_origem,
            "idDestino": id_destino,
            "valor": valor,
            "participantes": [
                {
                    "agencia": config.agencia_responsavel(id_origem),
                    "operacao": {"tipo": "DEBITO", "idConta": id_origem, "valor": valor},
                    "voto": None, "motivo": None, "confirmou": False,
                },
                {
                    "agencia": config.agencia_responsavel(id_destino),
                    "operacao": {"tipo": "CREDITO", "idConta": id_destino, "valor": valor},
                    "voto": None, "motivo": None, "confirmou": False,
                },
            ],
        }
        with self.estado.lock:
            self.estado.coordenacoes[tx_id] = coord
            self.estado.salvar()
            vetor = self.relogio.evento_local()
        self.registro.registrar("2PC_INICIO", vetor, {
            "txId": tx_id, "idOrigem": id_origem, "idDestino": id_destino, "valor": valor,
        })

        async with self._cliente() as cliente:
            # FASE 1: pergunta a todos os participantes se podem se comprometer.
            await asyncio.gather(*(self._pedir_voto(cliente, tx_id, p) for p in coord["participantes"]))
            falhar("coordenador-antes-de-decidir")

            # DECISAO: commit so se TODOS votaram SIM; qualquer outra coisa e abort.
            # Gravar a decisao em disco e o ponto sem volta da transacao.
            with self.estado.lock:
                coord["decisao"] = "COMMIT" if all(p["voto"] == "SIM" for p in coord["participantes"]) else "ABORT"
                coord["estado"] = "DECIDIDA"
                self.estado.salvar()
                vetor = self.relogio.evento_local()
            self.registro.registrar(f"2PC_DECISAO_{coord['decisao']}", vetor, {
                "txId": tx_id, "idOrigem": id_origem, "idDestino": id_destino, "valor": valor,
            })
            falhar("coordenador-apos-decidir")
            if self.eventos_nuvem is not None:
                self.eventos_nuvem.publicar_decisao(coord)  # Parte F, fora do caminho critico

            # FASE 2: comunica a decisao a todos.
            await asyncio.gather(*(self._entregar_decisao(cliente, coord, p) for p in coord["participantes"]))
        self._concluir_se_tudo_confirmado(coord)
        return self.resumo(coord)

    # ------------------------------------------------ reentrega e recuperacao

    async def reentregar_pendentes(self):
        """Reenvia decisoes que algum participante ainda nao confirmou."""
        with self.estado.lock:
            decididas = [c for c in self.estado.coordenacoes.values() if c["estado"] == "DECIDIDA"]
        if not decididas:
            return
        async with self._cliente() as cliente:
            for coord in decididas:
                await asyncio.gather(*(
                    self._entregar_decisao(cliente, coord, p) for p in coord["participantes"] if not p["confirmou"]
                ))
                self._concluir_se_tudo_confirmado(coord)

    def recuperar(self):
        """Chamado UMA vez, ao subir, antes de aceitar requisicoes. Transacoes que
        estavam na fase 1 quando a agencia caiu nunca chegaram a uma decisao: por
        seguranca, sao abortadas ("aborto presumido"). Nenhum participante pode
        ter recebido COMMIT, porque essa decisao nunca foi tomada."""
        presumidas = []
        with self.estado.lock:
            for coord in self.estado.coordenacoes.values():
                if coord["estado"] == "PREPARANDO":
                    coord["decisao"] = "ABORT"
                    coord["estado"] = "DECIDIDA"
                    presumidas.append(coord["txId"])
            if presumidas:
                self.estado.salvar()
        for tx_id in presumidas:
            self.registro.registrar("2PC_ABORTO_PRESUMIDO", self.relogio.evento_local(), {"txId": tx_id})

    def status_de(self, tx_id):
        """Resposta a um participante em duvida: "qual foi a decisao?"."""
        with self.estado.lock:
            coord = self.estado.coordenacoes.get(tx_id)
            if coord is None:
                return {"decisao": "ABORT", "observacao": "transacao desconhecida (aborto presumido)"}
            if coord["decisao"]:
                return {"decisao": coord["decisao"]}
            return {"decisao": "EM_ANDAMENTO"}

    async def _loop(self):
        while True:
            await asyncio.sleep(INTERVALO_REENTREGA_SEGUNDOS)
            try:
                await self.reentregar_pendentes()
            except Exception as erro:  # noqa: BLE001
                print(f"[2PC coordenador] erro na reentrega: {erro!r}", flush=True)

    def iniciar_reentrega(self):
        self._tarefa = asyncio.create_task(self._loop())

    def encerrar(self):
        if self._tarefa:
            self._tarefa.cancel()
