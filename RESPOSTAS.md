# RESPOSTAS - ICEIBank (Sprints 1, 2, 3 e 4)

Aluno: Guilherme Martini Brina Ferreira
Matrícula/RA 1153221

> Este documento responde ao roteiro dos dois sprints. Onde a resposta mudou de
> forma relevante entre eles, marco o estado antigo como **[Sprint 1]** e o
> estado atual como **[Sprint 2]**, para ficar explícito o que a mensageria e o
> relógio vetorial resolveram.
>
> As respostas do **Sprint 3** ficam reunidas na seção "Sprint 3", no fim do
> documento: a numeração das partes recomeça no roteiro novo (há uma "Parte B"
> em cada sprint), então mantê-las juntas evita confusão.
>
> Pelo mesmo motivo, as respostas do **Sprint 4** (2PC, Docker e LocalStack) ficam
> na seção "Sprint 4", depois da do Sprint 3.

## Resumo do que foi entregue (estado atual - Sprint 2)

- Serviço de agência em **Python + FastAPI** (arquitetura MVC: rotas/controllers,
  models, services), executado 3 vezes com `AGENCIA_ID=0|1|2` nas portas
  `4021/4022/4023` (OFFSET 21 = 4000 + 21).
- Partição de contas entre as 3 agências: `id_conta % 3`.
- CRUD de contas + depósito/saque, cada operação carimbada com **relógio vetorial**
  (`[n_0, n_1, n_2]`), com as três regras `evento_local()`, `ao_enviar()` e
  `ao_receber()`.
- **Transferência local** (débito e crédito no mesmo processo) e **entre agências
  por publish/subscribe no RabbitMQ**: a origem debita e publica com confirmação do
  broker; o destino credita a partir de um consumidor. Não há mais chamada HTTP
  entre agências, e portanto não há mais rota interna `creditar-remoto` nem token
  de serviço.
- **Dead-letter queue** por agência (`fila-agencia-<id>.falhas`): crédito recusado
  por regra de negócio ou erro inesperado vão para a fila de falhas em vez de ser
  perdidos. TTL de 7 dias, sem consumidor por escolha de projeto.
- Script `agencia/mesclar_logs.py` que mescla os logs das 3 agências em uma linha
  do tempo **causalmente consistente**: ordenação topológica pelo vetor, com os
  empates (eventos concorrentes) marcados explicitamente como ordem arbitrária.
  Aceita `--csv`.
- Autenticação JWT (PyJWT) protegendo todas as rotas de contas e transferências,
  com os três cenários de teste (sem token, token válido, token expirado).
- Frontend web **React + TypeScript + Tailwind (Vite)** consumindo a API autenticada,
  exibindo o vetor de cada evento no histórico.
- **Funcionalidade adicional**: histórico de transações por conta.

Evidências em `evidencias/sprint1/` e `evidencias/sprint2/` (prints reais
capturados no Windows, com `Get-Date` visível nos terminais).

## Resumo do Sprint 1 (histórico)

- Transferência entre agências por **chamada REST direta**, com token de serviço.
- **Relógio de Lamport** (contador inteiro) no lugar do vetor.
- Limitação conhecida implementada e registrada: falha de transferência entre
  agências não reverte o débito (registra `TRANSFERENCIA_FALHOU` no log e
  retorna 502) - dinheiro sai da origem e não chega ao destino.

### O que o Sprint 2 mudou em relação a isso

| | Sprint 1 | Sprint 2 |
|---|---|---|
| Transporte entre agências | HTTP direto, token de serviço | RabbitMQ publish/subscribe |
| Relógio | Lamport (inteiro) | vetorial (uma posição por agência) |
| Destino fora do ar | 502, débito perdido | 200 "publicada", crédito retido na fila durável |
| Destino volta depois | não há recuperação | o consumidor credita quando sobe |
| Crédito chega em conta inexistente | erro 404 e mensagem consumida | `CreditoRecusado` → DLQ, mensagem preservada |
| Linha do tempo | ordem total arbitrária | ordem causal + empates marcados |

---

## Funcionalidade adicional (seção 2.1) - Histórico de transações por conta

**O que faz:** o endpoint `GET /contas/{id}/historico` (autenticado) lê o arquivo
JSONL de eventos da própria agência, filtra os eventos que envolvem a conta
(`id`, `idOrigem`, `idDestino` ou `idConta` - cobre criação, depósito, saque,
débito, crédito local e crédito remoto) e os retorna **ordenados pelo relógio
vetorial**, do mais antigo para o mais recente. **[Sprint 1]** usava o timestamp
de Lamport; **[Sprint 2]** o histórico passou a ordenar pelo vetor, que é
comparável componente a componente.

**Por que escolhi:** todas as operações obrigatórias já ficam registradas no log
de eventos (a matéria-prima da linha do tempo da Parte E). O histórico reaproveita
esse mesmo log para dar **visibilidade da "vida" da conta**, algo que os endpoints
obrigatórios não entregam: o saldo atual mostra só o estado final, mas não o que
aconteceu com a conta (quem transferiu para ela, quanto entrou/saiu, em que ordem
lógica). É comportamento novo e observável, com valor real para um usuário do banco.

**Onde está no código:**
- `agencia/src/services/registro_eventos.py` → `ler_eventos_por_conta(id_conta)`
- `agencia/src/controllers/contas.py` → rota `GET /contas/{id}/historico`
- Exibido no frontend (`frontend/src/App.tsx`) no botão "Histórico".

**Evidência:** `evidencias/sprint1/funcionalidade-adicional.png`

Durante o teste no Linux, o histórico da conta 0 retornou, em ordem causal:
`CRIAR_CONTA(1) → DEPOSITO(3) → SAQUE(4) → TRANSFERENCIA_DEBITO(5) →
TRANSFERENCIA_DEBITO(7) → TRANSFERENCIA_CREDITO(8)` - mesma ordem das operações
executadas na API.

---

## Funcionalidade adicional (Sprint 2) - Relógio vetorial e linha do tempo causal

**O que faz:** cada evento recebe um vetor `[n_0, n_1, n_2]`, com uma posição por
agência, além da `horaParede` (ISO 8601 UTC) e do `tipo`/`detalhes`. O
`agencia/mesclar_logs.py` lê os três arquivos JSONL e produz **uma única linha do
tempo causalmente consistente**: uma ordem topológica que respeita causa e efeito,
na qual os pares de eventos que são **concorrentes** (nenhum causou o outro) são
listados à parte, marcados como ordem arbitrária.

**As três regras** (`agencia/src/services/relogio_vetorial.py`):

| Regra | Operação | Efeito no vetor |
|---|---|---|
| 1 | `evento_local()` | incrementa a posição da própria agência |
| 2 | `ao_enviar()` | carimba o vetor atual no payload da mensagem |
| 3 | `ao_receber(v)` | `fusão = max(local, v)` componente a componente, e só então incrementa a posição própria |

**Por que isso e não o Lamport.** A regra 3 é a diferença de fundo. O Lamport
inteiro faz `max(local, recebido) + 1`: o número incorpora "quanto trabalho eu já
fiz", mas **não diz quem** nem **de quem** o evento veio. No vetorial, o `max()` é
feito **independente em cada posição**, então o vetor carrega o conhecimento
causal de todas as agências de forma separada. É isso que permite a afirmação que
o Lamport não sustenta: `A causou B ⟺ vetor(A) < vetor(B)` em todos os componentes
- e, quando isso é falso, saber que os dois são concorrentes em vez de apenas
"diferentes".

**A prova no cenário de teste.** Em uma execução limpa (`testar.ps1 -Etapa timeline`)
com duas transferências encadeadas 0→1 e depois 1→2:

```
[3, 0, 0]  agencia-0  TRANSFERENCIA_PUBLICADA      <- contagem local da agencia 0
[3, 3, 0]  agencia-1  TRANSFERENCIA_CREDITO_REMOTO <- fundiu [3,0,0] e virou [3,3,0]
[3, 5, 0]  agencia-1  TRANSFERENCIA_PUBLICADA      <- contagem local da agencia 1
[3, 5, 1]  agencia-2  TRANSFERENCIA_CREDITO_REMOTO <- chegou na agencia 2 com o
                                                          componente da agencia 0 junto
```

O `[3,5,1]` na agência 2 é o ponto: o crédito carrega o componente `3` da agência 0
e o `5` da agência 1, porque a agência 1 **viu** o evento da agência 0 antes de
publicar. Um relógio de Lamport mostraria apenas `[8]` (ou o contador da própria
agência 2) e essa informação estaria perdida. É a cadeia causal 0→1→2 codificada
dentro do vetor.

**Concorrência aparece como empate, não como ordem.** Na mesma execução, as três
criações de conta saem com `[1,0,0]`, `[0,1,0]` e `[0,0,1]` - nenhum desses vetores
é menor que outro, então nenhum causou os outros. A linha do tempo os ordena por
`horaParede` como desempate, mas **rotula o par como arbitrário**, que é a
informação honesta: a ordem entre eles é escolha da ferramenta, não do sistema.

**Onde está no código:**
- `agencia/src/services/relogio_vetorial.py` → `RelogioVetorial` com as três regras
- `agencia/src/services/registro_eventos.py` → grava `timestampVetorial` + `horaParede`
- `agencia/mesclar_logs.py` → ordenação topológica, detecção de concorrência, `--csv`
- `agencia/testar.ps1 -Etapa timeline` → cenário que produz a cadeia acima
- Frontend (`frontend/src/App.tsx`) → coluna "Vetor" no histórico

**Evidência:** `evidencias/sprint2/linha-do-tempo-causal.png`

**Ressalva importante:** o relógio vetorial vive **na memória** e zera a cada
reinício da agência. Logs de execuções diferentes não são comparáveis entre si
(tudo recomeça do zero), então a linha do tempo só é válida para uma execução
única. O `mesclar_logs.py` detecta esse caso - vetores repetidos entre eventos
diferentes indicam mistura de execuções - e avisa em vez de gerar uma ordem
silenciosamente errada. Para eventos do Sprint 1, que gravavam apenas
`timestampLamport`, o script converte o contador para a posição da própria agência,
o que preserva a leitura de logs antigos mas não torna execuções distintas
comparáveis.

---

## Funcionalidade adicional (Sprint 2) - Dead-letter queue

O Publish/Subscribe resolve o problema do Sprint 1 (débito sem crédito quando a
agência de destino está fora do ar), mas cria um caso novo: e se a mensagem
chegar ao destino e ainda assim não puder ser aplicada? É exatamente o que
acontece no teste de resiliência — a agência 1 reinicia, as contas (em memória)
somem, e o crédito publicado pela agência 0 chega para uma conta que não existe
mais. Antes da DLQ, o consumidor confirmava (`basic_ack`) a mensagem e ela
desaparecia sem deixar rastro: dinheiro debitado na origem, nenhuma prova do que
foi perdido.

**Topologia.** Cada agência tem duas filas: a principal (`fila-agencia-<id>`) e
a de falhas (`fila-agencia-<id>.falhas`). A principal é declarada com dois
argumentos que a ligam à dead-letter exchange:

```
fila-agencia-<id>  --(x-dead-letter-exchange=iceibank.dlx,
                       x-dead-letter-routing-key=agencia.<id>.creditar.falha)-->  iceibank.dlx
iceibank.dlx (topic, durable)  --(agencia.<id>.creditar.falha)-->  fila-agencia-<id>.falhas
```

**Política de confirmação** (`src/services/mensageria.py`):

| Situação | Confirmação | Efeito |
|---|---|---|
| Crédito aplicado | `basic_ack` | mensagem consumida |
| Recusa de negócio (`CreditoRecusado`) | `basic_nack(requeue=False)` | vai para a DLQ |
| Erro inesperado | `basic_nack(requeue=False)` | vai para a DLQ |
| Agência cai no meio do tratamento | nenhuma | o broker devolve o `delivery_tag` à fila |

`requeue=False` é o que evita o laço de mensagem "venenosa": se a causa for
permanente (conta que não existe mais), reentregar a mesma mensagem para a mesma
agência ia repetir a falha indefinidamente. Perdemos a chance de reprocessamento
automático, mas ganhamos o registro do que falhou — que é o objetivo. Como o
sistema não tem como reentregar sozinho (o publicador não guarda o resultado),
quem reentrega é uma pessoa, olhando a DLQ.

A separação entre `CreditoRecusado` e erro inesperado não muda o destino (ambos
vão para a DLQ), mas muda o que aparece no log — dá para distinguir "não havia
conta" de "deu exception", que são problemas de naturezas diferentes.

**Por que a fila de falhas tem TTL de 7 dias.** Mensagens rejeitadas servem para
diagnóstico, não para reprocessamento automático. Sem expiração elas ficariam
ocupando disco indefinidamente; `x-message-ttl = 604800000` (7 dias) faz o
broker descartá-las sozinho depois de uma semana.

**Detalhe operacional que custou tempo:** o RabbitMQ só aceita re-declarar uma
fila existente se os argumentos forem idênticos. Ao acrescentar os argumentos de
dead-letter, o `queue_declare` das filas que já existiam respondia **406
PRECONDITION_FAILED** e o consumidor morria no startup. As filas do projeto
precisaram ser deletadas uma vez, para que a agência as recriasse já com a
DLX — de lá a necessidade de o script de evidência avisar o número de
consumidores por fila (`agencia/filas.py --alerta`), já que um processo antigo
conectado à mesma fila roubaria a mensagem e o crédito apareceria na agência
errada.

**Onde está no código:**
- `agencia/src/services/mensageria.py` → `EXCHANGE_DLX`, `nome_fila_falhas`,
  `argumentos_fila`, `CreditoRecusado` e a política de `ack`/`nack` no callback
- `agencia/src/app.py` → `processar_credito_remoto` levanta `CreditoRecusado`
  (um `return` silencioso faria o consumidor confirmar a mensagem)
- `agencia/filas.py` → listagem das DLQs e leitura do conteúdo (`--corpo`, que
  devolve cada mensagem à fila, sem consumir)

**Evidência:** `evidencias/sprint2/dlq.png`

Saída real do teste de resiliência: a agência 1 registra
`[Vetor [5, 1, 0]] CREDITO_REMOTO_FALHOU` com motivo `conta nao encontrada`, e a
mensagem aparece em `fila-agencia-1.falhas` com o corpo
`{"idConta": 1, "valor": 20.0, "vetorEnvio": [5, 0, 0], "origemAgencia": 0}`.

---

## Parte B (seção 6.4)

**[Sprint 1] P1 - Por que o relógio de Lamport usa `max(contador_local, timestampRecebido) + 1`
ao receber, em vez de simplesmente adotar o timestamp recebido?**

Se o processo simplesmente adotasse o valor recebido, o relógio local poderia
**retroceder**. Exemplo: a agência local está no contador 10 (já processou eventos
locais) e recebe uma mensagem de uma agência mais lenta com timestamp 3. Se adotasse
3, "esqueceria" que já estava em 10 - um evento novo teria carimbo menor que eventos
que o influenciaram, quebrando a regra "se A aconteceu antes de B causalmente, então
timestamp(A) < timestamp(B)". O `max(local, recebido)` garante que o relógio **nunca
retrocede** e incorpora o conhecimento causal do remetente (todos os eventos que ele
já processou até aquele ponto). O `+1` garante que o **evento de recebimento** seja
estritamente maior do que ambos, preservando a ordenação causal.

**[Sprint 1] P2 - Agência 0 no contador 10 recebe mensagem com timestamp 3. Novo valor?**

`max(10, 3) + 1 = 11`. A agência 0 fica em 11, não em 3 nem em 10. Isso mostra que
agências que processam muitos eventos (contador alto) **"puxam para cima"** as
agências mais lentas com quem trocam mensagens; o relógio de Lamport não mede
"tempo real", apenas a ordem de eventos **dentro de cada fluxo causal**. No meu
teste isso ficou visível: a `agencia-1`, que tinha feito apenas 1 evento (contador
em 1), ao receber o crédito remoto da `agencia-0` (que já estava em 5/6) saltou
direto para `Lamport 7` no `TRANSFERENCIA_CREDITO_REMOTO`.

**[Sprint 2] P3 - E no relógio vetorial, qual é a resposta equivalente?**

A mesma pergunta tem resposta análoga, com uma diferença que importa. O código
atual é `RelogioVetorial.ao_receber()`, e ele também não pode retroceder - mas
"retroceder" agora tem um sentido mais forte: **nenhuma das posições pode diminuir**.

Para o mesmo exemplo, agência 0 com `[10, 4, 2]` recebendo `[3, 7, 0]`:

