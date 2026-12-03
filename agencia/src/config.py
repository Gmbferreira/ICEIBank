import os

# Sprint 4: a configuracao passa a vir de variaveis de ambiente. Em containers,
# as agencias se enxergam pelo nome do servico (agencia-1), nao por 127.0.0.1.

# OFFSET pessoal (dois ultimos digitos da matricula/RA). Necessario apenas para
# rodar fora de containers numa maquina compartilhada do laboratorio. Com o
# docker compose cada agencia tem a sua porta (4000, 4001, 4002), entao zero.
OFFSET = 0

NUMERO_AGENCIAS = 3
PORTA_BASE = int(os.getenv("PORTA_BASE", str(4000 + OFFSET)))

# 127.0.0.1 e nao "localhost" como padrao: no Windows, localhost tenta primeiro o
# IPv6 (::1), onde o uvicorn nao escuta, e so depois cai no IPv4 - o que pode
# levar perto de 2 s. Com o timeout de 1 s do Bully, uma agencia VIVA seria
# tratada como fora do ar. No compose: AGENCIAS_HOSTS=agencia-0,agencia-1,agencia-2.
HOSTS = os.getenv("AGENCIAS_HOSTS", "127.0.0.1,127.0.0.1,127.0.0.1").split(",")

# Onde ficam os arquivos que precisam sobreviver a um reinicio (estado e logs).
# Em containers aponta para o volume (/dados); fora deles, agencia/data.
_PASTA_AGENCIA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.getenv("DATA_DIR") or os.path.join(_PASTA_AGENCIA, "data")

# Segredo compartilhado entre as agencias para as rotas internas (Bully e 2PC),
# enviado no cabecalho x-token-interno. Sem ele a agencia nem sobe (app.py).
TOKEN_INTERNO = os.getenv("TOKEN_INTERNO", "")
CABECALHO_TOKEN_INTERNO = "x-token-interno"

# AGENCIA_URL_<id> permite sobrescrever a URL completa de uma agencia
# (util na nuvem, onde cada agencia tem uma URL publica propria).
AGENCIAS = [
    {"id": i, "url": os.getenv(f"AGENCIA_URL_{i}") or f"http://{HOSTS[i].strip()}:{PORTA_BASE + i}"}
    for i in range(NUMERO_AGENCIAS)
]


def agencia_responsavel(id_conta: int) -> int:
    """Particao: a agencia dona da conta e definida por id_conta % numero_de_agencias."""
    return id_conta % NUMERO_AGENCIAS
