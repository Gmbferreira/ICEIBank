from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

import src.config as config
from src.controllers.auth import obter_usuario_atual
from src.models.contas import Conta, CriarContaRequest, SincronizarRequest, ValorRequest
from src.services.saldo import saldo_disponivel

router = APIRouter(prefix="/contas", tags=["contas"])

TIPOS_SINCRONIZAVEIS = ("DEPOSITO", "SAQUE")


def conta_como_dict(conta):
    """Visao publica da conta. Sprint 4: inclui o reservado (travado por 2PC em
    andamento) e o disponivel (o que pode ser gasto agora). O frontend e o app
    ignoram os campos novos."""
    dados = conta.model_dump() if hasattr(conta, "model_dump") else conta.dict()
    return {**dados, "disponivel": saldo_disponivel(conta)}


# Sprint 4: as contas vivem no estado duravel (services/armazenamento.py) e toda
# rota que muda saldo altera a conta e chama estado.salvar() DENTRO de
# `with estado.lock:` - assim a mudanca e a gravacao em disco sao uma coisa so.


@router.post("", status_code=201, dependencies=[Depends(obter_usuario_atual)])
def criar_conta(request: Request, dados: CriarContaRequest):
    relogio = request.app.state.relogio
    registro = request.app.state.registro
    estado = request.app.state.estado
    id_agencia = request.app.state.id_agencia

    if config.agencia_responsavel(dados.id) != id_agencia:
        raise HTTPException(status_code=400, detail=f"Conta {dados.id} nao pertence a esta agencia.")
    if dados.saldoInicial < 0:
        raise HTTPException(status_code=400, detail="saldoInicial deve ser maior ou igual a zero.")

    with estado.lock:
        if dados.id in estado.contas:
            raise HTTPException(status_code=409, detail="Conta ja existe.")
        ts = relogio.evento_local()
        conta = Conta(id=dados.id, nomeAluno=dados.nomeAluno, saldo=dados.saldoInicial)
        estado.contas[dados.id] = conta
        estado.salvar()
    registro.registrar("CRIAR_CONTA", ts, {
        "id": dados.id,
        "nomeAluno": dados.nomeAluno,
        "saldoInicial": dados.saldoInicial,
    })
    return conta_como_dict(conta)


@router.get("/{id_conta}", dependencies=[Depends(obter_usuario_atual)])
def consultar_saldo(request: Request, id_conta: int):
    relogio = request.app.state.relogio
    estado = request.app.state.estado
    with estado.lock:
        conta = estado.contas.get(id_conta)
        if conta is None:
            raise HTTPException(status_code=404, detail="Conta nao encontrada nesta agencia.")
        dados_conta = conta_como_dict(conta)
    # Sprint 3: devolve tambem o vetor atual da agencia. O app guarda esse vetor
    # junto com o saldo e o reenvia ao sincronizar uma operacao feita offline.
    # Campo a mais na resposta: o frontend web (Sprint 1) simplesmente o ignora.
    return {**dados_conta, "vetorAtual": relogio.obter_vetor_atual()}


@router.post("/{id_conta}/depositar", dependencies=[Depends(obter_usuario_atual)])
def depositar(request: Request, id_conta: int, dados: ValorRequest):
    relogio = request.app.state.relogio
    registro = request.app.state.registro
    estado = request.app.state.estado

    if dados.valor <= 0:
        raise HTTPException(status_code=400, detail="Valor deve ser maior que zero.")
    with estado.lock:
        conta = estado.contas.get(id_conta)
        if conta is None:
            raise HTTPException(status_code=404, detail="Conta nao encontrada nesta agencia.")
        ts = relogio.evento_local()
        conta.saldo += dados.valor
        estado.salvar()
        resposta = conta_como_dict(conta)
    registro.registrar("DEPOSITO", ts, {"id": id_conta, "valor": dados.valor, "novoSaldo": resposta["saldo"]})
    return resposta


@router.post("/{id_conta}/sacar", dependencies=[Depends(obter_usuario_atual)])
def sacar(request: Request, id_conta: int, dados: ValorRequest):
    relogio = request.app.state.relogio
    registro = request.app.state.registro
    estado = request.app.state.estado

    if dados.valor <= 0:
        raise HTTPException(status_code=400, detail="Valor deve ser maior que zero.")
    with estado.lock:
        conta = estado.contas.get(id_conta)
        if conta is None:
            raise HTTPException(status_code=404, detail="Conta nao encontrada nesta agencia.")
        # Sprint 4: o limite e o DISPONIVEL, nao o saldo - o valor reservado por
        # uma transferencia 2PC em andamento nao pode ser sacado. 422 (e nao mais
        # 400): o pedido e valido, mas nao pode ser atendido agora.
        if saldo_disponivel(conta) < dados.valor:
            raise HTTPException(status_code=422, detail="Saldo insuficiente.")
        ts = relogio.evento_local()
        conta.saldo -= dados.valor
        estado.salvar()
        resposta = conta_como_dict(conta)
    registro.registrar("SAQUE", ts, {"id": id_conta, "valor": dados.valor, "novoSaldo": resposta["saldo"]})
    return resposta


