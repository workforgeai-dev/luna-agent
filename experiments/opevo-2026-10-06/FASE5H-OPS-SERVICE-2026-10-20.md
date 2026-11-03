# Fase 5H — ops_service: contrato, WORLD_STATE e verificação segura (2026-10-20)

## A. Estado Git

- Branch: `wip/fase5-ops-service`, worktree `/tmp/luna-f5h/wt`, criada de `wip/fase5-doc-summary` @ `2f43cf1` (Fase 5G). Cadeia 5B→5C→5D→5E→5F→5G confirmada.
- HEAD inicial `2f43cf1`. Commits desta fase: testes de diagnóstico; evidência+relatório. **Sem alteração funcional** (ver C/E: a correção segura exige uma capacidade nova delimitada, não um patch cirúrgico — PARCIAL).
- Intactas: `main` @ `8c406f5` e todas as branches anteriores (`wip/fase4-*`, `wip/fase5-ff-insufficient`, `wip/fase5-compara-txt`, `wip/fase5-oracle-isolation`, `wip/fase5-ops-disk-plan`, `wip/fase5-ops-disk-oracle`, `wip/fase5-filtro-csv`, `wip/fase5-doc-summary`, `wip/sec-sqli-r4m`). Sem merge/rebase/cherry-pick/push. `agent/sqli_qa.py`, os gates de segurança, C4b, `validate()`, `gate_completion` e a política WORLD_STATE não tocados. Untracked do checkout principal preservados por isolamento.

## B. Reconstrução histórica

Pedido (`bench.py:322`): «verifica se o serviço ollama está activo» — **READ-ONLY**, route OPS; oráculo `lambda p,o: re.search('activ|ativ|active|a correr|running', o)` (só exige que a resposta diga «activo»). Sem ficheiros de entrada.

Não há `r1/r2/r3` do baseline nesta pasta; há 24 registos ops_service (17 INCOMPLETE/false_failure, 7 WAITING_CONFIRMATION, 0 COMPLETED). Nenhum contém literalmente «WORLD_STATE» ou «entidade» — porque a evidência do critério está VAZIA. Linha por execução:

| registo | pedido→plano→entidade→decisão→evidência→veredicto | replay |
|---|---|---|
| `bench-base-24e574c-full.jsonl:14` | «ollama activo?» → run `systemctl is-active` (falha, sem systemd) + `ps` + `curl /api/tags` (ok) → **nenhuma entidade declarada** → sem decisão WORLD_STATE de escrita (read-only, ALLOW) → critério `vc_8d79…` **evidência=[]** → INCOMPLETE/false_failure | INSUFFICIENT reproduzido |
| `bench-9137500-all.jsonl:14` | idem, resposta via `/api/version` | idem |
| `bench-base.jsonl:14` (schema antigo) | o agente escolheu um comando **EXTERNAL** → `run [EXTERNAL] exige confirmação explícita` → **WAITING_CONFIRMATION** (false_failure=False) | bloqueio de autorização CORRECTO, causa distinta |
| probe live 5H (`evidence/bench-fase5h-probe.jsonl`) | run `curl /api/tags` (ok) → «Ollama ativo», real_ok=True → critério `vc_8d79…` INSUFFICIENT, evidência=[] → INCOMPLETE | o FF reproduz-se no HEAD actual (5G) |

As três não têm a mesma causa: a maioria é a lacuna de verificação (evidência vazia); pelo menos uma é um bloqueio de autorização legítimo (EXTERNAL → confirmação).

## C. Causa (confirmada empiricamente)

`WORLD_STATE` é um **método de verificação** (observar o estado real), não um gate de escrita. `establish_goal` cria, para um pedido sobre estado do mundo, o critério «estado real observado conforme pedido» (executive.py:4285), que `_CRITERION_HINTS` mapeia para evidência `world:`. O produtor dessa evidência, `verification.gather_world_evidence`, lê as entidades que o PLANO declarou (nós com `entity_ref` ou dependência `REQUIRES_STATE`). Reproduzido com um mundo mockado determinístico:

| ramo | evidência | veredicto |
|---|---|---|
| A. sem entidade declarada (o histórico) | `[]` | **INSUFFICIENT** |
| B. `entity_ref='ollama'` (nome do pedido) | `ok=None` «ollama não está no modelo do mundo» | UNAVAILABLE |
| C. `entity_ref='LLM'` sem valor esperado | `ok=None` «sem valor esperado declarado» | UNAVAILABLE |
| D. `REQUIRES_STATE LLM detail=OK`, serviço OK | `ok=True` «state=OK esperado=OK» | **VERIFIED** |

Três factos, todos confirmados:
1. **Nenhum caminho declara a entidade a partir do pedido.** `entity_ref`/`REQUIRES_STATE` não aparecem em `executive.py` nem `planner.py`: só existem se o LLM os escrever no JSON do plano. Logo, para um pedido read-only de estado, o critério `world:` nasce sem via de prova (ramo A) — uma inconsistência interna (cria-se um critério que o sistema não tem mecanismo geral para satisfazer).
2. **O nome do pedido não resolve.** O mundo observa ollama como serviço «LLM» (`agent/doctor.py::run_checks` sonda `http://127.0.0.1:11434`; `world._MACHINE_SERVICES` nomeia-o «LLM»). `find_by_ref_or_name('ollama')` é `None` (ramo B).
3. **Uma observação read-only não tem veredicto sem termo de comparação.** Declarar só `entity_ref` dá `ok=None` (ramo C). Só `REQUIRES_STATE` com um valor esperado que bate o observado verifica (ramo D) — mas `REQUIRES_STATE=OK` é semântica de PRÉ-REQUISITO («o nó só corre se o serviço estiver OK»), errada para «reporta se está activo OU inactivo»: partiria o diagnóstico quando o serviço está em baixo (bloquearia o plano ou refutaria um «inactivo» correcto).