```
max([10, 4, 2], [3, 7, 0]) = [10, 7, 2]     <- fusão componente a componente
[10, 7, 2] + 1 na posição 0      = [11, 7, 2]
```

A posição 0 vai a 11 (porque era 10 e o evento de recebimento tem de ser estritamente
maior que tudo que já influencei); a posição 1 vai de 4 para 7, **ganhando** o
conhecimento de que a agência 1 já tinha produzido 7 eventos quando enviou, mesmo
que eu não os tenha visto; a posição 2 fica em 2, porque o remetente ainda não sabia
de nada naquela agência.

A diferença que o vetor resolve e o Lamport não: no Lamport eu só saberia que o
contador final era 11, sem nenhuma pista de **qual agência** tinha adiantado o
relógio. No vetor,
a fusão é feita **por posição**, então eu consigo afirmar que vi os 7 eventos da
agência 1 e que nenhum evento da agência 2 me influenceou ainda. É essa granularidade
que depois permite dizer com precisão se `A` causou `B` ou se os dois são
concorrentes - assunto da Parte E.

---

## Parte D (seção 8.3)

**[Sprint 2] P1 - Por que transferência local não usa `ao_enviar()/ao_receber()`?**

As regras 2 e 3 do relógio vetorial existem **por causa da troca de mensagens
entre processos distintos**: `ao_enviar()` carimba o vetor antes de despachá-lo a
outro processo, e `ao_receber()` incorpora o vetor alheio ao chegar. Numa
transferência local, origem e destino estão **na mesma agência, no mesmo processo**:
não há mensagem atravessando a rede, e as duas operações (débito e crédito) são
eventos locais sincronizados no mesmo relógio (`evento_local()`). No código, o
crédito local usa apenas `evento_local()` e o comentário em
`src/controllers/transferencias.py` registra essa decisão.

O detalhe interessante é que agora existe uma **terceira** situação que o Sprint 1
não tinha: quando o destino é outra agência, `ao_enviar()` é chamada na origem e
`ao_receber()` no consumidor **do outro processo**, mas entre os dois há o broker.
O que a agência de origem carimba em `ao_enviar()` é o vetor no momento da
publicação, e é esse vetor (não um contador local qualquer) que viaja na mensagem -
por isso o crédito final na agência 2 carrega o componente da agência 0.

**[Sprint 1] P2 - Reproduza a falha conhecida. O saldo da origem foi revertido?**

Não. **[Sprint 1]** Derrubei a agência de destino (porta 4022) e tentei transferir
`0 → 1` o valor de 10: a resposta foi `HTTP 502` com "Falha ao contatar agência de
destino. Débito já aplicado - inconsistência conhecida", e o saldo da conta de origem
**caiu** (no teste, de 70 para 60), sem incremento na conta de destino (agência
estava fora do ar). O evento `TRANSFERENCIA_FALHOU` foi gravado no log JSONL da
agência de origem. Isso significa uma inconsistência: o dinheiro saiu da origem mas
não chegou ao destino - para um banco real isso viola a atomicidade esperada de uma
transferência (débito e crédito deveriam ser "tudo ou nada"). Era a limitação
**intencional** do Sprint 1, deixada de propósito para ser resolvida no Sprint 4.

**[Sprint 2] A mesma pergunta no estado atual: o saldo da origem foi revertido?**

Não, e agora a resposta completa é mais interessante do que um simples "não". Com o
publish/subscribe, derrubar a agência de destino muda o que a resposta significa:

| | Sprint 1 | Sprint 2 |
|---|---|---|
| Resposta | `502` - "falha ao contatar destino" | `200` - `{"status": "publicada"}` |
| Débito na origem | aplicado, e o dinheiro sumia | aplicado, e o dinheiro fica **retido na fila** |
| Destino volta depois | nada acontece | o consumidor credita e o saldo aparece |
| Evento no log | `TRANSFERENCIA_FALHOU` | `TRANSFERENCIA_PUBLICADA` |

Ou seja: **o débito continua não sendo revertido** - a resposta é essa - mas a
consequência mudou de categoria. No Sprint 1 o dinheiro ficava "no limbo" (saiu da
origem, não existia em lugar nenhum). No Sprint 2 ele está **garantido**: a mensagem
está em `fila-agencia-<id>`, que é durable e não tem TTL, e será creditada assim que
a agência voltar. É a diferença entre *perder* e *atrasar*.

O que **não** foi resolvido, e é importante ser honesto sobre isso: **atomicidade**.
Entre o débito na origem e o crédito no destino existe uma janela em que o dinheiro
já saiu de um lado e ainda não apareceu do outro. Se alguém consultar os saldos
nesse intervalo, vê uma inconsistência. Além disso, se o processo da agência de
origem reiniciar depois de publicar, o débito já foi aplicado e não há como
descobrir sozinho que o crédito está pendente. O publish/subscribe resolveu a
**perda** de mensagens; a atomicidade de visibilidade continua sendo problema do
Sprint 4, e as duas alternativas classical são as mesmas descritas em P3.

**P3 - Duas formas de corrigir no Sprint 4 (alto nível):**

1. **Saga (compensação):** a transferência vira uma sequência de passos com ações
   compensatórias. Se o crédito remoto falhar, a agência de origem executa uma
   **compensação** (crédito de volta na conta de origem, registrando no log), e o
   sistema segue consistente. Simples e tolerante a falhas parciais, mas não "dura"
   imediatamente (há uma janela de inconsistência enquanto a compensação não roda).
2. **Two-Phase Commit (2PC):** um **coordenador** pede a todas as agências envolvidas
   que se preparem (`prepare`); só se todas confirmarem capacidade de aplicar, o
   coordenador manda `commit` e o débito/crédito são aplicados juntos; se qualquer
   uma recusar ou falhar, o coordenador manda `abort` e todas estão garantidas a
   reverter. Garante atomicidade forte, mas tem problemas clássicos (bloqueio,
   ponto único de falha do coordenador).

---

## Parte E (seção 10.3)

**P1 - O que significa Lamport não garantir a "volta"?**

A propriedade garantida é só a **ida**: *se* A aconteceu antes de B causalmente,
então `timestamp(A) < timestamp(B)`. A volta não vale - `timestamp(A) < timestamp(B)`
**não** implica que A influenciou B. Na linha do tempo, dois eventos com timestamps
diferentes podem perfeitamente ser **concorrentes** (independentes), apenas ordenados
arbitrariamente pelo sort. Então, o relógio de Lamport produz uma **ordem total**, mas
que pode inserir eventos concorrentes em qualquer posição - a ordem total é uma
"arbitragem" conveniente, não um registro fiel de causalidade.

**P2 - Lamport sozinho seria suficiente? Por que motiva o relógio vetorial?**

Não, e o motivo é que a informação de **concorrência** se perde. O Lamport garante
só a "ida" (causa ⟹ ordem), então ele sempre entrega uma **ordem total**. Quando
dois eventos têm timestamps **diferentes**, o Lamport não diz se a ordem é causal ou
apenas arbitrária - e é justamente aí que ele mente com convicção. No teste do
Sprint 1 isso apareceu: `[Lamport 1] agencia-0 CRIAR_CONTA` e `[Lamport 1]
agencia-1 CRIAR_CONTA` eram empates que denunciavam concorrência, mas
`[Lamport 7] agencia-0 TRANSFERENCIA_DEBITO` e `[Lamport 7] agencia-1
TRANSFERENCIA_CREDITO_REMOTO` tinham o mesmo valor sem qualquer relação - e o
mesmo Lamport conseguiria produzir `agencia-2 (7)` antes de `agencia-0 (7)`, que é
uma leitura impossível da história real. Comparei com `horaParede` e as ordens
coincidiam, mas hora de parede não é confiável entre máquinas diferentes (relógios
dessincronizados, latência, e o próprio tempo de execução).

**[Sprint 2] O que o vetor resolve na prática.** O relógio vetorial mantém um vetor
de contadores, um por agência, e a comparação passa a ser **componente a
componente**:

```
A causou B  ⟺  para todo i:  vetor_i(A) < vetor_i(B)
A e B concorrentes  ⟺  nenhum é menor que o outro em todos os componentes
```

No cenário de teste (`-Etapa timeline`), a linha do tempo sai assim:

```
  #  vetor           agencia     tipo
  1  [1, 0, 0]       agencia-0   CRIAR_CONTA                     <- concorrentes
  2  [0, 1, 0]       agencia-1   CRIAR_CONTA                        entre si
  3  [0, 0, 1]       agencia-2   CRIAR_CONTA
  ...
  7  [3, 3, 0]       agencia-1   TRANSFERENCIA_CREDITO_REMOTO    <- causa de 8
  8  [3, 4, 0]       agencia-1   TRANSFERENCIA_DEBITO            <- causa de 9
  9  [3, 5, 0]       agencia-1   TRANSFERENCIA_PUBLICADA
 10  [3, 5, 1]       agencia-2   TRANSFERENCIA_CREDITO_REMOTO    <- carrega o
                                                                     componente 0
```

Os eventos 7 a 10 formam uma cadeia causal e o vetor **explica** por quê: cada um é
estritamente maior que o anterior em algum componente. Já os eventos 1 a 3 são
mutuamente concorrentes (nenhum vetor é menor que o outro), então o `mesclar_logs.py`
os ordena por `horaParede` como desempate e **marca o par como arbitrário** - que é
a informação honesta, em vez de uma ordem total inventada. Com o Lamport, os
eventos 1 a 3 também saíam em alguma ordem, mas nada na saída dizia que essa ordem
não significava nada.

---

## Parte F (seção 11.3)

**P1 - Autenticação x autorização. O que a implementação verifica?**

- **Autenticação** (quem é você): verificada - o login valida credenciais e emite o
  JWT; cada requisição protegida valida a assinatura e a expiração do token.
- **Autorização** (o que você pode fazer): **não** é verificada em relação a dono de
  conta. Qualquer usuário autenticado **consegue sacar/depositar/transferir de
  qualquer conta** que ele saiba o número, desde que a conta esteja naquela agência.
  Ou seja: um usuário autenticado consegue, sim, sacar de uma conta que não é dele.
  Isso é uma limitação documentada - o roteiro foca no mecanismo de token; vincular
  usuário→contas (RBAC/ownership) é trabalho que cabe num próximo incremento.

**P2 - Por que o servidor não consulta um BD para validar o JWT a cada requisição?**

Porque o JWT é **autocontido e assinado**: o payload (quem é, quando expira) viaja
dentro do token e a assinatura é verificada **matematicamente** com a chave secreta
(no caso, HMAC-SHA256). O servidor só precisa recomputar o HMAC e comparar com a
assinatura do token + checar `exp` - tudo em memória, sem rede para BD. Implicação de
escalabilidade: os servidores **não guardam estado de sessão**, então qualquer
instância/worker pode validar qualquer requisição de forma independente (escala
horizontal trivial, sem sticky sessions e sem replica de sessão). Comparado a sessões
em memória no servidor (que exigem estado compartilhado/memcache e amarram o cliente
a uma instância), o JWT é muito mais simples de escalar; o trade-off é que o logout
não é imediato (o token só morre no `exp`).

**P3 - E se a chave secreta vazasse?**

**[Sprint 1]** Qualquer pessoa poderia **forjar tokens válidos**: escolher qualquer
usuário, qualquer `exp` futura e, principalmente, o claim `servico: true` - que era o
que autorizava a chamada interna `creditar-remoto` entre agências. Um atacante com a
chave poderia operar qualquer conta e até **emitir créditos remotos**, movimentando
dinheiro entre agências a favor próprio, sem nunca passar pelo login. A assinatura
deixava de ser uma barreira.

**[Sprint 2]** O claim `servico: true` **deixou de existir**, junto com a rota
`creditar-remoto`. O impacto do vazamento mudou de natureza: hoje o atacante forja um
token de **usuário** comum e consegue operar contas da agência que o token endereça
(sacar, depositar, transferir), mas **não consegue mais forjar crédito remoto por
HTTP**, porque não há endpoint que aceite isso - o crédito só entra pelo consumidor
do RabbitMQ, e o publicador legitima a mensagem com as credenciais do broker, não
com o JWT. Ou seja: o vetor de ataque encolheu (perdeu-se a movimentação de dinheiro
entre agências via API forjada), e o que restou é o mesmo risco de autorização que
já está documentado em P1 (operar contas de terceiros). Em ambos os sprints vale a
mesma conclusão: o segredo vem de variável de ambiente (`JWT_SECRET`), não fica
fixo no código (deixo um valor default apenas para desenvolvimento), e deve ser
rotacionado se houver suspeita de vazamento.

**Decisão de design - formato das credenciais:** usuário + senha (JSON em
`POST /auth/login`), com um único usuário administrador definido por variáveis de
ambiente (`ADMIN_USUARIO`/`ADMIN_SENHA`, padrão `admin`/`icei123`). Escolhi esse modelo
por simplicidade: o sprint não pede cadastro/múltiplos usuários, e assim o login fica
testável de imediato. O token expira em 30 minutos (`JWT_EXP_MIN`), com `iat` e `exp` no
payload. Alternativa considerada (vincular login a número de conta) foi descartada porque
amarraria a autenticação à partição de contas.

**Decisão de design - [Sprint 1] chamada interna `creditar-remoto` (supersedida):**
a chamada agência-a-agência usava um **token de serviço** (`claim servico: true`),
assinado com a mesma chave, com **expiração curta (2 min)**, gerado pela própria
agência de origem na hora. A rota `creditar-remoto` exigia esse claim - tokens de
usuário eram rejeitados com 401 (testado). No Sprint 2 essa rota **não existe mais**,
porque não há chamada HTTP entre agências: o crédito chega pelo consumidor do
RabbitMQ. Com ela sumiram o token de serviço e o claim `servico: true`.

**Decisão de design - [Sprint 2] onde fica a fronteira de confiança agora.** Sem
HTTP entre agências, a autenticação da mensagem é responsabilidade do **broker**:
as agências se autenticam em `RABBITMQ_URL` (usuário/vhost do CloudAMQP) para
publicar e consumir, e o broker garante que só um processo com essas credenciais
publica em `iceibank.eventos`. Isso reposiciona o risco: não é mais "qualquer um
que forge um token interno", é "qualquer um que obtenha as credenciais do broker".
Três consequências que eu considerei:

1. **As agências passaram a ser mutually authenticated pelo broker**, o que é mais
   forte que o token de serviço em um aspecto (a credencial do broker pode ser
   revogada; um JWT forjado não) e mais fraco em outro (a credencial é de longo prazo,
   guardada em variável de ambiente, então exige mais cuidado de rotação).
2. **A autorização por agência é implícita na topologia**: cada agência consome
   apenas a sua fila, ligada por `agencia.<id>.creditar`, e publica na exchange de
   entrada. Não existe rota HTTP onde se possa pedir "crédito para a agência que não
   é a minha" - o que no Sprint 1 era barrado apenas pelo token.
3. **O `vetorEnvio` na mensagem não é autenticado pelo broker como conteúdo**: ele é
   carimbado pela origem e simplesmente confiado pela destino na fusão (regra 3). Isso é
   aceitável porque as três agências são o mesmo domínio de confiança, mas se algum
   dia existisse uma agência de outro domínio, o `vetorEnvio` passaria a precisar de
   assinatura própria - o broker garante quem **enviou**, não o **conteúdo** enviado.

---

## Parte G (seção 12.3)

**P1 - Como o frontend "lembra" de reenviar o token?**

O token é salvo em `localStorage` (`iceibank_token`) no login. A função central de
requisição `requisicao()` em `src/api.ts` lê o token do `localStorage` **a cada
chamada** e injeta o cabeçalho `Authorization: Bearer <token>` automaticamente em
todas as requisições (exceto o próprio login). Assim nenhum componente precisa se
preocupar com o cabeçalho manualmente - é um mecanismo centralizado por `api.ts`.
A agência de entrada (porta) também fica no `localStorage` (`iceibank_base_url`) para
persistir a escolha entre sessões.

**P2 - E se o token expirar no meio de uma operação?**

A API responde `401`; a `requisicao()` transforma em `ApiErro(401)`, e o `App.tsx`
detecta o status 401 no `tratarErro`: **limpa o token**, volta para a tela de login e
mostra uma mensagem **visível e específica** - "Sessão expirada ou token inválido. Faça
login novamente." - em vez de um erro genérico. O usuário sabe exatamente o que
aconteceu e o que fazer.

**P3 - Onde ficam o M, o V e o C no frontend?**

- **Model (M):** os tipos de domínio em `src/types.ts` (Conta, EventoHistorico) e o
  acesso aos dados encapsulado em `src/api.ts` (que conversa com a API e guarda/limpa
  o token). Parte do estado da aplicação (conta exibida, histórico, mensagem) também é
  "modelo" mantido no componente.
