def saldo_disponivel(conta):
    """Saldo que realmente pode ser gasto agora: o saldo menos o que esta
    reservado por transacoes distribuidas (2PC) que ainda nao terminaram."""
    return conta.saldo - (conta.reservado or 0)
