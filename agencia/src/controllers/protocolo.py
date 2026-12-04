from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from src.middlewares.autenticacao_interna import autenticacao_interna
from src.models.contas import TransferenciaRequest
from src.models.protocolo import DecidirRequest, PrepararRequest

# Rotas internas do 2PC (Sprint 4), chamadas apenas por outras agencias e pelas
# ferramentas de observabilidade: todas exigem o token interno.
#
# preparar/decidir/status sao "def": rodam numa thread da pool, porque pegam a
# lock do estado e fazem fsync - se fossem async, travariam o event loop (e com
# ele o Bully e as proprias chamadas que o coordenador faz a si mesmo, quando a
# lider tambem e participante da transacao).
router = APIRouter(prefix="/2pc", tags=["2pc"], dependencies=[Depends(autenticacao_interna)])


@router.post("/preparar")
def preparar(request: Request, dados: PrepararRequest):
    return request.app.state.participante.preparar(
        dados.txId, dados.operacao.model_dump(), dados.coordenador, dados.vetorEnvio,
    )


@router.post("/decidir")
def decidir(request: Request, dados: DecidirRequest):
    resposta = request.app.state.participante.decidir(dados.txId, dados.decisao, dados.vetorEnvio)
    # Montado direto (e nao via HTTPException) para manter vetorEnvio/ok no
    # mesmo nivel do JSON nos dois casos.
    return JSONResponse(status_code=409 if "erro" in resposta else 200, content=resposta)


@router.get("/status/{tx_id}")
def status(request: Request, tx_id: str):
    return request.app.state.coordenador.status_de(tx_id)


@router.post("/coordenar")
async def coordenar(request: Request, dados: TransferenciaRequest):
    """Outra agencia recebeu o pedido do cliente e pede para esta (a lider)
    coordenar o 2PC."""
    if request.app.state.bully.obter_lider_atual() != request.app.state.id_agencia:
        raise HTTPException(status_code=409, detail="Esta agencia nao e a lider.")
    resumo = await request.app.state.coordenador.coordenar(dados.idOrigem, dados.idDestino, dados.valor)
    return JSONResponse(status_code=200 if resumo["resultado"] == "COMMIT" else 422, content=resumo)


@router.get("/transacoes")
def listar_transacoes(request: Request):
    """Estado das transacoes 2PC que esta agencia conhece (Partes B, C e E).

    Alem do pedido no roteiro, devolve as contas (saldo e reservado): com isso o
    transacoes.py confere o invariante da Parte D - soma dos saldos constante e
    nenhuma reserva presa - sem precisar de um JWT para cada conta.
    """
    estado = request.app.state.estado
    with estado.lock:
        coordenacoes = list(estado.coordenacoes.values())
        participacoes = list(estado.participacoes.values())
        contas = [{"id": c.id, "saldo": c.saldo, "reservado": c.reservado} for c in estado.contas.values()]
    return {
        "coordenacoes": coordenacoes,
        "participacoes": participacoes,
        "contas": contas,
        "vetor": request.app.state.relogio.obter_vetor_atual(),
    }
