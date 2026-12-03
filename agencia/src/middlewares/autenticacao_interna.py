import hmac

from fastapi import Header, HTTPException

import src.config as config


def autenticacao_interna(x_token_interno: str | None = Header(default=None)):
    """Protege as rotas que so outras agencias deveriam chamar (Bully e 2PC).

    Exige o cabecalho x-token-interno com o segredo compartilhado entre as
    agencias (TOKEN_INTERNO). Ausente ou errado -> 401.

    hmac.compare_digest em vez de "==": a comparacao leva o mesmo tempo
    acertando ou errando no primeiro caractere, entao nao da para descobrir o
    segredo medindo o tempo de resposta.
    """
    if x_token_interno is None or not hmac.compare_digest(x_token_interno, config.TOKEN_INTERNO):
        raise HTTPException(status_code=401, detail="Token interno ausente ou invalido.")