@router.post("/{id_conta}/sincronizar", dependencies=[Depends(obter_usuario_atual)])
def sincronizar_operacao_pendente(request: Request, id_conta: int, dados: SincronizarRequest):
    """Sprint 3, Parte E: aplica uma operacao feita offline pelo app, se for seguro.

    O app manda junto o vetorConhecido (o vetorAtual da ultima leitura da conta).
      - Igual ao vetor atual da agencia: nada mudou desde entao -> aplica (200).
      - Diferente: algo aconteceu na agencia enquanto o app estava offline ->
        NAO aplica as cegas e devolve 409 com o estado atual, para o app decidir.
    """
    relogio = request.app.state.relogio
    registro = request.app.state.registro
    estado = request.app.state.estado

    conta = estado.contas.get(id_conta)
    if conta is None:
        raise HTTPException(status_code=404, detail="Conta nao encontrada nesta agencia.")

    tipo = dados.tipo.strip().upper()
    if tipo not in TIPOS_SINCRONIZAVEIS:
        raise HTTPException(status_code=400, detail="Tipo de operacao pendente nao suportado.")
    if dados.valor <= 0:
        raise HTTPException(status_code=400, detail="Valor deve ser maior que zero.")
    if len(dados.vetorConhecido) != config.NUMERO_AGENCIAS:
        raise HTTPException(
            status_code=400,
            detail=f"vetorConhecido deve ter {config.NUMERO_AGENCIAS} posicoes (uma por agencia).",
        )

    def aplicar():
        # Roda dentro da lock do relogio, so se os vetores forem iguais.
        if tipo == "SAQUE":
            if saldo_disponivel(conta) < dados.valor:
                raise HTTPException(status_code=422, detail="Saldo insuficiente.")
            conta.saldo -= dados.valor
        else:
            conta.saldo += dados.valor
        estado.salvar()

    # Ordem das locks: sempre estado.lock por fora e a do relogio por dentro.
    # Nenhum outro trecho pega estado.lock segurando a do relogio, entao nao ha
    # risco de deadlock.
    with estado.lock:
        relacao, vetor = relogio.executar_se_atual(dados.vetorConhecido, aplicar)
        dados_conta = conta_como_dict(conta)

    if relacao != "IGUAIS":
        # Resposta montada direto (e nao via HTTPException): o tratador de erros
        # do app.py embrulharia tudo em {"erro": {...}}, e o app precisa de
        # vetorAtual e contaAtual no nivel de cima do JSON.
        return JSONResponse(status_code=409, content={
            "erro": "Conflito detectado: o estado da conta mudou desde a ultima sincronizacao do app.",
            "relacao": relacao,
            "vetorConhecido": dados.vetorConhecido,
            "vetorAtual": vetor,
            "contaAtual": dados_conta,
        })

    registro.registrar("SINCRONIZACAO_OFFLINE", vetor, {
        "id": id_conta,
        "tipo": tipo,
        "valor": dados.valor,
        "novoSaldo": dados_conta["saldo"],
        "vetorConhecido": dados.vetorConhecido,
    })
    # Devolve tambem o vetor novo: se o app tiver outra operacao pendente na fila,
    # ela foi registrada com o vetor ANTIGO e daria conflito com a mudanca que o
    # proprio app acabou de fazer. Com este vetor, o app atualiza a proxima.
    return {**dados_conta, "vetorAtual": vetor}


@router.get("/{id_conta}/historico", dependencies=[Depends(obter_usuario_atual)])
def historico_conta(request: Request, id_conta: int):
    """Funcionalidade adicional: lista os eventos registrados da conta,
    ordenados pelo relogio vetorial."""
    registro = request.app.state.registro
    estado = request.app.state.estado

    if id_conta not in estado.contas:
        raise HTTPException(status_code=404, detail="Conta nao encontrada nesta agencia.")
    return {"conta": id_conta, "eventos": registro.ler_eventos_por_conta(id_conta)}