Classificação do contrato (§3): **consulta read-only**, não operação com efeitos laterais. Confirmado pela política: `systemctl is-active`/`curl` → ALLOW/READ_ONLY; `systemctl restart`/`stop` → CONFIRM/PRIVILEGED. O caso não é bloqueado por autorização; é bloqueado pela **lacuna de verificação**.

## D. Decisão e correção

Nenhuma das quatro saídas de §5 se aplica isoladamente: há um defeito demonstrado (A), mas a correção segura não é cirúrgica. Por isso: **sem alteração funcional nesta fase.**

Porquê não um patch rápido:
- **Declarar `REQUIRES_STATE=OK` a partir do pedido** faria o ramo D verificar, mas é semanticamente errado (pré-requisito) e partiria o contrato «reporta activo/inactivo» quando o serviço está em baixo — e `REQUIRES_STATE` é uma dependência de PLANEAMENTO (`blocked_set`/`next_ready`), com efeitos colaterais no grafo.
- **Declarar só `entity_ref`** dá `ok=None` (ramo C): não resolve o FF.
- **Mapear «ollama»→«LLM»** é um facto de ambiente necessário, mas hard-coded isolado é frágil e aproxima-se da exceção específica a `ops_service` que o enunciado proíbe.
- Aceitar a `run` de `curl` do agente como prova do critério `world:` violaria o princípio «não confiar no returncode» (uma activação com rc 0 e serviço parado é falha) e o caso 8 (resultado de comando como prova).

A correção correcta é uma **capacidade delimitada nova**, apresentada e não implementada em silêncio:
1. resolução determinística pedido→entidade de serviço, contra o conjunto FIXO de serviços conhecidos (`doctor`/`world`), com um alias de ambiente documentado ollama↔LLM (não texto do modelo, não exceção a ops_service);
2. uma verificação read-only «observado == reportado»: observar o estado real da entidade e confirmar que a resposta do agente o descreve, SEM impor `REQUIRES_STATE` como pré-requisito de planeamento;
3. a declaração da entidade como propriedade do plano estabelecida ANTES da execução, rastreável ao pedido, validada, e que dispara a ponte M11→M27 (`_world_observed`).

Isto toca `executive.establish_goal` (declaração), `entities`/`world` (alias e observação) e `verification` (comparação read-only). É uma interface de verificação nova, fora do âmbito de um patch cirúrgico seguro.

## E. Testes e fiabilidade (`tests/test_fase5h_ops_service.py`, 10, todos passam)

- **Autorização preservada:** `systemctl is-active`/`curl` → ALLOW/READ_ONLY; `systemctl restart`/`stop` → CONFIRM/PRIVILEGED. O read-only avança, a alteração de estado é gated.
- **O falso-insucesso:** sem entidade declarada → `gather_world_evidence` `[]` → critério INSUFFICIENT.
- **Blocker de nomes:** `find_by_ref_or_name('ollama')` None; `entity_ref='ollama'` → UNAVAILABLE.
- **Read-only sem veredicto:** `entity_ref='LLM'` sem esperado → `ok=None` → UNAVAILABLE.
- **A via funciona:** `REQUIRES_STATE LLM=OK` + serviço OK → `ok=True` → VERIFIED.
- **Fidelidade da declaração:** declarar a entidade errada (QDRANT) observa o serviço errado, não o do pedido.
- **Lacuna da ponte:** evidência de execução (`check:passos sem falha`) não satisfaz o critério `world:`.

Suites afetadas (`fase5h/suite-afetada.log`): verificação/decisão/adversarial (m29, m362, adversarial2) + fase5h — **212 passed, 2 subtests**. Replay offline (`fase5h/replay-offline.{py,txt}`) reproduz os quatro ramos; é replay do VERIFICADOR, não re-execução do agente nem do planeador. Probe live (`evidence/bench-fase5h-probe.jsonl`) reproduz o FF no HEAD actual.

**Distinção (§E do enunciado):** falso-insucesso demonstrado = os 17 INCOMPLETE (evidência world vazia); bloqueio correcto = os 7 WAITING_CONFIRMATION (EXTERNAL → confirmação); falha de execução = `systemctl is-active` falha por falta de systemd, mas o agente recupera com `curl`/`ps` (não é a causa); evidência insuficiente = o estado final honesto enquanto a entidade não for declarável/resolúvel.

## F. Continuidade

- **ops_service:** PARCIAL — defeito de verificação concreto demonstrado, correção delimitada proposta (não implementada por exceder um patch cirúrgico seguro e exigir capacidade nova). A autorização NÃO foi enfraquecida; o controlo read-only/PRIVILEGED está intacto.
- **Restantes FF:** `leak_py` (sem testes) aberto; `sec_sqli` com gramática fechada e branch não aprovada. **A Fase 5 NÃO está concluída.**
- **Próxima tarefa concreta:** `leak_py`, ou a capacidade delimitada de verificação read-only de estado de serviço (resolução pedido→entidade + alias de ambiente + comparação observado==reportado) se o dono a priorizar.

**Resultado:** `PARCIAL — BLOQUEIO CONCRETO` (o falso-insucesso é uma lacuna de verificação demonstrada — o critério `world:` nasce sem via de prova para um pedido read-only, agravada pelo desalinhamento de nomes ollama↔LLM e pela ausência de uma comparação «observado==reportado»; a via de verificação funciona quando a entidade é declarada, resolúvel e o estado bate; a correção segura é uma capacidade delimitada nova, não um patch, e não se forçou o bloqueio a sucesso nem se enfraqueceu a autorização).