- **View (V):** as árvores JSX em `src/App.tsx` que renderizam as telas (login,
  operações, histórico), 100% de apresentação.
- **Controller (C):** os handlers de eventos (`onClick={...}`, `onSubmit={...}`) no
  `App.tsx`, que orquestram "o que fazer": chamar `api`, atualizar estado, exibir
  mensagem de erro/sucesso.
- De forma honesta, em um SPA pequeno com um componente principal o V e o C ficam
  **mais misturados** do que o padrão sugere (componentes React costumam unir
  renderização e comportamento), mas a separação M (tipos/API) vs. o restante está
  clara. Uma evolução para o padrão seria extrair hooks/contextos por domínio.

**Decisão de design - agência de entrada:** o cabeçalho tem um seletor com as 3
agências (`4021/4022/4023`). Escolhi porque cada agência é uma partição independente:
o frontend precisa de um "porta de entrada" configurável, já que a agência só opera
contas que são dela (`id % 3`). Uma operação numa conta de outra agência exige trocar
o seletor - mensagem informativa é mostrada quando isso acontece. Isto é exatamente o
que o roteiro pede (campo indicando qual agência é a porta de entrada).

---

## Notas de implementação

- **Formato de erro da API:** `{"erro": "..."}` - igual ao exemplo Node da disciplina
  (via `exception_handler` em `app.py`), para o frontend ler `corpo.erro` uniformemente.
- **Concorrência no relógio:** `threading.Lock` nas três operações do
  `RelogioVetorial`. Com FastAPI/Uvicorn e requisições concorrentes, o vetor é
  estado compartilhado entre a thread das requisições e a thread do consumidor do
  RabbitMQ - mesmo em single-worker, o lock evita condição de corrida na leitura,
  na fusão e na escrita (equivalente ao `synchronized` do exemplo Java).
- **O relógio zera no restart:** o vetor é estado em memória, então um reinício
  devolve todos os contadores a zero. Isso é coerente com as contas também estarem
  em memória, mas tem consequência prática: logs de execuções diferentes não podem
  ser comparados. O `mesclar_logs.py` avisa quando detecta isso.
- **Consumidor em thread daemon:** o consumo do RabbitMQ roda em thread separada da
  do Uvicorn, e o `stop_consuming()` no shutdown fecha a conexão para o processo não
  ficar preso. Sem `--reload`, que abriria um consumidor duplicado por fila.
- **Cuidados operacionais**: não usar `--reload`, e conferir `agencia/filas.py --alerta`
  antes de cada cenário - um processo de teste anterior ainda conectado consome a
  mensagem e o crédito aparece na agência errada.
- **Contas em memória** (`app.state.contas`, um dict): proposital, como o roteiro -
  se o processo reiniciar, as contas somem.
- **Logs:** `agencia/data/eventos-<agencia>.jsonl`, fora do Git (`.gitignore`).
  Evidências vão em `evidencias/`, não na pasta `data/`.
- **Escrita dos logs com `flush=True`:** os eventos precisam estar no arquivo antes
  que o processo possa morrer por falta de memória ou por um restart durante o
  teste; sem flush, os últimos eventos do cenário de resiliência sumiriam.

---

# Sprint 3 - Eleição de líder (Bully), app Flutter e offline-first

## [Sprint 3] Parte A (seção 5.5)

**Execução de referência.** As respostas abaixo usam a subida real das 3 agências
(`agencia\subir.ps1`, as três iniciadas no mesmo instante). Eventos de eleição
extraídos dos logs `agencia/data/eventos-agencia-*.jsonl`, em ordem de hora:

```
21:17:54.494 agencia-0 [1, 0, 0]   ELEICAO_INICIADA {'idAgencia': 0}
21:17:54.494 agencia-1 [0, 1, 0]   ELEICAO_INICIADA {'idAgencia': 1}
21:17:54.494 agencia-2 [0, 0, 1]   ELEICAO_INICIADA {'idAgencia': 2}
21:17:56.172 agencia-2 [0, 0, 2]   TORNOU_LIDER     {'idAgencia': 2}
21:17:56.461 agencia-1 [2, 3, 0]   ELEICAO_RECEBIDA {'de': 0, 'minhaId': 1}
21:17:56.749 agencia-2 [3, 0, 4]   ELEICAO_RECEBIDA {'de': 0, 'minhaId': 2}
21:17:56.751 agencia-2 [3, 0, 5]   ELEICAO_INICIADA {'idAgencia': 2}
21:17:56.999 agencia-2 [3, 0, 6]   TORNOU_LIDER     {'idAgencia': 2}
21:17:57.275 agencia-2 [3, 2, 8]   ELEICAO_RECEBIDA {'de': 1, 'minhaId': 2}
21:17:57.277 agencia-2 [3, 2, 9]   ELEICAO_INICIADA {'idAgencia': 2}
21:17:57.519 agencia-2 [3, 2, 10]  TORNOU_LIDER     {'idAgencia': 2}
21:17:58.071 agencia-1 [3, 4, 12]  LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 1}
21:17:58.080 agencia-0 [4, 0, 7]   LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 0}
21:17:58.082 agencia-0 [5, 2, 11]  LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 0}
21:17:58.349 agencia-1 [3, 5, 13]  LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 1}
21:17:58.352 agencia-1 [3, 6, 14]  LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 1}
```

Resultado final (`testar.ps1 -Etapa lider`): as 3 agências no ar, todas com
`liderAtual = 2`.

**P1 - Por que o algoritmo de Bully sempre elege o processo de maior ID, e não o de
menor? O resultado seria diferente (mas ainda assim correto) se a regra fosse
invertida?**

"Maior ID" é uma **convenção**, não uma necessidade. O que o algoritmo precisa é de
um critério de desempate **total e conhecido por todos**: cada agência sabe o ID de
todas as outras (`config.AGENCIAS`), então, olhando só para quem está vivo, todas
chegam sozinhas à mesma conclusão sobre quem deve vencer. O nome "bully" (valentão)
vem justamente disso: o processo "mais forte" sempre toma a liderança dos menores.

Se a regra fosse invertida (vence o **menor** ID ativo), o algoritmo continuaria
correto, só que espelhado: a eleição seria enviada para os IDs menores, e quem não
ouvisse resposta de ninguém menor se declararia líder. Na nossa execução a líder
seria a agência 0 em vez da 2 - **resultado diferente, mas igualmente correto**,
porque continua havendo uma única líder com que todas concordam. O que quebraria o
algoritmo não é a direção da regra, e sim um critério que as agências pudessem
avaliar de forma diferente (por exemplo, "a que tiver menos carga agora", que muda
com o tempo e cada uma mede de um jeito). Em sistemas reais, o ID costuma codificar
uma prioridade (a máquina mais robusta recebe o maior ID), e o "maior vence" passa a
ter um significado prático.

**P2 - No passo 4 da tarefa, você deve ter visto mais de uma agência declarar
`TORNOU_LIDER` durante a subida, antes de convergir. Isso é um bug, ou um
comportamento esperado do algoritmo?**

É **comportamento esperado**. Na nossa execução, o que se repetiu não foram
agências diferentes se declarando líder, e sim a **mesma agência (2) se declarando
três vezes**. Pelo log acima:

1. As três agências subiram no mesmo milissegundo (`21:17:54.494`) e cada uma
   iniciou a própria eleição, como manda o `app.py` no startup.
2. A agência 2 não tem ninguém com ID maior: venceu sozinha
   (`TORNOU_LIDER [0, 0, 2]`).
3. Em seguida chegou a eleição que a agência 0 tinha mandado para ela
   (`ELEICAO_RECEBIDA de 0`). A regra 4 do Bully obriga quem recebe uma eleição a
   responder e iniciar a própria - então a 2 refez a eleição e se declarou de novo
   (`[3, 0, 6]`).
4. O mesmo aconteceu com a eleição da agência 1 (`ELEICAO_RECEBIDA de 1` ->
   `TORNOU_LIDER [3, 2, 10]`).

A agência 2 não sabe que "já é líder e todos sabem disso": cada eleição recebida
pode significar que alguém perdeu a líder de vista, então ela reafirma. Isso gera
anúncios repetidos (a agência 1 registrou 3 `LIDER_ANUNCIADO`, a agência 0
registrou 2 - um dos anúncios não foi registrado por ela, provavelmente por não ter
chegado dentro do timeout de 1 s), mas o conteúdo é sempre o mesmo, `liderId: 2`, e
a redundância até ajudou: mesmo com um anúncio a menos, a agência 0 convergiu.

As agências 0 e 1 **não** chegaram a se declarar líder nesta execução porque a 2 já
estava no ar quando elas perguntaram, e respondeu. Também se vê no log o efeito da
flag `eleicao_em_andamento`: a agência 1 recebeu a eleição da 0 (`21:17:56.461`)
enquanto a própria eleição ainda esperava resposta da 2, e por isso não abriu uma
segunda eleição em paralelo (não há `ELEICAO_INICIADA` dela logo depois).

Se as agências subissem em momentos diferentes (por exemplo, 0 e 1 primeiro e a 2
alguns segundos depois), veríamos o caso que o roteiro descreve: a agência 1 se
declararia líder, e a liderança mudaria de mãos quando a 2 subisse e iniciasse a
própria eleição. Isso também não seria bug: o Bully só garante que o resultado
**final** é o maior ID ativo; enquanto o conjunto de agências ativas ainda está
mudando, líderes provisórios são esperados. Seria bug se o sistema terminasse com
duas líderes diferentes, ou com uma líder que não fosse a de maior ID - o que não
aconteceu: o `testar.ps1 -Etapa lider` mostrou as três concordando com a 2.

**P3 - O endpoint `/bully/eleicao` não tem nenhuma autenticação. Qualquer processo
que descubra a URL de uma agência pode disparar uma eleição nela. Isso é um problema
de segurança real para este projeto? Por quê, ou por que não?**

**Neste projeto, hoje, o risco é baixo - mas a brecha é real e cresce no Sprint 4.**

Por que é baixo agora:

- As agências escutam só em `127.0.0.1` (o uvicorn mostra `Uvicorn running on
  http://127.0.0.1:4023`): de fora da máquina, ninguém alcança as rotas `/bully/*`.
  Quem consegue chamá-las já está dentro da máquina, onde poderia fazer coisa pior.
- Neste sprint a líder é **só informativa**: nenhuma operação bancária depende dela.
  Uma eleição forçada não move dinheiro nem altera saldo.
- Disparar uma eleição nem muda o resultado: ela sempre converge para o maior ID
  ativo. O efeito de um abuso de `/bully/eleicao` é tráfego extra (uma "tempestade"
  como a da subida a cada chamada), ou seja, um problema de negação de serviço, não
  de integridade.

Por que a brecha é real:

- O endpoint mais perigoso é o **`/bully/coordenador`**, que também não tem
  autenticação: `receber_coordenador` aceita qualquer `liderId` sem conferir nada.
  Um processo malicioso pode anunciar `liderId: 0` com as três agências vivas, e as
  agências passam a acreditar nisso - o heartbeat da Parte B só verifica se a líder
  **responde**, e a agência 0 responde, então a líder falsa se mantém.
- O campo `vetorEnvio` também é confiado sem validação: um vetor forjado como
  `[999, 999, 999]` é incorporado pelo `ao_receber` (fusão por `max`) e "infla" o
  relógio da agência para sempre, bagunçando a ordem causal dos logs.
- No **Sprint 4** a líder vai coordenar as transações distribuídas (2PC). Aí, quem
  conseguir eleger ou anunciar uma líder passa a decidir quem coordena commits de
  dinheiro - deixa de ser informativo.

Mitigações proporcionais ao projeto: manter as agências restritas a `127.0.0.1` /
rede interna; exigir um segredo compartilhado entre agências (um cabeçalho com token
de serviço, separado do JWT dos clientes) nas rotas `/bully/*`; e validar o conteúdo
das mensagens (rejeitar `liderId` que não esteja em `config.AGENCIAS` e vetores com
tamanho errado). Em produção, o padrão seria TLS mútuo (mTLS) entre os serviços.
Isso segue o mesmo raciocínio do domínio de confiança do consumidor do RabbitMQ
(Sprint 2): mensagens entre agências não carregam JWT porque vêm de dentro do
sistema, mas isso só é seguro enquanto o canal for de fato restrito às agências.

## [Sprint 3] Parte B (seção 6.4)

