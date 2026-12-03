from fastapi import APIRouter, Depends, Request

from src.middlewares.autenticacao_interna import autenticacao_interna

# Rotas internas do 2PC (Sprint 4), chamadas apenas por outras agencias e pelas
# ferramentas de observabilidade: todas exigem o token interno.
router = APIRouter(prefix="/2pc", tags=["2pc"], dependencies=[Depends(autenticacao_interna)])


@router.get("/transacoes")
def listar_transacoes(request: Request):
    """Estado das transacoes 2PC que esta agencia conhece (Partes B, C e E).

    Na Parte A as duas listas ainda ficam vazias: a rota ja existe para
    demonstrar a protecao das rotas internas (401 sem o token).
    """
    estado = request.app.state.estado
    with estado.lock:
        coordenacoes = list(estado.coordenacoes.values())
        participacoes = list(estado.participacoes.values())
    return {
        "coordenacoes": coordenacoes,
        "participacoes": participacoes,
        "vetor": request.app.state.relogio.obter_vetor_atual(),
    }
