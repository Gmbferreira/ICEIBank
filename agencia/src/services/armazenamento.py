import json
import os
import threading

import src.config as config
from src.models.contas import Conta


class EstadoDuravel:
    """Tudo que precisa sobreviver a uma queda: contas, reservas e o estado das
    transacoes distribuidas (Sprint 4, 2PC).

    Vive em UM unico arquivo por agencia (DATA_DIR/estado-agencia-<id>.json),
    gravado de forma atomica: escreve num arquivo temporario, forca a gravacao
    em disco (fsync) e so entao troca o nome para o definitivo (os.replace e
    atomico). Assim, uma mudanca de saldo e a mudanca do estado da transacao sao
    gravadas juntas - ou nenhuma das duas.

    Concorrencia: as rotas "def" do FastAPI rodam numa pool de threads e o
    consumidor do RabbitMQ em outra thread. Quem altera contas/transacoes deve
    fazer isso dentro de `with estado.lock:` e chamar salvar() ainda dentro do
    bloco; caso contrario, uma thread poderia gravar no disco um estado que
    outra thread estava no meio de alterar. RLock (reentrante) porque salvar()
    tambem pega a lock e e chamado por quem ja a tem.
    """

    def __init__(self, id_agencia):
        os.makedirs(config.DATA_DIR, exist_ok=True)
        self.caminho = os.path.join(config.DATA_DIR, f"estado-agencia-{id_agencia}.json")
        self.lock = threading.RLock()
        self.contas: dict[int, Conta] = {}
        self.coordenacoes: dict[str, dict] = {}
        self.participacoes: dict[str, dict] = {}
        self.carregar()

    def carregar(self):
        if not os.path.exists(self.caminho):
            return
        with open(self.caminho, encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
        # JSON so tem chaves texto: o id da conta volta a ser int aqui.
        self.contas = {int(id_conta): Conta(**conta) for id_conta, conta in dados.get("contas", {}).items()}
        self.coordenacoes = dados.get("coordenacoes", {})
        self.participacoes = dados.get("participacoes", {})

    def salvar(self):
        with self.lock:
            dados = {
                "contas": {str(id_conta): conta.model_dump() for id_conta, conta in self.contas.items()},
                "coordenacoes": self.coordenacoes,
                "participacoes": self.participacoes,
            }
            temporario = self.caminho + ".tmp"
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(dados, arquivo, ensure_ascii=False)
                arquivo.flush()             # buffer do Python -> sistema operacional
                os.fsync(arquivo.fileno())  # sistema operacional -> disco
            os.replace(temporario, self.caminho)  # troca atomica
