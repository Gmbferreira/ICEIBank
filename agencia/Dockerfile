# Imagem de uma agencia do ICEIBank (Sprint 4). A mesma imagem serve para as 3
# agencias: quem diferencia e a variavel AGENCIA_ID (docker-compose.yml).
FROM python:3.12-slim

# Logs (print) aparecem na hora no "docker compose logs", sem buffer.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencias primeiro: enquanto o requirements.txt nao mudar, o Docker reusa
# esta camada e o "docker compose up --build" fica rapido.
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY src ./src

# Estado (contas, transacoes) e logs ficam fora da imagem, num volume: o disco
# do container e efemero e some quando ele e recriado.
ENV DATA_DIR=/dados
VOLUME /dados

# Porta = PORTA_BASE + AGENCIA_ID (4000, 4001, 4002). "exec" faz o uvicorn ser o
# processo principal do container: recebe o SIGTERM do "docker compose stop"
# e, se terminar com erro (ex.: falha injetada no 2PC), o restart: on-failure
# do compose reinicia o container.
CMD ["sh", "-c", "exec uvicorn src.app:app --host 0.0.0.0 --port $((${PORTA_BASE:-4000} + ${AGENCIA_ID:-0}))"]