**Execução de referência.** Agências reiniciadas já com o heartbeat (intervalo de
3 s, timeout de 1 s) e com as URLs entre agências em `127.0.0.1` (ver "Notas do
Sprint 3"). Depois da convergência inicial para a agência 2, a janela da agência 2
foi fechada. Eventos do failover, extraídos dos `.jsonl`:

```
22:41:33.133 agencia-1 [4, 6, 14]   LIDER_ANUNCIADO     {'liderId': 2, 'agencia': 1}   <- estável
   ... janela da agência 2 fechada ...
22:42:35.724 agencia-1 [4, 7, 14]   LIDER_NAO_RESPONDEU {'liderAtual': 2, 'agencia': 1}
22:42:35.725 agencia-1 [4, 8, 14]   ELEICAO_INICIADA    {'idAgencia': 1}
22:42:36.721 agencia-0 [7, 2, 12]   LIDER_NAO_RESPONDEU {'liderAtual': 2, 'agencia': 0}
22:42:36.722 agencia-0 [8, 2, 12]   ELEICAO_INICIADA    {'idAgencia': 0}
22:42:37.011 agencia-1 [4, 10, 14]  TORNOU_LIDER        {'idAgencia': 1}
22:42:37.265 agencia-1 [9, 12, 14]  ELEICAO_RECEBIDA    {'de': 0, 'minhaId': 1}
22:42:37.266 agencia-1 [9, 13, 14]  ELEICAO_INICIADA    {'idAgencia': 1}
22:42:37.563 agencia-0 [11, 11, 14] LIDER_ANUNCIADO     {'liderId': 1, 'agencia': 0}
22:42:38.576 agencia-1 [9, 16, 14]  TORNOU_LIDER        {'idAgencia': 1}
22:42:38.864 agencia-0 [12, 17, 14] LIDER_ANUNCIADO     {'liderId': 1, 'agencia': 0}
```

Sem nenhuma intervenção manual, as duas agências restantes perceberam a queda,
elegeram a agência 1 (a de maior ID entre as vivas) e o `testar.ps1 -Etapa lider`
confirmou o consenso das duas na líder 1, com a 2 "fora do ar".

**P1 - O que aconteceria se o intervalo do heartbeat (`intervaloMs`) fosse muito
curto (ex.: 100ms)? E se fosse muito longo (ex.: 60 segundos)?**

O intervalo define o **tempo máximo para perceber a queda**. No pior caso, a líder
cai logo depois de uma verificação bem-sucedida, e a próxima só acontece um
intervalo depois - e ainda leva até o timeout (1 s) para concluir que ela não
respondeu. Com 3 s, isso dá no máximo uns 4 s de "cegueira", mais o tempo da
eleição. No log, as duas agências detectaram a queda com 1 s de diferença entre si
(`35.724` e `36.721`): cada uma tem o próprio ciclo de heartbeat, iniciado no
momento em que subiu, então elas não verificam em sincronia.

- **Muito curto (100 ms):** cada agência que não é líder faz 10 `GET /bully/lider`
  por segundo - com 3 agências, 20 requisições por segundo só de verificação, mais as
  linhas correspondentes no log de acesso de cada processo, sem nenhum ganho real
  (a líder não cai 10 vezes por segundo). Pior que o custo é a **sensibilidade**:
  com verificações tão frequentes, qualquer soluço momentâneo (uma pausa do processo,
  um pico de CPU, uma resposta mais lenta) vira "líder caiu" e dispara uma eleição
  desnecessária, que por sua vez gera a sua própria rajada de mensagens. O intervalo
  também ficaria menor que o timeout (1 s): no exemplo em Node, com `setInterval`,
  as verificações se acumulariam umas sobre as outras enquanto a anterior ainda
  espera resposta. Na minha implementação isso não ocorre, porque o loop
  (`_loop_heartbeat`) só agenda a próxima verificação depois que a atual termina -
  mas o intervalo efetivo passaria a ser ditado pelo timeout, não pelo parâmetro.
- **Muito longo (60 s):** a rede fica tranquila, mas o sistema pode passar **até um
  minuto** acreditando numa líder morta. Neste sprint isso só deixa o painel do app
  desatualizado; no Sprint 4, com a líder coordenando o 2PC, seria um minuto de
  transações entre agências paradas, esperando um coordenador que não existe mais.

O ponto de equilíbrio é um intervalo bem maior que a latência normal e que o
timeout (para não gerar falsos positivos), mas pequeno o bastante para que o tempo
de detecção seja aceitável para quem depende da líder. Os 3 s do roteiro ficam
nessa faixa para uma rede local.

**P2 - A agência que você derrubou e subiu de novo pode, dependendo do ID dela,
"tomar" a liderança de volta mesmo que a eleição atual estivesse funcionando bem.
Isso é desejável? Que problema prático isso pode causar em um sistema real?**

É exatamente o que o Bully faz por definição: ao subir, a agência 2 chama
`agendar_eleicao()` no startup (`app.py`), não encontra ninguém com ID maior, se
declara líder (`TORNOU_LIDER`) e anuncia isso às outras, que aceitam o anúncio sem
questionar (`receber_coordenador`). A liderança troca de mãos de novo (1 -> 2), mesmo
com a agência 1 liderando sem nenhum problema. Foi o que aconteceu ao religar a
agência 2 com `subir.ps1 -Agencias 2`, uns 6 minutos depois do failover:

```
22:49:13.216 agencia-2 [0, 0, 1]    ELEICAO_INICIADA {'idAgencia': 2}
22:49:13.576 agencia-2 [0, 0, 2]    TORNOU_LIDER     {'idAgencia': 2}
22:49:13.830 agencia-0 [13, 17, 14] LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 0}
22:49:13.841 agencia-1 [9, 19, 14]  LIDER_ANUNCIADO  {'liderId': 2, 'agencia': 1}
```

Em menos de 1 s a agência 1 deixou de ser líder, sem ter falhado. O log também mostra
um efeito colateral do reinício: o relógio vetorial da agência 2 voltou a zero
(`[0, 0, 1]`), mas as outras já tinham visto a posição 2 chegar a 14. Pela fusão por
`max`, os novos eventos da agência 2 (posição 2 = 2, 3, 4...) ficam "escondidos"
atrás do 14 até ela ultrapassá-lo - o relógio não percebe que houve um processo novo.

**Na maioria dos casos isso não é desejável.** A troca não corrige nenhuma falha -
ela troca uma líder saudável por outra, só porque a nova tem ID maior. Problemas
práticos:

- **Troca no meio de uma operação.** No Sprint 4 a líder vai coordenar o 2PC. Se a
  troca acontecer depois que a líder antiga mandou o "prepare" e antes de mandar o
  "commit", as agências participantes ficam esperando uma decisão de um coordenador
  que deixou de ser líder, e a líder nova não sabe que aquela transação existe. O
  resultado é uma transação travada (ou, sem cuidado, decidida duas vezes).
- **Instabilidade em cascata.** Uma agência de ID alto que reinicia em loop (falha
  intermitente) provoca uma troca de liderança a cada vez que volta e outra a cada
  vez que cai - o sistema passa mais tempo trocando de líder do que trabalhando.
- **Custo de cada troca.** Cada eleição é uma rajada de mensagens e de eventos de
  log (no failover acima, a agência 1 chegou a se declarar líder duas vezes, uma para
  cada eleição iniciada).

Alternativas usadas na prática: ao subir, a agência **pergunta primeiro** se já existe
uma líder (`GET /bully/lider` em qualquer outra) e, se existir, entra como seguidora
em vez de iniciar uma eleição; ou o sistema usa **mandatos numerados** (como o
"term" do Raft), em que uma líder só é substituída quando falha, e não quando aparece
alguém "maior". A troca preemptiva só faz sentido quando o ID realmente representa
algo melhor (por exemplo, a máquina mais robusta), e mesmo assim de preferência num
momento sem operações em andamento.

**P3 - O `TIMEOUT_MS` de 1 segundo é usado tanto para detectar uma agência fora do ar
quanto para decidir se alguém respondeu a uma eleição. O que aconteceria se a rede
estivesse genuinamente lenta e isso ultrapassasse 1 segundo?**

O algoritmo **não consegue distinguir "lenta" de "morta"**: para ele, qualquer
resposta que demore mais de 1 s equivale a não ter resposta. Com uma líder viva,
porém lenta:

1. O heartbeat das outras agências estoura o timeout, registra
   `LIDER_NAO_RESPONDEU` e inicia uma eleição - um **falso positivo**.
2. A eleição envia `ELEICAO` para a líder lenta, que também não responde a tempo.
   Então uma agência de ID menor conclui que ninguém maior está vivo e se declara
   líder.
3. Mas a líder original continua achando que é a líder, porque ela **nunca
   verifica a si mesma** (`verificar_lider` retorna logo quando `lider_atual ==
   id_agencia`). Por um tempo há **duas agências se considerando líder** (o
   chamado *split-brain*).
4. A situação tende a se corrigir sozinha: a requisição de eleição que "estourou o
   timeout" do lado de quem enviou ainda chega à líder lenta, que a processa
   (`receber_eleicao`), refaz a própria eleição e se anuncia de novo. A liderança
   volta para ela - até o próximo atraso, que repete o ciclo. Numa rede
   persistentemente lenta, o resultado é uma liderança que fica oscilando.

Neste projeto vimos uma versão real disso. Na Parte A, com as URLs ainda em
`localhost`, a resolução do Windows tentava primeiro o IPv6 (`::1`), onde o uvicorn
não escuta, antes de cair no IPv4 - um atraso de quase 2 s, maior que o timeout. O
efeito apareceu nos logs: a agência 0 registrou só 2 dos 3 anúncios da líder, e o
`testar.ps1` (com `-TimeoutSec 2`) marcava agências vivas como fora do ar. Depois da
troca para `127.0.0.1`, na execução desta Parte B, as agências 0 e 1 registraram
os 3 anúncios cada uma, e nenhum `LIDER_NAO_RESPONDEU` apareceu enquanto as três
estavam no ar.

O que reduziria o problema: um timeout calibrado pela latência real da rede (e
configurável, em vez de fixo no código); exigir **várias falhas seguidas** antes de
declarar a líder morta, em vez de uma; e fazer a própria líder confirmar
periodicamente que ainda é reconhecida (ou usar mandatos numerados, como na P2),
para que uma líder "isolada" perceba que foi substituída.

## [Sprint 3] Parte C (seção 7.3)

**Execução de referência.** Saída de `python historico_lideranca.py` sobre os logs
das duas execuções feitas até aqui (a da Parte A e a da Parte B, com o failover e
a volta da agência 2). Horários em hora local:

```
=== Linha do tempo de lideres ===
A partir de 12/11 18:17:56.172: Agencia 2 e a lider   [lider inicial]
A partir de 12/11 18:17:56.999: Agencia 2 e a lider   [reafirmacao (ja era a lider)]
A partir de 12/11 18:17:57.519: Agencia 2 e a lider   [reafirmacao (ja era a lider)]
A partir de 12/11 19:41:31.572: Agencia 2 e a lider   [lider inicial]
A partir de 12/11 19:41:32.343: Agencia 2 e a lider   [reafirmacao (ja era a lider)]
A partir de 12/11 19:41:32.861: Agencia 2 e a lider   [reafirmacao (ja era a lider)]
A partir de 12/11 19:42:37.011: Agencia 1 e a lider   [TROCA 2 -> 1 (apos queda da lider 2)]
A partir de 12/11 19:42:38.576: Agencia 1 e a lider   [reafirmacao (ja era a lider)]
A partir de 12/11 19:49:13.576: Agencia 2 e a lider   [TROCA 1 -> 2 (agencia 2, de ID maior, voltou e tomou a lideranca)]

=== Resumo ===
Declaracoes de lideranca (TORNOU_LIDER): 9
  lider inicial (inicio de execucao):   2
  reafirmacoes (mesma agencia de novo):  5
  trocas efetivas de lider:              2
```

A linha do tempo reflete a sequência pedida: líder inicial (2) -> queda -> nova
líder (1) -> volta da 2, que retoma a liderança. O script do roteiro listaria as 9
linhas `TORNOU_LIDER` iguais umas às outras; a versão em Python classifica cada uma
(inicial, reafirmação ou troca), porque sem isso a pergunta abaixo não tem resposta
direta: 9 declarações não significam 9 trocas.

**P1 - Observando a saída do script, quantas vezes a liderança mudou de mãos durante
a "tempestade" de eleições da subida inicial (Parte A), antes de estabilizar? Isso
tem algum custo real para o sistema (rede, tempo), mesmo não afetando o resultado
final?**

**Nenhuma vez.** Nas duas subidas registradas (18:17 e 19:41), a agência 2 se
declarou líder três vezes - uma na própria eleição de startup e mais uma para cada
eleição que recebeu das agências 0 e 1 -, mas a liderança nunca saiu dela: são
**3 declarações, 0 trocas**. Isso aconteceu porque as três agências subiram ao mesmo
tempo pelo `subir.ps1`, e a 2 já estava no ar quando as menores perguntaram. Se as
agências subissem uma de cada vez, em ordem crescente de ID, aí sim a liderança
mudaria de mãos durante a subida (0 -> 1 -> 2).

**Mesmo sem trocas, a tempestade tem custo.** Contando os eventos da subida da
Parte B nos logs:

| | Na tempestade | Mínimo necessário |
|---|---|---|
| Eleições iniciadas (`ELEICAO_INICIADA`) | 5 (3 no startup + 2 repetidas pela agência 2) | 3 |
| Mensagens de eleição (`POST /bully/eleicao`) | 3 | 3 |
| Declarações (`TORNOU_LIDER`) | 3 | 1 |
| Anúncios de coordenador (`POST /bully/coordenador`) | 6 | 2 |
| Tempo até o último anúncio | ~2,2 s | - |

- **Rede:** 9 requisições HTTP para chegar a um resultado que 5 resolveriam - os 4
  anúncios extras dizem exatamente o que as agências já sabiam (`liderId: 2`). Com 3
  agências é pouco, mas o Bully troca, no pior caso, um número de mensagens que
  cresce com o **quadrado** do número de processos: cada agência pergunta a todas as
  maiores e cada reafirmação anuncia para todas as outras.
- **Tempo:** entre a subida (`19:41:30.951`) e o último anúncio (`19:41:33.133`)
  passaram ~2,2 s. Durante uma parte desse intervalo as agências 0 e 1 ainda não
  conheciam nenhuma líder (`liderAtual = null` até o primeiro anúncio chegar, ~0,9 s
  depois da subida). Neste sprint isso só significa um painel momentaneamente vazio;
  no Sprint 4, qualquer operação que precise da coordenadora teria de esperar a
  eleição terminar.
- **Tempo, no pior caso:** na Parte A, ainda com as URLs em `localhost`, a mesma
  tempestade levou ~3,9 s (`21:17:54.494` -> `21:17:58.352`) e um dos 6 anúncios não
  chegou - cada mensagem extra é mais uma chance de esbarrar no timeout.
- **Log e relógio:** cada mensagem gera eventos no `.jsonl` e avança o relógio
  vetorial (a agência 2 saiu da subida com a própria posição em 14, quase tudo
  só de eleições). Mais eventos significam logs maiores e mais ruído para quem lê a
  linha do tempo - foi justamente por isso que o script precisou classificar as
  declarações.

O resultado final não muda (o maior ID sempre vence), mas a tempestade mostra que o
Bully otimiza simplicidade e garantia de convergência, não economia de mensagens.
Uma forma simples de reduzir o custo seria a agência que já é líder responder a uma
eleição recebida apenas reenviando o anúncio para quem perguntou, em vez de refazer
a eleição inteira e anunciar para todas.

## [Sprint 3] Parte D (seção 8.3)

**Execução de referência.** App rodando no emulador Android (AVD "Small Phone",
Android 14, `flutter run`), com as 3 agências no ar. Os primeiros testes foram feitos
na versão web do mesmo app, no Chrome, porque o emulador do Pixel 10 Pro abria fora
da área visível da tela. Os prints finais foram refeitos no emulador, com um AVD mais
leve.

O relógio do emulador estava em **UTC**. Por isso o horário da barra de status e o
"Atualizado às" do painel, nos prints, estão 3 h à frente da hora local: 18:47 no
print corresponde a 15:47 em Brasília. É o mesmo fuso do campo `horaParede` dos logs.
Abaixo, tudo em hora local, juntando o painel e os logs:

```
15:47:56      painel: "Agência 2 - informado pela agência 0"          (app-lider-atual.png)
              janela da agência 2 fechada
15:56:42.471  agencia-1  LIDER_NAO_RESPONDEU (liderAtual 2) -> ELEICAO_INICIADA
15:56:44.007  agencia-1  TORNOU_LIDER
15:56:44.879  agencia-0  LIDER_ANUNCIADO (liderId 1)
15:56:45.891  agencia-0  LIDER_NAO_RESPONDEU (liderAtual 1) -> ELEICAO_INICIADA
15:56:47      painel: "Eleição em andamento"
15:56:47.881  agencia-1  TORNOU_LIDER (de novo)
15:56:48.325  agencia-0  LIDER_ANUNCIADO (liderId 1)
15:57:14      painel: "Agência 1 - informado pela agência 0"          (app-failover.png)
```

Ninguém tocou no app entre os prints: as trocas apareceram na consulta periódica. A
segunda eleição, iniciada pela agência 0, é explicada na P2.

**P1 - Como o app decide com que frequência consultar `/bully/lider`? Que trade-off
você considerou ao escolher esse intervalo (resposta rápida a mudanças vs. consumo de
bateria/rede do celular)?**

O intervalo é fixo em **3 s**, igual ao heartbeat das agências
(`MonitorLideranca`, em `lib/services/monitor_lideranca.dart`). O app não tem como
saber de uma nova líder antes do próprio backend. A agência só percebe a queda no
heartbeat seguinte (até 3 s), mais 1 s de timeout, e a eleição ainda leva cerca de
1,5 s (no log acima, de `42.487` a `44.007`). Consultar mais rápido que o heartbeat
só repetiria a mesma resposta várias vezes. Consultar bem mais devagar somaria um
atraso a um processo que já leva alguns segundos. Com 3 s, o painel mostra a troca
no máximo uma consulta depois de a agência consultada saber dela.

O custo de rede em bytes é pequeno: é um GET sem corpo, com uma resposta de poucas
dezenas de bytes, 20 vezes por minuto. No celular, o custo maior é **manter o rádio
acordado**: requisições frequentes impedem que o modem volte ao modo de economia.
Para limitar esse gasto, o app:

- **para de consultar em segundo plano.** Um `AppLifecycleListener` na tela
  principal chama `parar()` quando o app é escondido e `iniciar()` quando ele volta,
  com uma consulta imediata. Ninguém vê o painel com o app minimizado, então não há
  por que gastar bateria com ele;
- **não acumula consultas.** A próxima só é agendada depois que a atual termina,
  como no heartbeat do backend. Com as agências fora do ar, cada tentativa espera
  até 2 s de timeout, e as consultas não se empilham;
- **tem um botão de atualizar,** para quem quiser uma resposta na hora.

O intervalo curto favorece a resposta rápida porque, neste sprint, o painel é a
própria demonstração do consenso, e a pessoa está olhando para ele. Num app de
produção, eu usaria um intervalo maior (10-30 s) ou um *backoff* que só aperta o
intervalo depois de uma falha. O ideal seria trocar o polling por um aviso enviado
pelo servidor (WebSocket, SSE ou push). O backend já sabe exatamente quando uma
líder é anunciada (`/bully/coordenador`), mas isso exigiria um canal novo, fora do
escopo da parte.

**P2 - Se, num momento de transição, você consultasse duas agências diferentes e elas
respondessem líderes diferentes (uma ainda não sabe da nova eleição), como seu app se
comporta? Isso é um problema real, ou se resolve sozinho na próxima consulta?**

O app não pergunta a várias agências na mesma consulta. Ele pergunta a **uma**, a
última que respondeu, e só tenta as outras se ela falhar. Ele mostra o que essa
agência acredita e sempre diz **quem** informou ("informado pela agência X"). Assim,
uma resposta defasada fica identificável na tela.

Na execução de referência, o app consultava a agência 0, que continuou no ar. A
transição passou por quatro estados, porque houve uma segunda eleição:

1. **Até `15:56:44.879`**, a agência 0 ainda respondia "líder 2". A agência 1
   percebeu a queda primeiro (`42.471`) e se elegeu antes de o heartbeat da agência 0
   rodar, e o painel mostrava uma líder que já não existia.
2. **De `44.879` a `45.891`**, com o anúncio da agência 1, a resposta passou a ser
   "líder 1".
3. **De `45.891` a `48.325`**, a agência 0 respondia `liderAtual: null`. O heartbeat
   dela para a nova líder estourou o timeout de 1 s (a máquina estava sobrecarregada
   pelo emulador), ela descartou a líder 1 e começou outra eleição. O painel "voltou
   atrás" para "Eleição em andamento".
4. **A partir de `48.325`**, a agência 1 venceu de novo, e a resposta voltou a ser
   "líder 1".

Se a agência consultada fosse a que caiu, o app passaria para a próxima. Ela poderia
dar uma resposta diferente da última exibida, e o painel apenas mostraria a nova
resposta com a nova origem. Como a agência que respondeu passa a ser a preferida, o
painel também não fica alternando entre duas agências que discordam.

**Neste sprint, não é um problema real: a diferença se resolve sozinha** em, no
máximo, um ciclo de heartbeat mais a eleição e mais uma consulta do app (alguns
segundos). Durante essa janela, as próprias agências discordam entre si. O Bully só
garante que elas **convergem**, não que concordem a cada instante, e o app apenas
reflete isso. Além disso, a líder ainda é só informativa: nenhuma operação do app
depende dela.

Passaria a ser um problema no Sprint 4, se o **app** usasse a líder para decidir
para onde mandar uma transação. Uma resposta defasada levaria a operação a uma
agência morta ou que já não coordena nada. Duas proteções evitam isso:

- deixar a decisão no backend: uma agência que não é a líder recusa ou repassa o
  pedido;
- numerar as eleições (um "mandato"): uma resposta com mandato menor seria
  reconhecida como antiga e descartada.

**P3 - Compare a arquitetura do app Flutter com a do frontend web do Sprint 1: o que
foi reaproveitável (conceitos, não necessariamente código) e o que precisou ser
pensado de forma diferente por ser uma plataforma mobile?**

**Reaproveitado:**

- **O contrato da API inteiro.** Login devolvendo JWT; o token no cabeçalho
  `Authorization: Bearer`; erros no formato `{"erro": "..."}`; e o tratamento por
  status: 401 volta para o login, 400 e 404 mostram a mensagem da agência. O backend
  não mudou nada para o app existir, além da rota nova da Parte E.
- **A separação entre a camada de API e a tela.** `api.ts` e `ApiErro` no web
  viraram `api_client.dart` e `ApiErro` no app: as telas não montam URL nem leem
  status HTTP.
- **A persistência do token em armazenamento chave-valor:** `localStorage` no web,
  `shared_preferences` no app, que é o equivalente nativo. O app também guarda a
  expiração para não reaproveitar um token vencido.
- **A transferência decidida pelo backend.** Os dois clientes só enviam origem,
  destino e valor, e quem decide se a transferência é local ou entre agências é a
  agência.

**Pensado de forma diferente:**

- **Escolha da agência.** No web, a pessoa escolhia a agência num seletor, e a URL
  ficava no `localStorage`. No app não há seletor:
  - cada operação vai sozinha para a agência responsável pela conta (`id % 3`,
    `agenciaResponsavel` em `config.dart`);
  - o login tenta as 3 agências em sequência;
  - o painel de liderança também troca de agência quando uma não responde.

  Num celular, a pessoa não deveria precisar conhecer a topologia do banco. Além
  disso, a Parte F precisa saber qual é a agência responsável por cada operação
  pendente.
- **Endereço do backend.** No navegador, `localhost` é a própria máquina. No
  emulador Android, `localhost` é o próprio emulador, e o computador fica em
  `10.0.2.2`. O endereço ficou configurável na compilação
  (`--dart-define=API_HOST=...`): o padrão é `10.0.2.2`, e para o Chrome se usa
  `127.0.0.1`.
- **HTTP sem TLS.** Desde o Android 9, apps não podem usar HTTP em texto puro por
  padrão. Foi preciso liberar isso (`usesCleartextTraffic`) e declarar a permissão
  de internet no `AndroidManifest.xml`. Em produção o certo seria HTTPS.
- **Ciclo de vida.** Uma aba do navegador fica aberta ou fechada. Um app vai para
  segundo plano e volta, e o sistema pode encerrá-lo. Isso levou à pausa do polling
  (P1) e a um gerenciamento de estado que não depende da tela:
  - o `MonitorLideranca` é um `ChangeNotifier` com timer próprio, e o painel só o
    observa (`ListenableBuilder`);
  - no web, bastava o `useState` de um único componente.
- **Rede instável como caso normal.** No web, ficar sem conexão era um erro raro.
  No app, toda requisição tem timeout (5 s nas operações, 2 s na consulta de líder),
  e "sem conexão" (status 0 no `ApiErro`) é tratado separado dos erros HTTP. Essa
  distinção prepara a Parte F, em que a falta de conexão deixa de ser erro e passa a
  ser motivo para guardar a operação na fila de pendentes.
- **Tela pequena.** No web, todos os formulários ficavam visíveis na mesma página.
  No app, depósito, saque e transferência abrem um diálogo próprio
  (`pedirOperacao`), e a tela principal fica só com o painel, a conta e os botões.
- **CORS.** O frontend web dependia do CORS liberado no backend; um app nativo não
  depende, porque o bloqueio é coisa do navegador. Nos primeiros testes, feitos no
  Chrome, o app Flutter voltou a depender dele e funcionou sem mudança: o mesmo
  middleware que atendia o frontend do Sprint 1 atendeu o app.

## [Sprint 3] Parte E (seção 9.6)

**Execução de referência.** `.\agencia\testar.ps1 -Etapa sincronizar` (conta 3 na
agência 0). Eventos registrados no `eventos-agencia-0.jsonl`:

```
13/11 11:51:51.427 agencia-0 [7, 2, 12] CRIAR_CONTA           {'id': 3, 'nomeAluno': 'Dani', 'saldoInicial': 100.0}
   ... app lê o saldo e guarda vetorAtual = [7, 2, 12] ...
13/11 11:51:51.500 agencia-0 [8, 2, 12] DEPOSITO              {'id': 3, 'valor': 50.0, 'novoSaldo': 150.0}
   ... app sincroniza SAQUE de 20 com vetorConhecido [7, 2, 12] -> HTTP 409
       (relacao ANTES, vetorAtual [8, 2, 12], contaAtual com saldo 150) ...
13/11 11:51:51.617 agencia-0 [9, 2, 12] SINCRONIZACAO_OFFLINE {'id': 3, 'tipo': 'SAQUE', 'valor': 20.0,
                                                              'novoSaldo': 130.0, 'vetorConhecido': [8, 2, 12]}
```

O 409 não gera evento (nada foi aplicado, o vetor não andou); o segundo envio, com
o `vetorAtual` devolvido no próprio 409, foi aceito e virou `[9, 2, 12]`.

**P1 - Por que a agência compara o vetor inteiro, e não só verifica se o saldo da
conta mudou? O que a comparação de vetores detecta que uma simples comparação de
saldo não detectaria?**

O saldo é um **resultado**; o vetor é o **histórico** que levou até ele. Comparar só
o saldo responde "o número é o mesmo?", e não "aconteceu alguma coisa desde que o
app olhou?" - e é a segunda pergunta que importa para decidir se é seguro aplicar
uma operação decidida com informação antiga. O que só o vetor detecta:

- **Mudanças que se anulam.** Se, enquanto o app está offline, entram um depósito de
  50 e um saque de 50, o saldo volta ao mesmo valor e a comparação de saldo diria
  "nada mudou". O vetor avançou duas vezes, e o conflito é detectado. Em sistemas
  distribuídos isso é o problema "ABA": o valor A virou B e voltou a A.
- **Mudanças vindas de outras agências.** Um crédito de transferência que chega pelo
  RabbitMQ passa pelo `ao_receber`, que funde o vetor da agência de origem. O vetor
  registra **de onde** veio a influência, não só que o número mudou.
- **A direção da diferença.** A comparação devolve `ANTES`, `DEPOIS` ou
  `CONCORRENTES`, e não só "diferente". `ANTES` (o caso do teste) é o normal: o app
  ficou para trás. `DEPOIS` significa que o app conhece um estado que a agência não
  tem mais - por exemplo, quando a agência reiniciou e o relógio voltou a zero.
  Comparando saldos, os dois casos seriam indistinguíveis.
- **Sem depender do valor que o app tinha.** Para comparar saldos, o app teria de
  mandar o saldo que viu e a agência teria de confiar nele. O vetor é um carimbo da
  própria agência: o app só devolve o que recebeu.

**P2 - Qualquer mudança no vetor da agência (mesmo em uma operação de outra conta) é
tratada como conflito. Explique por que essa simplificação existe e o que seria
necessário para tornar a detecção mais precisa, por conta.**

A simplificação existe porque **o relógio vetorial é da agência, não da conta**: há
uma única instância de `RelogioVetorial` por processo (`app.state.relogio`), e cada
posição conta eventos de uma agência inteira. A agência não tem como saber, olhando
só para `[7, 2, 12]` e `[8, 2, 12]`, se o evento que fez a posição 0 andar foi na
conta 3 ou em qualquer outra. Na dúvida, recusa - erra para o lado seguro.

O log de referência mostra que o problema é maior do que "operações de outras
contas": a conta 3 foi criada com o vetor `[7, 2, 12]`, ou seja, a agência 0 já
tinha avançado 6 vezes antes de qualquer operação bancária. Esses eventos são as
**mensagens do Bully** (eleições e anúncios de coordenador também passam por
`evento_local`, `ao_enviar` e `ao_receber`). Consequência prática: uma reeleição que
aconteça enquanto o app está offline - sem nenhum centavo mexido - também faz a
sincronização ser recusada. Numa agência com muitas contas e movimento, quase toda
operação offline daria conflito.

Para tornar a detecção precisa por conta:

1. **Uma versão por conta.** Guardar na própria `Conta` um contador (ou um vetor de
   versão, com uma posição por agência) que só avança quando **aquela conta** muda -
   inclusive pelos créditos remotos que chegam pelo RabbitMQ. O `GET /contas/{id}`
   devolveria essa versão, e o `/sincronizar` compararia só ela. Operações em outras
   contas e mensagens do Bully deixariam de causar conflito.
2. **Separar o relógio do consenso do relógio do banco**, se o vetor da agência
   continuar sendo usado: as mensagens de eleição não deveriam contar como eventos
   que invalidam operações bancárias.
3. **Identificar a "vida" do processo.** O relógio zera quando a agência reinicia, e
   os vetores se repetem entre execuções (no log, a conta 0 da execução das 21:49
   também foi criada em `[7, 2, 12]`, o mesmo vetor da conta 3 de manhã). Um vetor
   antigo guardado pelo app poderia, por coincidência, ser **igual** ao vetor atual
   de uma execução nova, e a operação seria aceita como se nada tivesse mudado. Um
   identificador de execução (gerado na subida) enviado junto com o vetor fecha essa
   brecha. Hoje ela é contida por outro motivo - as contas também somem no reinício,
   então a sincronização tende a cair em 404 - mas deixaria de ser se as contas
   passassem a ser persistentes.

**P3 - Quando a sincronização é recusada (409), a agência devolve o estado atual da
conta. O que o app deveria fazer com essa informação - descartar a operação pendente,
tentar de novo automaticamente, ou perguntar à pessoa usuária?**

**Depende do tipo de operação - e para saque, perguntar à pessoa usuária.** Esta é a
decisão de design que a Parte F implementa:

- **Descartar em silêncio: não.** É dinheiro. A pessoa registrou uma operação e viu
  um saldo provisório na tela; sumir com ela sem avisar é o pior resultado possível
  num app bancário.
- **Repetir automaticamente com o vetor novo: não para saque.** Reenviar com o
  `vetorAtual` do 409 sempre "funciona" (o teste da Parte E mostrou isso), mas é
  exatamente aplicar às cegas - só que com um passo a mais. Um saque é decidido com
  base no saldo que a pessoa viu; se o saldo mudou (no teste, de 100 para 150; poderia
  ter caído para 10), a decisão pode não fazer mais sentido.
- **Depósito é diferente.** Um depósito não depende do saldo anterior (somar 50 dá o
  mesmo efeito em qualquer ordem) e não pode falhar por saldo insuficiente. Para ele,
  uma nova tentativa automática com o `vetorAtual` devolvido é segura, e a tela só
  informa que ela aconteceu.

Comportamento planejado para o app, em caso de 409: a operação pendente fica marcada
como **"em conflito"** (não some da fila), o app substitui o saldo provisório pelo
`contaAtual.saldo` real devolvido pela agência, e mostra um aviso com as duas ações -
**"Aplicar mesmo assim"** (reenvia com o `vetorAtual` do 409) e **"Descartar"**. Assim
quem decide o que fazer com o dinheiro é a pessoa, com o saldo verdadeiro na frente.

Um detalhe que já foi preparado no backend para isso: a resposta de **sucesso** do
`/sincronizar` também devolve o `vetorAtual`. Se a fila tiver duas operações
offline, as duas foram guardadas com o mesmo vetor; depois que a primeira é aplicada,
o vetor avança por causa dela mesma, e a segunda daria um conflito "falso". Com o
vetor devolvido no sucesso, o app atualiza a próxima operação da fila antes de
enviá-la.

## [Sprint 3] Parte F (seção 10.3)

**Execução de referência.** Emulador Android ("Small Phone", Android 14), com as 3
agências no ar e a conta 3 (agência 0) criada com R$ 100. Como na Parte D, os
horários dos prints estão em UTC; abaixo, em hora local, juntando a tela e o log da
agência 0:

```
15:35:02  CRIAR_CONTA  conta 3, saldo 100                              vetor [7, 2, 12]
15:49:20  app consulta a conta 3: saldo e vetor [7, 2, 12] vão para o cache
          modo avião -> depósito de 50 entra na fila
          tela: R$ 150,00 provisório, "1 operação pendente",
                confirmado R$ 100,00, "Sem conexão"                (app-offline.png)
          modo avião desligado, sem tocar no app
15:54:07  SINCRONIZACAO_OFFLINE  DEPOSITO 50, vetorConhecido [7, 2, 12]
          -> saldo 150, vetor [8, 2, 12]                             (app-sincronizacao.png)
15:56:42  failover da Parte D: as eleições levam o vetor da agência 0 a [14, 17, 14]
          modo avião -> saque de 20 entra na fila com vetorConhecido [8, 2, 12]
          modo avião desligado -> 409, porque [8, 2, 12] != [14, 17, 14]
          tela: saque "em conflito", saldo real R$ 150,00
16:07:08  "Aplicar mesmo assim": SINCRONIZACAO_OFFLINE  SAQUE 20,
          vetorConhecido [14, 17, 14] -> saldo 130
```

**P1 - Qual biblioteca de armazenamento local você escolheu, e por quê? Quais
alternativas você considerou?**

**`shared_preferences`, com os dados em JSON**, atrás de uma classe própria
(`ArmazenamentoLocal`, em `lib/services/armazenamento_local.dart`). São duas chaves:

- `iceibank_cache_contas`: para cada conta consultada, saldo, `vetorAtual` e o
  horário da leitura;
- `iceibank_fila_pendentes`: a fila, em ordem, com tipo, valor, `vetorConhecido`,
  estado (pendente ou em conflito) e, no conflito, o saldo real e o vetor do 409.

Por que esta biblioteca:

- **Os dados são pequenos e sempre lidos inteiros.** São algumas contas e uma fila
  curta, processada do início ao fim. Não há consulta, filtro nem relacionamento, que
  é onde um banco SQL compensaria.
- **Já era dependência do app** (guarda o token desde a Parte D) e funciona igual no
  Android (um arquivo XML privado do app) e no navegador (`localStorage`). Os
  primeiros testes do app foram no Chrome, e com ela o mesmo código serviu aos dois.
- **Leitura sem custo na tela.** A classe carrega tudo uma vez, mantém uma cópia em
  memória e grava a cada mudança. A tela lê o cartão da conta a cada reconstrução sem
  decodificar JSON de novo.

Alternativas consideradas:

- **`sqflite`:** SQL de verdade, com transações. Seria a escolha para um histórico
  grande de operações. Não roda no navegador sem um pacote extra, e exige esquema e
  migrações para o que aqui são duas listas.
- **Hive:** rápido e funciona no web, mas para guardar objetos próprios exige
  *adapters* (escritos à mão ou gerados), uma dependência a mais sem ganho para este
  volume.
- **Drift:** SQL tipado sobre SQLite, com geração de código (`build_runner`). É a
  mais robusta, e também a mais pesada para duas tabelas.

Limitações conhecidas: o `shared_preferences` não tem transação (cada gravação
reescreve a lista inteira) nem criptografia. Num banco real, os dados ficariam num
armazenamento cifrado (por exemplo, SQLCipher ou `flutter_secure_storage`). Como só
o `ArmazenamentoLocal` conhece a biblioteca, trocá-la mexeria em um arquivo.

**P2 - Na tarefa 5, o que exatamente aconteceu na tela do app quando a sincronização
foi recusada? Descreva o comportamento que você implementou e explique por que
escolheu essa abordagem em vez de outra.**

**O que aconteceu.** Ao desligar o modo avião, o app tentou sincronizar sozinho, e a
agência respondeu 409. Na tela:

- apareceu um aviso em destaque (*snackbar* vermelho, 10 s, com botão de fechar):
  o saque pendente de R$ 20,00 na conta 3 **não foi aplicado**, porque a conta mudou
  na agência enquanto o app estava offline;
- o item do saque ficou vermelho, com "NÃO foi aplicado", o **saldo real** devolvido
  pela agência (`contaAtual.saldo`), o vetor atual dela e os botões **Aplicar mesmo
  assim** e **Descartar**;
- o cartão da conta deixou de mostrar o saldo provisório (R$ 130,00) e passou a
  mostrar o saldo real (R$ 150,00). O saque em conflito não entra mais na conta do
  saldo provisório, porque não foi aplicado.

Ao tocar em **Aplicar mesmo assim**, o app reenviou o saque com o `vetorAtual` que
veio no 409 (`[14, 17, 14]` no log), a agência aplicou, e o saldo foi para
R$ 130,00 com um aviso de confirmação.

**O que causou o conflito.** Nesta execução, o saldo da conta não mudou por fora: o
vetor da agência 0 avançou por causa das **eleições** do teste de failover
(`[8, 2, 12]` para `[14, 17, 14]`). É a simplificação da P2 da Parte E vista na
prática. O vetor é da agência, não da conta, e qualquer evento dela (até uma
mensagem do Bully) torna o vetor guardado pelo app antigo. O comportamento da tela é
o mesmo quando o saldo muda de verdade; a diferença está no número mostrado como
saldo real. Esse caso, com um depósito feito por fora, foi testado no backend na
Parte E (`conflito-sincronizacao.png`) e nos testes automáticos do app
(`test/sincronizador_test.dart`: saque em conflito com saldo real diferente,
depósito reaplicado, descarte).

**O comportamento implementado** (`Sincronizador`, em
`lib/services/sincronizador.dart`) segue a decisão da P3 da Parte E:

- **Saque em conflito: a pessoa decide.** Ele fica parado na fila como "em conflito"
  até alguém tocar em um dos botões. Um saque foi decidido com base no saldo que a
  pessoa via; se o saldo mudou, só ela sabe se o saque ainda faz sentido. As
  operações seguintes da mesma conta esperam essa decisão, para não serem aplicadas
  na frente dela.
- **Depósito em conflito: uma nova tentativa automática**, com o vetor do 409 e um
  aviso dizendo que houve conflito e qual era o saldo real. Somar um valor não depende
  do saldo anterior. Se a segunda tentativa também der 409, ele passa a esperar a
  decisão da pessoa, como o saque: o app não fica repetindo em laço.
- **Outras respostas.** 400 (ex.: saldo insuficiente) tira a operação da fila com
  aviso, porque repetir daria a mesma resposta. Falta de conexão ou erro 5xx mantém a
  operação para a próxima tentativa. 401 mantém a fila e leva ao login; a
  sincronização continua depois.

Por que não as alternativas:

- **descartar em silêncio** sumiria com uma operação que a pessoa viu acontecer;
- **reenviar tudo automaticamente** com o vetor novo seria aplicar às cegas, com um
  passo a mais, justamente o que a comparação de vetores quer evitar;
- **perguntar também nos depósitos** daria trabalho à pessoa sem proteger nada, já
  que o resultado de um depósito não depende do saldo.

**P3 - UI otimista significa mostrar o resultado esperado antes de ter certeza de que
ele vai acontecer. Que risco isso traz para um aplicativo bancário, especificamente?
Como seu design tenta reduzir esse risco?**

O risco é a pessoa **agir com base num dinheiro que ainda não existe** (ou que ainda
não saiu). Ela vê R$ 150 depois de um depósito offline e assume um compromisso com
esse valor. Ou vê o saque descontado e entende que o dinheiro já saiu, quando a
operação ainda pode ser recusada (saldo insuficiente) ou cair em conflito. Outro
risco: achar que a operação falhou e repeti-la, contando o mesmo valor duas vezes.
Num app de lista de tarefas, um item otimista que some é um incômodo; num banco, é
uma decisão financeira tomada com um número errado.

Como o design reduz esse risco:

- **O provisório nunca aparece sozinho.** O saldo com pendências fica em itálico e em
  outra cor, com o selo "Saldo provisório • N operações pendentes", e logo abaixo vem
  "Confirmado pela agência: R$ ...". Sem conexão, o cartão diz de quando é o dado
  ("último dado conhecido, de 15/11 18:49:20").
- **Cada pendência é visível e individual**, com o selo "Pendente de sincronização".
  O resultado também aparece: um aviso quando sincroniza, quando é recusada e quando
  dá conflito.
- **O app não aceita offline o que já sabe ser impossível.** Um saque maior que o
  saldo provisório nem entra na fila.
- **No conflito, o provisório dá lugar ao real.** O cartão passa a mostrar o saldo
  devolvido pela agência, e o saque espera a pessoa decidir com esse número na frente.
- **A ordem é preservada.** Com pendências numa conta, uma nova operação também vai
  para a fila em vez de passar na frente. Transferências não ficam pendentes offline e
  são bloqueadas enquanto a conta tiver pendências, porque o `/sincronizar` só cobre
  depósito e saque, e uma transferência pode envolver duas agências.
- **A fila é persistida.** Fechar o app ou reiniciar o aparelho não apaga uma
  operação que a pessoa viu como feita.

Uma limitação ficou para frente: a **idempotência**. Se a agência aplicar uma
operação e a resposta se perder no caminho (timeout), o app a mantém na fila e a
reenvia. Para um saque, o reenvio leva o vetor antigo, e a comparação de vetores o
transforma em conflito em vez de saque duplo. Mas o depósito, que é reaplicado
automaticamente no conflito, seria somado duas vezes. A correção é o backend aceitar
um identificador da operação (o app já gera um para cada pendência) e ignorar um
identificador repetido. Num banco real, eu também limitaria o valor dos saques
offline.

## [Sprint 3] Notas de implementação

- **Bully em asyncio, sem lock:** as rotas `/bully/*` são `async def` e as eleições e
  o heartbeat são tarefas asyncio no event loop do uvicorn. Assim `lider_atual` só é
  alterado por uma thread e dispensa o `threading.Lock` sugerido no roteiro para
  Python. O relógio vetorial, compartilhado com a thread do consumidor do RabbitMQ,
  continua com a lock própria.
- **A rota `/bully/eleicao` responde antes da eleição terminar:** a própria eleição
  da agência é disparada em segundo plano (`agendar_eleicao`). Se a rota esperasse,
  ela consultaria as agências maiores e a resposta passaria de 1 s, e quem perguntou
  acharia que esta agência caiu.
- **Heartbeat sem sobreposição:** diferente do `setInterval` do exemplo em Node, o
  loop só agenda a próxima verificação depois que a atual termina, e um erro numa
  verificação não encerra o heartbeat.
- **URLs entre agências em `127.0.0.1`:** ver P3 da Parte B. O frontend continua
  usando `localhost`, porque o navegador não tem o timeout curto do Bully.
- **Sincronização atômica (`RelogioVetorial.executar_se_atual`):** no exemplo em
  Node, comparar os vetores e depois aplicar a operação é seguro porque há uma única
  thread. Aqui as rotas `def` rodam numa pool de threads e o consumidor do RabbitMQ
  em outra; entre a comparação e a aplicação, outro depósito poderia avançar o vetor.
  A comparação, a operação e o incremento acontecem dentro da mesma lock do relógio,
  pela qual todo evento da agência passa. Validado com 200 sincronizações
  simultâneas usando o mesmo vetor: exatamente 1 foi aplicada.
- **409 montado sem `HTTPException`:** o tratador de erros do `app.py` embrulharia o
  corpo em `{"erro": {...}}`; o app precisa de `vetorAtual` e `contaAtual` no nível
  de cima do JSON.
- **`agencia/subir.ps1`:** abre uma janela por agência (logs separados para as
  evidências, e derrubar uma agência é fechar a janela). A URL do RabbitMQ fica em
  `agencia/.env`, fora do Git.

---

# Sprint 4 - Transação distribuída (2PC), containers e nuvem local

## [Sprint 4] Parte A (seção 5.10)

**Execução de referência.** As 3 agências sobem com `docker compose up --build -d`
(imagem `python:3.12-slim`, portas 4000, 4001 e 4002, um volume nomeado por agência
montado em `/dados`). Sequência executada e resultados:

| Passo | Resultado |
|---|---|
| Subida simultânea das 3 agências | todas com `liderAtual = 2` (`/bully/lider`) |
| Contas 0, 1 e 2 criadas com saldo 1000 | `201` nas três agências |
| Saque de 2000 na conta 0 | `422 Saldo insuficiente.` |
| Depósito de 50 e transferência 0 -> 1 de 100 (RabbitMQ) | conta 0 = 950, conta 1 = 1100 |
| `GET /2pc/transacoes` sem token / token errado / token certo | `401` / `401` / `200` |
| `POST /bully/eleicao` sem token | `401` |
| `docker compose restart agencia-0` e nova consulta | conta 0 continua com 950 |

Prints: `evidencias/sprint4/compose-up.png`, `persistencia-volume.png` e
`token-interno-401.png`.

Depois do restart, o arquivo de estado no volume (`/dados/estado-agencia-0.json`)
ficou assim:

```json
{"contas": {"0": {"id": 0, "nomeAluno": "Aluno 0", "saldo": 950.0, "reservado": 0.0}},
 "coordenacoes": {}, "participacoes": {}}
```

**P1 - Por que o arquivo é gravado em um temporário e depois renomeado, em vez de
sobrescrever o arquivo definitivo diretamente? O que poderia ficar no disco se a
agência caísse no meio de uma escrita direta?**

Sobrescrever o arquivo definitivo não é uma operação única. Abrir com `"w"` primeiro
**trunca** o arquivo para zero bytes, e só depois o conteúdo novo é escrito, em
pedaços. Se a agência cair nesse meio-tempo, o disco pode ficar com:

- um arquivo **vazio** (caiu logo depois de truncar);
- um JSON **pela metade** (`{"contas": {"0": {"id": 0, "sal`), que o `json.load`
  não consegue ler, e a agência nem sobe;
- no pior caso, um arquivo que é JSON válido mas mistura o estado antigo com o
  novo: por exemplo, o saldo já debitado e a transação ainda como "em andamento".

Com o temporário, o arquivo definitivo nunca é tocado durante a escrita. A sequência
em `armazenamento.py` é:

1. escrever tudo em `estado-agencia-<id>.json.tmp`;
2. `flush()`, que passa o buffer do Python para o sistema operacional;
3. `os.fsync()`, que obriga o sistema operacional a gravar no disco, em vez de
   deixar os dados só no cache de página;
4. `os.replace(tmp, definitivo)`, a troca de nome.

O rename é atômico no mesmo sistema de arquivos: quem ler o arquivo vê o estado
antigo inteiro ou o novo inteiro, nunca um meio-termo. Se a queda acontecer antes do
passo 4, sobra só um `.tmp` inútil e o definitivo continua com o estado anterior,
que era consistente. O `fsync` antes do rename é o que garante que o arquivo que
passou a ter o nome definitivo tem mesmo o conteúdo no disco. Sem ele, uma queda de
energia poderia deixar o nome novo apontando para dados que ainda estavam só na
memória.

Isso importa ainda mais por causa da decisão de guardar **tudo em um arquivo só**
(contas, reservas e transações): uma mudança de saldo e a mudança de estado da
transação que a causou são gravadas juntas, ou nenhuma das duas.

**P2 - Se você removesse o volume do `docker-compose.yml` e recriasse os containers
(`docker compose down` seguido de `up`), o que aconteceria com as contas? E se, no
meio de uma transação 2PC, um participante perdesse o disco dessa forma: o que ele
"esqueceria" e que problema isso causaria ao protocolo?**

Sem o volume, `/dados` passa a ser parte do sistema de arquivos do próprio container.
Esse disco é efêmero: o `down` **remove** os containers e, com eles, esse disco, e o
`up` cria containers novos, a partir da imagem, sem nada em `/dados`. As agências
subiriam sem nenhuma conta, como acontecia no Sprint 2 a cada reinício do processo.

Um detalhe: um simples `docker compose restart`, ou o `restart: on-failure` depois
de uma queda, **não** recria o container, só reinicia o processo. Nesse caso o
estado sobreviveria até sem volume. O que apaga é recriar: `down`/`up`, mudar a
imagem com `--build`, `docker compose rm`. Com o volume nomeado, nem isso apaga,
porque o volume só some com `docker compose down -v`. Hoje existem
`iceibank_dados-0`, `iceibank_dados-1` e `iceibank_dados-2` (`docker volume ls`).

Num participante do 2PC, perder o disco é perder **a promessa**. Se ele votou SIM
num débito, o disco guardava a participação `PREPARADO` e o valor em `reservado`.
Depois de perdê-los:

- **ele não sabe que está em dúvida:** não consulta o coordenador, porque não há
  nenhuma participação `PREPARADO` para resolver;
- **se a decisão for COMMIT, ele não consegue cumprir:** o coordenador reenvia a
  decisão, e o participante responde "transação desconhecida", porque a decisão
  chegou para um voto que ele não lembra de ter dado. Na transferência, o crédito
  seria aplicado na outra agência e o débito nunca aconteceria, ou seja, dinheiro
  criado do nada. Se a conta também sumiu, não há nem onde aplicar;
- **a reserva some:** entre votar e receber a decisão, o valor reservado volta a
  ficar "disponível", e um saque ou outra transferência poderia gastar um dinheiro
  já prometido.

O 2PC pressupõe que **o que foi gravado antes do voto sobrevive à queda**: o
participante pode cair, mas volta lembrando. Perder o disco viola essa premissa, e
nenhuma regra do protocolo compensa isso. Por isso a promessa é gravada antes de
responder SIM, e por isso o volume é obrigatório.

**P3 - O relógio vetorial (Sprint 2) não foi persistido: ao reiniciar, a agência
volta a contar de `[0,0,0]`. Isso pode violar a causalidade registrada nos logs?
Descreva um cenário concreto e proponha uma correção simples.**

Pode, e aconteceu no nosso teste. O log de eventos agora fica no volume, então ele
sobrevive ao restart e passa a misturar os eventos de antes e de depois. Trecho real
de `/dados/eventos-agencia-0.jsonl` (hora em UTC), com o
`docker compose restart agencia-0` entre 00:38:00 e 00:38:06:

```
00:37:31.219 [1, 0, 0]    ELEICAO_INICIADA         <- primeira subida
00:37:57.019 [6, 9, 12]   CRIAR_CONTA  id 0
00:37:57.132 [8, 9, 12]   TRANSFERENCIA_DEBITO  0 -> 1, 100
00:37:57.490 [9, 9, 12]   TRANSFERENCIA_PUBLICADA
00:38:00.618 [10, 9, 19]  LIDER_ANUNCIADO
          --- restart: o vetor volta a [0, 0, 0] ---
00:38:06.695 [1, 0, 0]    ELEICAO_INICIADA         <- vetor IGUAL ao da primeira subida
00:38:06.854 [4, 9, 24]   LIDER_ANUNCIADO
00:38:06.855 [10, 17, 28] LIDER_ANUNCIADO          <- posição 0 repete o 10 de antes
```

Três violações aparecem nesse trecho:

1. **Dois eventos diferentes com o mesmo vetor.** As duas `ELEICAO_INICIADA` têm
   `[1, 0, 0]`. Pela regra do vetor, são "o mesmo instante lógico", mas uma aconteceu
   35 segundos depois da outra.
2. **Causalidade invertida dentro da própria agência.** `TRANSFERENCIA_PUBLICADA
   [9, 9, 12]` aconteceu antes de `ELEICAO_INICIADA [1, 0, 0]`, no mesmo processo.
   Comparando os vetores, a eleição seria **anterior** à transferência
   (`[1,0,0] <= [9,9,12]`). O `mesclar_logs.py` ordenaria a eleição antes da
   transferência.
3. **Eventos causalmente ordenados que parecem concorrentes.** `[9, 9, 12]`
   (antes do restart) e `[4, 9, 24]` (depois) não são comparáveis: 9 > 4 numa
   posição e 12 < 24 em outra. O relógio diria que são concorrentes, quando um
   claramente veio antes do outro.

O log mostra também por que o problema "se corrige" sozinho depois de poucos
segundos: as outras agências guardam a posição 0 do vetor (o 10 que a agência 0
tinha antes), e a primeira mensagem recebida faz o `ao_receber` puxar o máximo de
volta (`[10, 17, 28]`). Mas isso depende de receber alguma mensagem, e os eventos
locais entre o restart e essa mensagem ficam com vetores errados. É justamente o
período de recuperação de uma falha, o que mais interessa investigar num log.

Isso também afeta o app do Sprint 3: o `/sincronizar` compara o `vetorConhecido`
com o vetor atual. Depois de um restart, o vetor da agência começa menor que o do
app. Isso dá 409, o que é seguro, mas pela razão errada. Em tese, o vetor poderia
até voltar a ficar igual ao que o app guardou e aplicar uma operação offline sem
detectar o conflito.

**Correção simples:** ao subir, retomar o vetor de onde parou, em vez de começar em
`[0,0,0]`. A forma mais barata usa o que já existe: ler a **última linha** do
`eventos-agencia-<id>.jsonl`, que fica no volume, e iniciar o relógio com o
`timestampVetorial` dela. Como todo evento que muda o vetor é registrado no log,
nenhum incremento se perde. Outra opção seria gravar o vetor no
`estado-agencia-<id>.json`, mas o `salvar()` só roda quando o estado muda, e
eventos do Bully avançam o vetor sem salvar. Ainda faltaria um cuidado: o evento é
registrado **depois** de o vetor avançar. Se a agência cair entre os dois, o último
incremento se perde, e o relógio repetiria um valor já enviado numa mensagem. Basta
iniciar um passo à frente: `vetor[id] = último[id] + 1`.

**P4 - O token interno é um segredo compartilhado: qualquer agência (ou quem o
descobrir) pode chamar qualquer rota interna de qualquer outra. Quais são os limites
dessa proteção? O que seria mais robusto (ex.: TLS mútuo, rede privada)?**

O token separa "quem conhece o segredo" de "quem não conhece", e só isso. Limites
na nossa implementação:

- **Não identifica quem chama.** As três agências usam o mesmo valor. A agência 0
  pode se passar pela 2 e anunciar `/bully/coordenador`, ou mandar um
  `/2pc/decidir` com COMMIT para uma transação que não coordena. Qualquer agência
  comprometida compromete todas.
- **Vazou uma vez, vale para sempre.** Não expira. Para trocar o token, é preciso
  reiniciar as três agências ao mesmo tempo (ele vem do `.env`).
- **Viaja em texto puro.** As chamadas entre agências são HTTP, sem TLS. Quem
  enxergar o tráfego da rede (outro container na mesma rede Docker, alguém na rede
  do laboratório) lê o cabeçalho `x-token-interno` e passa a ter acesso total.
- **Mensagens podem ser repetidas.** Sem carimbo de tempo nem número único, uma
  requisição capturada pode ser reenviada depois. A idempotência do 2PC reduz o
  estrago, mas não impede, por exemplo, reenviar um `/2pc/preparar` antigo.
- **Fica exposto em vários lugares.** Está no `.env`, nas variáveis de ambiente
  dos containers (`docker inspect` mostra) e na memória dos processos. Quem tiver
  acesso ao Docker da máquina tem o token.
- **As rotas internas ficam na mesma porta que as públicas.** O compose publica a
  4000 na máquina inteira, e as rotas `/2pc/*` respondem nela. O token é a **única**
  barreira entre a internet (ou a rede do laboratório) e as rotas que movimentam
  dinheiro.

O que seria mais robusto, em camadas:

1. **Rede privada para as rotas internas.** As agências se falam pela rede interna do
   Docker (`agencia-0`, `agencia-1`...). Bastaria servir as rotas internas numa
   segunda porta que **não** é publicada (sem `ports:` no compose), ou separar uma
   rede `interna`. Quem está fora da rede nem alcança essas rotas, com token ou sem.
2. **TLS mútuo (mTLS).** Cada agência recebe o próprio certificado, assinado por uma
   autoridade do banco, e as duas pontas apresentam certificado na conexão. Isso
   resolve três problemas de uma vez: cifra o tráfego (não dá para ler o token,
   porque nem existe token); **identifica** quem chama (a agência 2 sabe que quem
   chamou é a 0, pelo certificado, e pode recusar um `/bully/coordenador` em que a
   0 diz que a líder é a 2); e permite revogar o certificado de uma agência sem
   mexer nas outras.
3. **Requisições assinadas.** Um meio-termo sem TLS: cada agência com a própria
   chave, e cada requisição com assinatura (HMAC ou chave pública) sobre o corpo,
   um carimbo de tempo e um número único. Isso impede alteração e repetição e
   identifica o remetente.
4. **Segredos em um cofre** (secret manager, Docker secrets), com rotação periódica,
   em vez de variável de ambiente.

Para um trabalho com 3 agências na mesma máquina, o token é suficiente para mostrar
o conceito. Em produção, o mínimo seria **rede privada + mTLS**.

## [Sprint 4] Notas de implementação (Parte A)

- **Lock no estado durável:** a seção 11 avisa que, fora do Node, `preparar`,
  `decidir` e `salvar()` precisam de lock. Aqui o cuidado começa antes: as rotas
  `def` rodam numa pool de threads e o consumidor do RabbitMQ em outra, então todo
  trecho que muda contas faz a mudança **e** o `salvar()` dentro de
  `with estado.lock:` (um `RLock`, porque `salvar()` também pega a lock). Ordem
  das locks: sempre a do estado por fora e a do relógio por dentro. Nenhum trecho
  pega a do estado segurando a do relógio, então não há deadlock.
- **Rotas públicas mantidas:** o código do roteiro troca o modelo de conta
  (`titular`, id gerado pela agência) e omite o JWT. Mantive o contrato dos sprints
  anteriores (id escolhido pelo cliente, `nomeAluno`, JWT em todas as rotas
  públicas), para não quebrar o frontend, o app nem o `testar.sh`. As respostas
  ganharam `reservado` e `disponivel`, que o app e o frontend ignoram.
- **Saque sem saldo passou de 400 para 422,** como o roteiro espera no cenário 8.5.
  O app trata qualquer erro diferente de 409 como "operação recusada", então não
  quebra.
- **`/2pc/transacoes` já na Parte A:** o teste do token (passo 5 da seção 5.9) usa
  essa rota. Por enquanto ela devolve listas vazias; as Partes B e C as preenchem.
- **Correção do Bully (seção 6.4) aplicada junto:** ela depende do token interno (as
  mensagens do Bully passaram a levar o cabeçalho) e resolve a corrida de subida
  documentada no Sprint 3. Teste: um `/bully/coordenador` com `liderId: 1` enviado à
  agência 2 gerou `LIDER_MENOR_REJEITADO` e a 2 continuou líder.
- **Comparação do token com `hmac.compare_digest`:** leva o mesmo tempo acertando
  ou errando no primeiro caractere, então não dá para descobrir o segredo medindo o
  tempo de resposta.
- **Segredos:** `TOKEN_INTERNO` fica no `.env` da raiz (lido pelo compose e pelo
  `subir.sh`), e a `RABBITMQ_URL` continua em `agencia/.env`, injetada com
  `env_file`. O `.dockerignore` exclui os `.env`, para que nenhum segredo fique
  gravado nas camadas da imagem. Há um `.env.example` versionado como modelo.
- **Portas 4000-4002 em tudo:** `OFFSET` passou a 0, como o roteiro indica para
  containers. Os padrões do frontend (`App.tsx`, `api.ts`), do app (`config.dart`)
  e dos scripts `.sh` foram atualizados junto.
- **Logs no volume:** o `RegistroEventos` grava em `DATA_DIR`, então os
  `.jsonl` também sobrevivem ao restart. Foi isso que deixou a P3 observável. Para
  usar o `mesclar_logs.py` com os containers, copie os logs antes:
  `docker compose cp agencia-0:/dados/eventos-agencia-0.jsonl agencia/data/`.

## [Sprint 4] Parte B (seção 6.6)

**Execução de referência (seção 6.5).** Papel do coordenador feito à mão, chamando
as rotas internas da agência 0 com o token. Conta 0 começou com saldo 950:

| Chamada | Resposta | Conta 0 depois |
|---|---|---|
| `preparar teste-1` (DÉBITO 100) | `voto: SIM` | saldo 950, **reservado 100**, disponível 850 |
| o mesmo `preparar` de novo | `voto: SIM` | igual: reservado continua 100 |
| saque de 900 (rota pública) | `422 Saldo insuficiente.` | igual: o reservado não pode ser sacado |
| `decidir teste-1 COMMIT` | `200 ok` | saldo **850**, reservado 0 |
| o mesmo COMMIT de novo | `200 ok` | igual: aplicado uma vez só |
| `preparar teste-2` (DÉBITO 200) + `decidir ABORT` | `SIM`, depois `200 ok` | reservado 200 -> 0, saldo 850 inalterado |
| `decidir COMMIT` de uma transação que a agência não conhece | `409 Transacao desconhecida` | - |
| `decidir ABORT` de uma transação que a agência não conhece | `200 ok` | - |

Uma observação que só apareceu no teste manual: o `teste-3` (DÉBITO 10) foi
preparado indicando a agência 2 como coordenadora, que não conhece essa transação.
Em menos de 3 s a resolução de dúvida perguntou à 2, recebeu ABORT (transação
desconhecida, aborto presumido) e liberou a reserva sozinha. O COMMIT mandado à mão
depois disso foi recusado com 409:

```
[6, 9, 12]  2PC_VOTO_SIM                {'txId': 'teste-3', 'tipo': 'DEBITO', 'idConta': 0, 'valor': 10.0}
[8, 9, 12]  2PC_RESOLVIDA_POR_CONSULTA  {'txId': 'teste-3', 'decisao': 'ABORT', 'coordenador': 2}
[9, 9, 12]  2PC_ABORT_APLICADO          {'txId': 'teste-3', ..., 'novoSaldo': 850.0}
[11, 9, 12] 2PC_DECISAO_CONFLITANTE     {'txId': 'teste-3', 'decisao': 'COMMIT', 'estadoAtual': 'ABORTADO'}
```

Ou seja, para repetir a seção 6.5 à mão, `preparar` e `decidir` precisam ser
chamados com menos de 3 s de intervalo (ou com o `decidir` no mesmo comando).

**P1 - Por que o participante grava a promessa em disco antes de responder SIM?
Descreva o que poderia dar errado se gravasse depois.**

Porque o SIM é uma promessa da qual o coordenador vai depender: assim que recebe o
SIM das duas agências, ele decide COMMIT e grava essa decisão. A partir daí, o
participante **tem** que conseguir aplicar a operação, mesmo que caia e volte.

Se gravasse depois, a sequência "responde SIM, cai antes de gravar" seria possível:

1. o coordenador recebe SIM dos dois lados e decide COMMIT;
2. o participante volta sem nenhum registro da transação e **sem a reserva**;
3. a decisão chega (reentrega) e ele responde "transação desconhecida": não tem o
   que aplicar. O outro lado já aplicou a parte dele, então o resultado é um crédito
   sem débito (dinheiro criado do nada) ou um débito sem crédito, conforme quem
   perdeu a memória;
4. pior: entre a volta e a decisão, a conta aparece com o saldo todo "disponível", e
   um saque pode gastar o dinheiro que estava prometido. Quando o COMMIT chegar,
   não há mais saldo.

Na ordem certa, a queda logo depois de gravar é inofensiva. É exatamente o ponto
`participante-apos-votar`, testado com a agência 1 (transação `7928cb14`): ela
gravou o voto e caiu antes de responder. O coordenador contou o voto como NÃO
(timeout) e decidiu ABORT. Ao voltar, a agência 1 encontrou a participação
`PREPARADO` no disco, perguntou ao coordenador e aplicou o ABORT. Saldos
intactos.

**P2 - O que significa a operação ser idempotente aqui? Por que a rede torna isso
obrigatório, e não opcional?**

Idempotente significa que **receber a mesma mensagem N vezes tem o mesmo efeito que
receber uma vez**. No participante:

- `preparar` repetido devolve o voto que já foi dado, sem reservar de novo. A
  chave `txId:tipo` encontra a participação existente;
- `decidir` repetido não aplica nada, porque só mexe em participações ainda
  `PREPARADO`. Depois do primeiro COMMIT elas ficam `COMMITADO`.

No teste, o COMMIT duplicado do `teste-1` deixou o saldo em 850, e não em 750.

É obrigatório porque, numa rede, quem envia não consegue distinguir "a mensagem se
perdeu" de "a mensagem chegou e a resposta se perdeu". Nos dois casos ele só vê um
timeout, e a única reação segura é **mandar de novo**. O próprio coordenador faz
isso de propósito: a reentrega reenvia a decisão a cada 3 s para quem não
confirmou. No log da transação `7928cb14`, o coordenador mandou o ABORT para a
agência 1 três vezes (`2PC_DECISAO_ENVIADA` às 19:25:58, 19:25:59 e 19:26:02)
enquanto ela reiniciava. Se o `decidir` não fosse idempotente, cada reenvio de um
COMMIT debitaria a conta de novo.

**P3 - Por que o participante, depois de votar SIM, não pode decidir sozinho abortar
(por exemplo, por timeout), mesmo que o coordenador esteja demorando?**

Porque ele não sabe o que o coordenador já decidiu. "O coordenador está demorando"
pode significar duas coisas que, vistas do participante, são idênticas:

- o coordenador caiu **antes** de decidir (ABORT seria o certo); ou
- o coordenador decidiu **COMMIT**, gravou, e a outra agência já aplicou a parte
  dela. Só a mensagem para este participante se perdeu ou atrasou.

No segundo caso, abortar sozinho criaria exatamente a inconsistência que o 2PC
existe para evitar: crédito aplicado numa agência e débito desfeito na outra. Ao
votar SIM, o participante abriu mão do direito de decidir. A única fonte da verdade
passa a ser a decisão gravada no coordenador. Por isso a resolução de dúvida só
**pergunta** (`/2pc/status/{txId}`) e espera, e por isso o 2PC bloqueia (Parte D,
cenário 5).

**P4 - Por que o débito reserva o valor na fase 1 em vez de simplesmente debitar? O
que poderia acontecer com duas transferências simultâneas da mesma conta sem a
reserva?**

Debitar já na fase 1 tornaria o ABORT uma **compensação**: seria preciso devolver o
dinheiro, e no meio-tempo o débito já teria sido visível (consultas, extrato,
histórico). Isso é uma Saga, não 2PC. Com a reserva, a fase 1 não altera o saldo,
só trava parte dele. Um ABORT apenas destrava (`reservado -= valor`) e não deixa
rastro no saldo, e o COMMIT faz o débito de fato.

Sem reserva, duas transferências simultâneas da mesma conta poderiam gastar o mesmo
dinheiro duas vezes. Conta com 1000, duas transferências de 800 chegando ao mesmo
tempo:

1. a fase 1 da primeira confere: saldo 1000 >= 800, vota SIM;
2. a fase 1 da segunda confere: saldo **ainda** 1000 >= 800, vota SIM;
3. as duas recebem COMMIT, e o saldo termina em -600.

Com a reserva, a primeira deixa `disponivel = 200`, e a segunda vota NÃO (saldo
insuficiente). No teste, com 100 reservados, o saque de 900 foi recusado
(disponível 850). Em Python ainda há a lock: a verificação do disponível e a reserva
acontecem dentro de `with estado.lock:`, então duas threads não conseguem conferir o
mesmo disponível antes de alguma reservar.

## [Sprint 4] Parte C (seção 7.4)

**Execução de referência (seção 7.3).** Líder: agência 2. Contas antes: 0 = 850,
1 = 1100, 2 = 1000 e 3 = 500 (criada na agência 0 para o caso de mesma agência).
**Soma 3450.**

| Pedido (rota pública, com JWT) | Recebido por | Resultado | Efeito |
|---|---|---|---|
| 0 -> 1, 100 | agência 0 (não líder, encaminha) | `200 COMMIT` em 0,128 s | conta 0 = 750, conta 1 = 1200 |
| 0 -> 1, 99999 | agência 0 | `422 ABORT` "Saldo insuficiente." | nada |
| 0 -> 99, 50 | agência 0 | `422 ABORT` "Conta 99 nao encontrada nesta agencia." | nada: o débito **não** foi aplicado |
| 0 -> 3, 25 (mesma agência) | agência 1 (não líder) | `200 COMMIT` | conta 0 = 725, conta 3 = 525 |
| 2 -> 0, 40 | agência 2 (a própria líder) | `200 COMMIT` | conta 2 = 960, conta 0 = 765 |
| sem JWT | agência 2 | `401` | nada |

Depois: 765 + 1200 + 960 + 525 = **3450**. A soma não mudou e não ficou nada
reservado (`agencia/transacoes.py`).

Log da líder para a transferência `98e3c542` (0 -> 1, 100), com as duas fases:

```
agencia-2 [3, 9, 15]   2PC_INICIO            idOrigem 0, idDestino 1, valor 100
agencia-2 [3, 9, 16]   2PC_PREPARAR_ENVIADO  para 0: DEBITO conta 0
agencia-2 [3, 9, 17]   2PC_PREPARAR_ENVIADO  para 1: CREDITO conta 1
agencia-0 [14, 9, 16]  2PC_VOTO_SIM          DEBITO conta 0
agencia-1 [3, 13, 17]  2PC_VOTO_SIM          CREDITO conta 1
agencia-2 [15, 14, 20] 2PC_DECISAO_COMMIT    <- gravada em disco antes de enviar
agencia-2 [15, 14, 21] 2PC_DECISAO_ENVIADA   para 0
agencia-2 [15, 14, 22] 2PC_DECISAO_ENVIADA   para 1
agencia-1 [15, 16, 22] 2PC_COMMIT_APLICADO   CREDITO conta 1, novoSaldo 1200
agencia-0 [17, 14, 21] 2PC_COMMIT_APLICADO   DEBITO conta 0, novoSaldo 750
agencia-2 [18, 17, 25] 2PC_CONCLUIDA         COMMIT
```

O vetor da decisão (`[15, 14, 20]`) já incorpora as posições 0 e 1 dos dois votos
(14 e 13 <= 14): a decisão é causalmente posterior aos dois SIM. É o que se espera.

**Comparação com o Sprint 2 (destino inexistente).** No Sprint 2, a transferência
0 -> 99 debitava a conta 0 na hora, publicava o crédito e respondia 200. O
consumidor da agência 0 (99 % 3 = 0) não achava a conta 99 e mandava a mensagem
para a dead-letter queue. A mensagem não se perdia, mas o dinheiro saía da conta 0
e não chegava a lugar nenhum, até alguém tratar a DLQ à mão. Agora a agência 0 vota
NÃO para o crédito na conta 99 **antes** de qualquer débito, e o coordenador
aborta: o cliente recebe 422 com o motivo, e nada muda.

**P1 - O coordenador grava a decisão em disco antes de comunicá-la aos participantes.
Por quê? O que poderia acontecer se a ordem fosse inversa e ele caísse entre as duas
etapas?**

Porque a decisão só pode ser tomada **uma vez**. A partir do momento em que algum
participante a recebe, ela precisa ser a mesma para todos, mesmo que o coordenador
caia. Gravar antes garante que, ao voltar, ele encontra `DECIDIDA` com a decisão e
**reentrega a mesma**. É o que a reentrega periódica faz com as transações
`DECIDIDA` ainda não confirmadas.

Na ordem inversa: o coordenador envia COMMIT para a agência 0, que debita, e cai
antes de gravar e de enviar para a agência 1. Ao voltar, o disco mostra a transação
em `PREPARANDO`, e o `recuperar()` aplica o **aborto presumido**. A agência 1, em
dúvida, pergunta e recebe ABORT. Resultado: a agência 0 debitou (COMMIT) e a 1
liberou (ABORT), ou seja, dinheiro destruído. É o mesmo defeito do Sprint 2 (debita
de um lado e não credita do outro), agora causado por uma decisão contraditória.

**P2 - Explique por que o aborto presumido é seguro para transações que ficaram na
fase 1, mas não seria seguro presumir COMMIT para elas.**

Uma transação em `PREPARANDO` nunca teve decisão gravada. Como a decisão é gravada
**antes** de ser enviada (P1), nenhum participante pode ter recebido COMMIT. No pior
caso, alguns votaram SIM e reservaram. Abortar só libera essas reservas: ninguém
aplicou nada, então não há nada a desfazer e nenhum participante fica contrariado.

Presumir COMMIT não é seguro porque o coordenador **não sabe** como cada um votou.
Os votos só ficam no disco dele junto com a decisão, e a queda aconteceu antes. Pode
ter havido um NÃO, como saldo insuficiente ou a conta 99 inexistente, e aí não há o
que commitar: aplicar o crédito sem o débito criaria dinheiro. Pode também ter havido
um participante que nunca recebeu o `preparar` e não reservou nada. O COMMIT exige a
certeza de que **todos** prometeram. Na falta de informação, a única decisão
compatível com qualquer combinação de votos é ABORT.

**P3 - A mesma agência pode ser coordenadora e participante da mesma transação
(ex.: a líder é a agência 2 e a conta de destino está nela). Isso causa algum
problema para o protocolo? Como o código lida com isso?**

Não causa problema para o protocolo, porque os dois papéis ficam separados mesmo
dentro da mesma agência:

- **Dados separados:** o coordenador guarda em `estado.coordenacoes` e o
  participante em `estado.participacoes`, com estados próprios (a transação
  `89cb3cdc`, 2 -> 0, aparece na agência 2 como `[coordenador] CONCLUIDA COMMIT` e
  `[participante] DEBITO conta 2 COMMITADO`);
- **Mesma comunicação:** o coordenador não chama o participante local por
  atalho, e sim pela rota `/2pc/preparar` via HTTP, como faz com as outras. O
  código é um só, e os votos, as decisões e o relógio vetorial são registrados do
  mesmo jeito.

O que exigiu cuidado em Python foi a concorrência dessa chamada a si mesmo. O
`coordenar` é `async` e espera (`await`) a resposta do `/2pc/preparar` da própria
agência. Para isso o event loop precisa estar livre para atender a requisição. As
rotas `preparar`, `decidir` e `status` são `def` (rodam numa thread da pool), e o
coordenador nunca segura a lock do estado enquanto espera uma resposta. Se segurasse,
a thread do `preparar` ficaria esperando a mesma lock: deadlock.

Há uma consequência de disponibilidade: se essa agência cair, ela derruba os dois
papéis ao mesmo tempo. Na volta, o `recuperar()` roda antes de a agência aceitar
requisições. Então, quando a resolução de dúvida do próprio participante pergunta
"qual foi a decisão?" a si mesma, o coordenador já tem a resposta.

Um caso parecido é a **mesma agência participando duas vezes**: transferência entre
contas da mesma agência (0 -> 3, transação `97abe9fa`), ou destino inexistente
cuja partição cai na mesma agência (0 -> 99, porque 99 % 3 = 0). Por isso a chave da
participação é `txId:tipo`. Com só o `txId`, o voto do crédito sobrescreveria o do
débito.

**P4 - Compare com o Sprint 2 (debita e depois publica no RabbitMQ). Que garantia o
2PC dá e a abordagem anterior não dava? Que custo o 2PC introduz (latência,
disponibilidade)?**

**Garantia:** atomicidade entre agências. Ou débito e crédito acontecem, ou nenhum
dos dois, mesmo com quedas no meio. No Sprint 2, o "publicou" garantia a
**entrega** da mensagem, mas não que ela pudesse ser **aplicada**. Conta de
destino inexistente, ou estado perdido, terminava em débito sem crédito e na DLQ. E
uma queda entre debitar e publicar perdia o dinheiro de vez. O 2PC verifica os dois
lados antes de mexer em qualquer um.

**Custos:**

- **Latência:** um pedido virou várias trocas. Encaminhamento até a líder, um
  `preparar` para cada participante, cada um com `fsync`, a gravação da decisão,
  um `decidir` para cada participante, de novo com `fsync`. Na mesma máquina, a
  transferência 0 -> 1 levou 0,128 s. Entre máquinas de verdade, cada ida e volta
  pesa, e o pedido fica bloqueado até o fim da fase 2.
- **Disponibilidade:** é o custo maior. No Sprint 2, uma transferência para uma
  agência **fora do ar** dava certo: o crédito esperava na fila durável. Agora, se
  qualquer participante não responder em 2 s, a transferência é **abortada**, e sem
  líder não há transferência nenhuma (503). O 2PC troca disponibilidade por
  consistência.
- **Bloqueio:** se o coordenador cair depois dos votos SIM, o dinheiro reservado
  fica preso até ele voltar (Parte D, cenário 5).
- **Vazão:** toda transferência passa pela líder, e as reservas tiram dinheiro de
  circulação enquanto a transação está aberta.

## [Sprint 4] Parte E (seção 9.3)

**Script:** `agencia/transacoes.py`, a adaptação do `transacoes.js` do roteiro.
Usa só a biblioteca padrão do Python (`python3 agencia/transacoes.py`, sem o
`.venv`) e lê o `TOKEN_INTERNO` do terminal ou do `.env` da raiz. Além das
transações, mostra as contas de cada agência e confere o **invariante da Parte D**:
a soma dos saldos, o total reservado e quantas participações estão em dúvida. Para
isso, a rota `/2pc/transacoes` também devolve as contas (saldo e reservado). A opção
`--ultimas N` limita a lista às N transações mais recentes de cada agência.

**Depois de uma transferência bem-sucedida (9.2, item 1)** (trecho):

```
=== Agencia 0 (http://127.0.0.1:4000) ===
  [participante] 97abe9fa  CREDITO conta 3 valor 25.0  estado=COMMITADO
  [participante] 89cb3cdc  CREDITO conta 0 valor 40.0  estado=COMMITADO
  contas -> 0: 765, 3: 525  |  vetor [8, 2, 8]

=== Agencia 2 (http://127.0.0.1:4002) ===
  [coordenador]  97abe9fa  conta 0 -> 3 valor 25.0  estado=CONCLUIDA  decisao=COMMIT
  [coordenador]  89cb3cdc  conta 2 -> 0 valor 40.0  estado=CONCLUIDA  decisao=COMMIT
  [participante] 89cb3cdc  DEBITO  conta 2 valor 40.0  estado=COMMITADO
  contas -> 2: 960  |  vetor [0, 2, 9]

=== Invariante ===
  soma dos saldos: 3450
  total reservado: 0  |  participacoes em duvida (PREPARADO): 0
```

Só a agência 2 (a líder) aparece como `[coordenador]`, com estado `CONCLUIDA`. As
agências das contas aparecem como `[participante]`, com `COMMITADO` ou
`ABORTADO`. A agência 2 aparece nos dois papéis quando uma das contas é dela. Uma
transferência de mesma agência gera duas linhas de participante na mesma agência
(débito e crédito).

**P1 - O estado das transações só cresce: nada é removido. Num sistema real, isso é
um problema? Que política de limpeza (e que cuidado com o aborto presumido) você
proporia?**

É um problema. O estado inteiro é regravado a cada `salvar()`, então cada
operação fica mais lenta conforme o histórico cresce. Tudo isso também fica na
memória e volta inteiro na resposta de `/2pc/transacoes`. Com milhões de
transferências, cada depósito reescreveria um arquivo enorme.

Política proposta:

- **Coordenador:** apagar só transações `CONCLUIDA`, ou seja, as que **todos** os
  participantes confirmaram. Uma `DECIDIDA` ainda não confirmada não pode sair do
  estado: é ela que sustenta a reentrega. E aqui está o cuidado com o aborto
  presumido. Se o coordenador apagasse uma COMMIT antes de todos confirmarem, um
  participante em dúvida perguntaria e o `status_de` responderia
  "desconhecida = ABORT". Esse participante abortaria uma transação que os outros
  commitaram. **Esquecer uma transação equivale a decidir ABORT**, então só se
  esquece o que todos já sabem como terminou. As ABORT têm uma vantagem: podem até
  ser apagadas antes da confirmação, porque a resposta para "desconhecida" é a
  mesma.
- **Participante:** apagar `COMMITADO` e `ABORTADO` depois de um prazo (por exemplo,
  dias), não logo após o fim. O registro é o que torna o `preparar` idempotente. Se
  um `preparar` atrasado chegasse depois da limpeza, seria tratado como transação
  nova e reservaria o dinheiro de novo. O prazo precisa ser maior que o tempo máximo
  que uma mensagem pode ficar circulando e sendo reenviada. Uma alternativa é
  guardar só o `txId` e o estado final (uma "lápide"), muito menor que o registro
  completo.
- **Histórico:** o que sai do estado vai para um arquivo de arquivamento ou banco,
  para auditoria. O `eventos-*.jsonl` já registra cada passo.

**P2 - Os logs de eventos usam o relógio vetorial do Sprint 2. Em que situação o
vetor ajuda a entender uma falha do 2PC que o horário de parede não ajudaria?**

Quando é preciso saber **se o coordenador decidiu sabendo de um voto**, e não só
qual veio primeiro no relógio. No teste de queda do participante (transação
`7928cb14`, `participante-apos-votar` na agência 1):

```
19:25:58.333 agencia-1 [52, 26, 83] 2PC_VOTO_SIM       CREDITO conta 1   <- e caiu
19:25:58.352 agencia-2 [56, 23, 85] 2PC_VOTO_TIMEOUT   agencia 1
19:25:58.376 agencia-2 [56, 23, 86] 2PC_DECISAO_ABORT
```

Pelo horário de parede, o voto SIM (`.333`) veio **antes** da decisão ABORT
(`.376`). Lendo assim, parece que o coordenador recebeu o SIM e abortou mesmo
assim, o que seria um bug grave. O vetor desfaz o engano: a decisão tem `23` na
posição da agência 1, e o voto tem `26`. A decisão **não** é causalmente posterior
ao voto (`26 > 23`), então os dois eventos são **concorrentes**. O coordenador
decidiu sem ter recebido aquele voto, que de fato nunca chegou, porque a agência 1
caiu antes de responder. É o comportamento correto (timeout = NÃO). O horário só
diz "antes/depois"; o vetor diz "um soube do outro ou não".

O horário de parede também engana de outra forma. Os containers compartilham o
relógio desta máquina, mas em máquinas diferentes uma diferença de alguns
milissegundos entre os relógios inverteria a ordem desses eventos. O vetor não
depende de relógio físico.

O mesmo log mostra a limitação da P3 da Parte A: depois do restart, a agência 1
registrou `2PC_RESOLVIDA_POR_CONSULTA` com `[0, 3, 0]`, porque o vetor voltou ao
zero e perdeu a ligação causal com o próprio voto.

## [Sprint 4] Notas de implementação (Partes B, C e E)

- **Arquivos:** `services/falhas.py`, `services/participante.py`,
  `services/coordenador.py`, `models/protocolo.py`, rotas em
  `controllers/protocolo.py` (`/2pc/preparar`, `/2pc/decidir`,
  `/2pc/status/{txId}`, `/2pc/coordenar` e `/2pc/transacoes`, todas com token) e o
  novo `controllers/transferencias.py`.
- **Concorrência:** o participante roda nas threads da pool (rotas `def`) e faz
  toda leitura e alteração de contas e participações, e o `salvar()`, dentro de
  `estado.lock`. O coordenador roda no event loop e só pega a lock em trechos curtos,
  **sem `await` dentro**, para nunca segurá-la enquanto espera outra agência. A
  resolução de dúvida chama o `decidir` com `asyncio.to_thread`, para o `fsync` não
  travar o event loop.
- **Queda injetada com `os._exit(1)`:** `sys.exit` só levanta `SystemExit`, que o
  FastAPI transformaria num erro 500 com a agência ainda de pé. `os._exit` encerra o
  processo na hora, sem `finally`, como uma queda real. O código 1 aciona o
  `restart: on-failure`. Testado com `participante-apos-votar` na agência 1
  (`RestartCount=1` e resolução por consulta).
- **Resposta compatível com o app e o frontend:** além de `txId`, `resultado`,
  `motivos` e `pendentesDeConfirmacao`, a resposta traz `mensagem` (COMMIT) ou
  `erro` (ABORT), os campos que os dois já exibem. O app mostra o motivo do ABORT
  sem nenhuma mudança.
- **Decisão conflitante recusada:** um COMMIT para uma participação já `ABORTADO`
  (ou o contrário) não acontece no protocolo, mas aparece em teste manual. Responde
  409 e registra `2PC_DECISAO_CONFLITANTE`, em vez de devolver "ok" sem aplicar nada.
- **Eventos com `idConta`:** os eventos do participante levam `idConta`, então o
  `/contas/{id}/historico` (o extra do Sprint 1) continua mostrando as transferências.
- **RabbitMQ:** as transferências não publicam mais no broker. O 2PC substitui o
  fluxo do Sprint 2, como o roteiro faz ao trocar o controller. O consumidor e a
  dead-letter queue continuam ativos (`[RabbitMQ] agencia N consumindo
  fila-agencia-N`), então créditos que ainda estejam na fila são aplicados.
