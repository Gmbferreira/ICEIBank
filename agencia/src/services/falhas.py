import os
import sys
from datetime import datetime, timezone

import src.config as config

# Pontos do protocolo onde uma queda pode ser injetada (Parte D).
PONTOS_FALHA = (
    "participante-apos-votar",       # gravou a promessa (voto SIM), antes de responder
    "participante-antes-de-aplicar",  # recebeu a decisao, antes de aplica-la
    "coordenador-antes-de-decidir",   # depois da fase 1, antes de gravar a decisao
    "coordenador-apos-decidir",       # gravou a decisao, antes de entrega-la
)


def falhar(ponto):
    """Injecao de falhas: derruba a agencia num ponto exato do protocolo 2PC.

    So dispara se a variavel FALHA_2PC for igual ao ponto, e UMA unica vez: um
    arquivo marcador no volume (DATA_DIR/falha-<id>-<ponto>.consumida) impede que
    a agencia caia de novo toda vez que o Docker a reiniciar (restart:
    on-failure), o que viraria um loop de quedas.

    Para repetir um cenario, apague o marcador:
        docker compose exec agencia-0 sh -c "rm -f /dados/falha-*"

    os._exit(1) e nao sys.exit(1): sys.exit so levanta SystemExit, que o FastAPI
    pegaria e transformaria num erro 500 - a agencia continuaria de pe. os._exit
    encerra o processo na hora, sem rodar finally, sem fechar conexoes e sem
    gravar nada: o mais proximo de uma queda de verdade (kill -9, falta de luz).
    O codigo 1 faz o restart: on-failure do compose reiniciar o container.
    """
    if os.getenv("FALHA_2PC", "") != ponto:
        return
    id_agencia = os.getenv("AGENCIA_ID", "0")
    marcador = os.path.join(config.DATA_DIR, f"falha-{id_agencia}-{ponto}.consumida")
    if os.path.exists(marcador):
        return
    with open(marcador, "w", encoding="utf-8") as arquivo:
        arquivo.write(datetime.now(timezone.utc).isoformat())
        arquivo.flush()
        os.fsync(arquivo.fileno())
    print(f"[FALHA INJETADA] {ponto}: derrubando a agencia {id_agencia} agora", file=sys.stderr, flush=True)
    os._exit(1)
