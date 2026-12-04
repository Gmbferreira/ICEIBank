"""Mostra, para cada agencia, as transacoes 2PC que ela conhece e em que estado
estao (Sprint 4, Parte E), e confere o invariante da Parte D.

Uso (da raiz do projeto, com as agencias no ar - docker compose ou subir.sh):
    python3 agencia/transacoes.py              # todas as transacoes
    python3 agencia/transacoes.py --ultimas 5  # so as 5 mais recentes por agencia

O TOKEN_INTERNO vem do terminal ou, se nao estiver definido, do .env da raiz.
So usa a biblioteca padrao: roda com o python3 do sistema, sem o .venv.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

PASTA_AGENCIA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PASTA_AGENCIA)


def ler_token_do_env():
    caminho = os.path.join(PASTA_AGENCIA, "..", ".env")
    if not os.path.exists(caminho):
        return ""
    with open(caminho, encoding="utf-8") as arquivo:
        for linha in arquivo:
            chave, _, valor = linha.strip().partition("=")
            if chave.strip() == "TOKEN_INTERNO":
                return valor.strip().strip("\"'")
    return ""


if not os.getenv("TOKEN_INTERNO"):
    os.environ["TOKEN_INTERNO"] = ler_token_do_env()

import src.config as config  # noqa: E402  (depois de definir TOKEN_INTERNO)

CORES = {
    "CONCLUIDA": "\033[32m", "COMMITADO": "\033[32m",
    "ABORTADO": "\033[90m",
    "PREPARANDO": "\033[33m", "DECIDIDA": "\033[33m", "PREPARADO": "\033[33m",
}
FIM = "\033[0m"


def cor(estado):
    return f"{CORES.get(estado, '')}{estado}{FIM}" if sys.stdout.isatty() else estado


def consultar(agencia):
    pedido = urllib.request.Request(
        f"{agencia['url']}/2pc/transacoes",
        headers={config.CABECALHO_TOKEN_INTERNO: config.TOKEN_INTERNO},
    )
    with urllib.request.urlopen(pedido, timeout=2) as resposta:
        return json.load(resposta)


def main():
    parser = argparse.ArgumentParser(description="Estado das transacoes 2PC em cada agencia.")
    parser.add_argument("--ultimas", type=int, default=0, help="mostra so as N transacoes mais recentes de cada agencia")
    args = parser.parse_args()

    if not config.TOKEN_INTERNO:
        print("TOKEN_INTERNO nao definido (nem no terminal, nem no .env da raiz).")
        sys.exit(1)

    soma_saldos = 0.0
    soma_reservado = 0.0
    em_duvida = 0
    fora_do_ar = []

    for agencia in config.AGENCIAS:
        print(f"\n=== Agencia {agencia['id']} ({agencia['url']}) ===")
        try:
            dados = consultar(agencia)
        except urllib.error.HTTPError as erro:
            print(f"  resposta {erro.code} (token interno correto?)")
            fora_do_ar.append(agencia["id"])
            continue
        except (urllib.error.URLError, OSError):
            print("  fora do ar")
            fora_do_ar.append(agencia["id"])
            continue

        coordenacoes = dados["coordenacoes"]
        participacoes = dados["participacoes"]
        if args.ultimas:
            coordenacoes = coordenacoes[-args.ultimas:]
            participacoes = participacoes[-args.ultimas:]

        for c in coordenacoes:
            print(f"  [coordenador]  {c['txId'][:8]}  conta {c.get('idOrigem', '?')} -> {c.get('idDestino', '?')} "
                  f"valor {c.get('valor', '?')}  estado={cor(c['estado'])}  decisao={c['decisao']}")
        for p in participacoes:
            op = p["operacao"]
            print(f"  [participante] {p['txId'][:8]}  {op['tipo']:<7} conta {op['idConta']} valor {op['valor']}  "
                  f"estado={cor(p['estado'])}")
        if not dados["coordenacoes"] and not dados["participacoes"]:
            print("  (nenhuma transacao)")

        em_duvida += sum(1 for p in dados["participacoes"] if p["estado"] == "PREPARADO")
        for conta in dados.get("contas", []):
            soma_saldos += conta["saldo"]
            soma_reservado += conta["reservado"]
        contas = ", ".join(f"{c['id']}: {c['saldo']:g}" + (f" (reservado {c['reservado']:g})" if c["reservado"] else "")
                           for c in dados.get("contas", []))
        print(f"  contas -> {contas or '(nenhuma)'}  |  vetor {dados['vetor']}")

    # Invariante da Parte D: dinheiro nao e criado nem destruido (a soma dos
    # saldos nao muda) e, depois que tudo se acalma, nenhuma reserva fica presa.
    print("\n=== Invariante ===")
    aviso = f"  (sem as agencias {fora_do_ar}: soma parcial)" if fora_do_ar else ""
    print(f"  soma dos saldos: {soma_saldos:g}{aviso}")
    print(f"  total reservado: {soma_reservado:g}  |  participacoes em duvida (PREPARADO): {em_duvida}")


if __name__ == "__main__":
    main()
