import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

import src.config as config
from src.controllers.auth import obter_usuario_atual
from src.models.contas import TransferenciaRequest

router = APIRouter(tags=["transferencias"])

# O pedido encaminhado espera o 2PC inteiro na lider (votos com timeout de 2 s +
# entrega da decisao): bem mais que o timeout de 1 s do Bully.
TIMEOUT_ENCAMINHAMENTO_SEGUNDOS = 15.0


@router.post("/transferencias", dependencies=[Depends(obter_usuario_atual)])
async def transferir(request: Request, dados: TransferenciaRequest):
    """Sprint 4: toda transferencia passa pelo Two-Phase Commit.

    Qualquer agencia recebe o pedido do cliente (continua exigindo JWT), mas quem
    COORDENA e sempre a lider eleita pelo Bully. Se esta agencia nao e a lider,
    encaminha o pedido a ela pela rota interna /2pc/coordenar.

    Sprint 2 -> Sprint 4: antes, o debito era aplicado aqui e o credito publicado
    no RabbitMQ; se a agencia caisse entre os dois, o dinheiro sumia. Agora o
    debito so e aplicado quando a lider decide COMMIT, e ela so decide COMMIT se
    os dois lados (debito e credito) prometeram, em disco, que conseguem aplicar.

    Respostas: 200 (COMMIT), 422 (ABORT, com os motivos) e 503 (sem lider, ou a
    lider nao respondeu - nada foi aplicado, ou o 2PC se resolve sozinho).
    """
    id_agencia = request.app.state.id_agencia
    if dados.valor <= 0:
        raise HTTPException(status_code=400, detail="Valor deve ser maior que zero.")
    if dados.idOrigem == dados.idDestino:
        raise HTTPException(status_code=400, detail="Origem e destino devem ser diferentes.")

    lider = request.app.state.bully.obter_lider_atual()
    if lider is None:
        raise HTTPException(status_code=503, detail="Sem lider eleita no momento. Tente novamente.")

    if lider == id_agencia:
        resumo = await request.app.state.coordenador.coordenar(dados.idOrigem, dados.idDestino, dados.valor)
        return JSONResponse(status_code=200 if resumo["resultado"] == "COMMIT" else 422, content=resumo)

    url = next(a["url"] for a in config.AGENCIAS if a["id"] == lider)
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_ENCAMINHAMENTO_SEGUNDOS,
            headers={config.CABECALHO_TOKEN_INTERNO: config.TOKEN_INTERNO},
        ) as cliente:
            resposta = await cliente.post(f"{url}/2pc/coordenar", json=dados.model_dump())
        corpo = resposta.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            status_code=503,
            detail=f"Coordenador (agencia {lider}) indisponivel. Nada foi aplicado, ou o 2PC resolvera sozinho; consulte o saldo antes de repetir.",
        )
    if resposta.status_code == 409:
        # A lider mudou entre a consulta e o encaminhamento (eleicao em curso).
        raise HTTPException(status_code=503, detail="A lider mudou durante o pedido. Tente novamente.")
    return JSONResponse(status_code=resposta.status_code, content=corpo)
