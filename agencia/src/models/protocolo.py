from pydantic import BaseModel


class Operacao2PC(BaseModel):
    tipo: str        # "DEBITO" ou "CREDITO"
    idConta: int
    valor: float


class PrepararRequest(BaseModel):
    """Fase 1: o coordenador pergunta se o participante consegue aplicar a operacao."""
    txId: str
    operacao: Operacao2PC
    coordenador: int
    vetorEnvio: list[int] | None = None


class DecidirRequest(BaseModel):
    """Fase 2: o coordenador comunica a decisao final (COMMIT ou ABORT)."""
    txId: str
    decisao: str
    vetorEnvio: list[int] | None = None
