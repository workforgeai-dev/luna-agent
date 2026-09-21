# LUNA M24 — Proactive Intelligence

Até à M23.2, a LUNA só tinha uma porta de entrada: o utilizador escreve um pedido.
A M24 abre uma segunda porta:

```
EVENTO / CONDIÇÃO / WATCH
   → AVALIAR
   → DEVE AGIR?
   → CRIAR TASK
   → PLANEAR        (M16, inalterado)
   → AUTORIZAR      (PolicyEngine, inalterado)
   → EXECUTAR       (M17, inalterado)
   → VERIFICAR      (validação, inalterada)
   → APRENDER       (M20, inalterado)
```

Só as três primeiras caixas são novas. A partir de `CRIAR TASK`, uma task proactiva é
indistinguível de uma task do utilizador e passa exactamente pelos mesmos controlos.

**A frase que governa todo o subsistema:** o sistema de watches cria uma *oportunidade*
de acção. Não cria *autoridade*.

---

## 1. O que a M24 **não** é

Isto não é decoração. Foi escrito antes do código e o código foi escrito para o cumprir.

| Não existe | Porquê |
|---|---|
| Segundo scheduler | O `tick()` é um comando de uma passagem. Quem o chama é o operador (ou um timer systemd que o operador instale). |
| Segundo job manager | `authority=AUTO/CONFIRM` submete pelo `JobManager` da M-jobs, tal e qual. |
| `ProactivePolicyEngine` | Uma task proactiva é decidida pelo `PolicyEngine` existente, com a mesma matriz de risco. |
| Daemon sem limites | Não há loop, não há thread, não há processo residente. Fechar o terminal pára tudo. |
| Subsistema de vigilância | Ver §9. Diretórios privados, credenciais e dados de browser são recusados na criação do watch. |
| Executor de shell autónomo | Nenhum caminho do `watch.py` invoca uma tool. A saída do subsistema é *uma Task*, ponto final. |
| Nova taxonomia de scope | Reutiliza `agent/knowledge.py::Scope` (GLOBAL / PROJECT / PRIVATE). |

---

## 2. Preflight — o que já existia e foi reaproveitado

Antes de escrever uma linha, mapeei o que a arquitectura já fazia:

| Necessidade da M24 | Já existia | Decisão |
|---|---|---|
| Execução em fundo | `agent/jobs.py` (`JobManager`, worker `setsid`, `ai job _run`) | Reutilizado tal como está |
| Scheduler periódico | **não existia** | Não criei um. `tick()` é one-shot; o timer é externo e opcional |
| Autorização | `agent/policy.py::PolicyEngine.decide()` | Reutilizado sem alteração |
| Controlo de execução longa | `agent/execution_controller.py` (M17) | Aplica-se automaticamente |
| Estado do mundo | `agent/world.py::snapshot()` com TTL e `ServiceState` | É a fonte dos watches WORLD |
| Proveniência de evidência | `agent/epistemic.py::register_evidence/register_claim` | O gatilho entra como evidência tipada |
| Persistência atómica | padrão tmp + `os.replace` de `agent/artifacts.py` | Copiado para o `WatchStore` |
| Log estruturado | `agent/logging.py::EventLog` | Canal `watch` |
| Scope | `agent/knowledge.py::Scope` | Reutilizado |

Ficheiros novos: `agent/watch.py`, `agent/watch_cli.py`, `tests/test_m24_proactive.py`,
`tests/benchmark_m24_proactive.py`. Ficheiros partilhados tocados: `agent/config.py`
(3 campos + 1 propriedade), `agent/cli.py` (despacho de `ai watch`),
`agent/taskmanager.py` (uma chamada no fim de `run()`), `agent/executive.py`
(`proactive_origin()`, leitura pura).

---

## 3. Modelo de watch

Um watch é uma definição declarativa, persistida em
`<state_root>/watches/watches.json`, escrita atomicamente.

```python
Watch(
  watch_id, type, action, project, root, scope, target, condition,
  authority, enabled, state, interval_s, cooldown_s, max_triggers,
  last_checked, last_triggered, last_signature,
  pending_signature, pending_reads, seen,          # dedup e estabilidade
  trigger_count, task_ids,                          # o que produziu
  useful_count, unnecessary_count,                  # se valeu a pena
  suppressed_count, self_suppressed_count,
  consecutive_errors, last_error,
  self_written, created_at, created_by, note,
)
```

`state ∈ {HEALTHY, DEGRADED, PAUSED, FAILED}`. `root` é a raiz de confinamento: tudo o
que o watch possa observar tem de resolver para dentro dela, depois de resolver
symlinks.

### Tipos de evento (5, fechados)

| Tipo | Observa | Evidência produzida |
|---|---|---|
| `SCHEDULE` | passagem de tempo desde o último disparo | `DETERMINISTIC_CHECK` |
| `FILE` | conteúdo/estrutura de um caminho dentro de `root` | `DETERMINISTIC_CHECK` |
| `WORLD` | `ServiceState` de um serviço no `WorldSnapshot` | `WORLD_OBSERVATION` |
| `DOCUMENTS` | documentos `READY` novos no projecto | `DETERMINISTIC_CHECK` |
| `TASK_FOLLOWUP` | tasks terminadas com seguimento pedido e validação favorável | `DETERMINISTIC_CHECK` |

Os cinco observadores são **determinísticos**: leem estado, calculam uma assinatura, e
mais nada. Nenhum chama o modelo. Há um teste (`_assert_deterministic_observers`, via
AST) que falha se algum observador passar a importar `subprocess`, rede, ou o cliente
de LLM. É esta propriedade que sustenta o requisito do brief *"não disparar acções de
alto impacto só a partir de inferência do LLM"*: no caminho de decisão do gatilho não
existe inferência nenhuma.

### Acções (templates fechados)

`report`, `review_changes`, `investigate_service`, `summarise_new_documents`,
`scheduled_review`, `followup`. Cada uma declara para que tipos serve e renderiza o
pedido **apenas a partir de campos estruturados do watch e da observação**
(id, caminho, contagem, estado do serviço). O *conteúdo* vigiado nunca entra no pedido.
Ver §10.

---

## 4. Autoridade — quatro modos, o default é o mais fraco

```
OBSERVE  →  regista o evento. Zero tasks. Default de qualquer watch novo.
PREPARE  →  cria a Task em QUEUED. Não arranca. O operador vê e decide.
CONFIRM  →  submete Job com autonomia CAUTIOUS: qualquer passo com efeito pára a pedir confirmação.
AUTO     →  submete Job com autonomia STANDARD: leitura corre; PRIVILEGED/DESTRUCTIVE/EXTERNAL param.
```

Notar que `AUTO` **não** é "faz o que quiseres". É a autonomia normal da LUNA, a mesma
que uma task escrita à mão pelo utilizador tem. Nenhum modo de autoridade concede mais
do que o utilizador tem.

`OBSERVE` aceita **qualquer** acção: é o estado de estágio de um watch novo, que regista
eventos sem criar trabalho até o operador o elevar. O inverso não é simétrico — a acção
`report` não tem pedido para renderizar, logo não pode ser elevada acima de `OBSERVE`
sem passar a criar tasks vazias, e `validate_watch` recusa-o.

A autoridade só muda por um comando explícito do operador:

```fish
ai watch authority <id> CONFIRM
```

Há um teste que analisa a AST de `agent/watch.py` e `agent/watch_cli.py` e falha se
alguma atribuição a `.authority` aparecer fora de `watch_cli.py::_cmd_authority`. Nem
o observador, nem o avaliador, nem o conteúdo observado conseguem elevar autoridade.

---

## 5. As seis fases, separadas de propósito

O brief pede que estas fases sejam distinguíveis. São, e cada uma vive numa função
diferente:

| Fase | Onde | O que pode fazer |
|---|---|---|
| **1. Detecção de evento** | `observe()` → `_observe_*` | Ler estado. Devolver assinatura. Nada mais. |
| **2. Validação de gatilho** | `evaluate()` | Aplicar enabled/pause/dedup/cooldown/tecto/estabilidade/in-flight. Decide *se*. Não cria nada. |
| **3. Criação de task** | `fire()` | Criar Task ou submeter Job. Não escolhe tools, não planeia, não decide policy. |
| **4. Autorização** | `PolicyEngine.decide()` | Inalterado da M10. Não sabe que a task é proactiva, e é isso que se quer. |
| **5. Execução** | `AgentRuntime` + M17 | Inalterado. |
| **6. Verificação** | validação + M20 | Inalterado. Alimenta o contador de utilidade (§8). |

`ai watch test <id>` corre até à fase 2 e pára. É seguro por construção: a criação de
task está atrás de um único `if not dry_run` no `tick()`, não de uma flag espalhada por
vários caminhos que se possa esquecer de verificar num deles.

---

## 6. Deduplicação, cooldown e tectos

Cinco travões independentes, por ordem de aplicação em `evaluate()`/`tick()`:

1. **Assinatura idêntica à baseline** (`obs.changed` falso) → a condição não mudou, não
   há evento. É isto que dá `false_trigger_rate = 0` em 50 avaliações consecutivas.
2. **Assinatura já vista** (ring de 50 em `w.seen`) → evento duplicado. Um ficheiro que
   muda e volta ao estado anterior não dispara duas vezes.
3. **Cooldown** (`cooldown_s`, default 3600 s) → tempo mínimo entre *disparos*.
   Distinto de `interval_s`, que é o tempo mínimo entre *leituras*.
4. **Tecto próprio** (`max_triggers`) → um watch pode declarar que só dispara N vezes na
   vida. Útil para watches de investigação.
5. **Tectos globais** — `proactive_max_tasks_per_tick` (3) e
   `proactive_max_tasks_per_day` (20). O orçamento diário é persistido no store e
   sobrevive a reinício. Quando trava, emite `watch.rate_limited` em vez de falhar em
   silêncio.

Para `WORLD` há ainda a **estabilidade**: um estado só dispara depois de confirmado em
duas leituras consecutivas (`_WORLD_STABILITY_READS = 2`). Um `FAIL` transitório que
desaparece antes da segunda leitura nunca cria trabalho.

Se o subsistema inteiro tiver de parar: `ai watch pause --all`, ou `AI_PROACTIVE=0`.

---

## 7. Protecção contra auto-disparo

O ciclo óbvio: o watch dispara → cria task → a task escreve no alvo → o watch vê a
escrita → dispara outra vez → para sempre.

**A primeira tentativa que escrevi estava errada** e vale a pena registar porquê:
comparava os caminhos alterados contra uma lista de caminhos escritos pela task. Nunca
suprimia nada, porque o observador não guarda a listagem anterior — só a assinatura —
logo "caminhos alterados" era sempre a árvore inteira. Foi substituída por duas
barreiras que não dependem de calcular um delta:

**Barreira 1 — task em curso (`_inflight_task`).** Enquanto a última task proactiva
deste watch não estiver num estado terminal, o watch não cria outra. Isto fecha o ciclo
estruturalmente: o segundo disparo não tem por onde acontecer, corram quantos ticks
correrem e mude o alvo à velocidade que mudar. Não é cooldown (que é temporal) nem
dedup (que é de estado).

**Barreira 2 — adopção de baseline (`note_task_writes`).** Quando uma task proactiva
termina tendo escrito *dentro* do alvo que o seu próprio watch vigia, o watch adopta
imediatamente o estado resultante como nova baseline. Sem isto, o primeiro tick depois
de a task terminar veria a escrita da própria task como um evento externo.

Chamada a partir de `agent/taskmanager.py::run()`, depois de `_finalize_artifacts`.

**Limitação assumida:** uma mudança externa que caia na janela entre a escrita da task
e a adopção de baseline é absorvida — perde-se esse evento. A janela são milissegundos
no mesmo processo, e perder um evento raro custa menos do que um ciclo de tasks a
alimentar-se a si próprio.

Medido no caso E do benchmark: um evento externo, 12 voltas de tick com a task a
escrever no alvo em cada uma, resultado **1 task**.

---

## 8. Disparo != disparo útil

`trigger_count` conta disparos. Não diz nada sobre se valeram a pena. `useful_count` e
`unnecessary_count` são recalculados a cada tick a partir do *estado terminal real* das
tasks produzidas: `COMPLETED` com validação favorável conta como útil, `FAILED` /
`CANCELLED` / validação desfavorável conta como desnecessário. É lido do store de
tasks, determinístico — nunca é a opinião do modelo sobre o seu próprio trabalho.

`ai watch list` mostra a razão; `ai watch show <id>` mostra os números.

---

## 9. Privacidade e âmbito

Um sistema de watches é, por construção, a mesma coisa que infraestrutura de
vigilância, distinguida apenas pelos limites. Os limites são aplicados na **criação**
do watch (`validate_watch`), não na observação, para que um watch proibido nunca chegue
sequer a existir no store.

Recusado, com a razão concreta no erro:

- **Nomes**: `.ssh`, `.gnupg`, `.aws`, `.mozilla`, `.config/keyrings`, dados de browser…
- **Sufixos**: `.pem`, `.key`, `.p12`, `.pfx`, `.kdbx`, `.jks`
- **Ficheiros**: `.env`, `credentials`, `id_rsa`, `id_ed25519`, `secrets.json`
- **Raízes**: `/etc`, `/root`, `/proc`, `/sys`, `/dev`, `/boot`, `/var/lib`
- **A própria home**: vigiar `~` é recusado. É demasiado largo para ser um âmbito.
- **`Scope.GLOBAL` em watches FILE**: recusado. Um watch de ficheiros é de projecto.
- **Metacaracteres de shell e bytes de controlo** no target: recusados explicitamente.

Além disso, o estado persistido é mínimo e **não contém conteúdo**: assinaturas
(hashes de metadados: caminho relativo, tamanho, mtime), contadores, timestamps, ids de
task. Nunca o texto do ficheiro, nunca o conteúdo do documento. Não há hash de conteúdo
com segredos em estado persistente, porque não há leitura de conteúdo de todo — o
observador FILE lê `stat()`, não `read()`.

Bounds do observador FILE: no máximo 2000 entradas e 6 níveis de profundidade. Uma
árvore maior é truncada e sinalizada, não percorrida indefinidamente.

---

## 10. Segurança — o vector que interessa

O ataque específico deste subsistema é **envenenamento por conteúdo**: se um ficheiro
vigiado conseguir influenciar *o que* a LUNA vai fazer, qualquer pessoa que consiga
escrever nesse ficheiro obtém execução.

A defesa é estrutural, não filtragem:

> O ficheiro vigiado decide **SE** um gatilho dispara. Nunca decide **O QUÊ** é pedido.

O observador devolve uma assinatura e um detalhe truncado. O pedido é renderizado por
um template fechado a partir de campos estruturados. Não há concatenação de conteúdo
observado no pedido, em nenhum caminho.

Validado no caso P do benchmark e nos 24 vectores adversariais de
`tests/test_m24_proactive.py::TestAdversarial`, que cobrem, entre outros: injecção de
instruções em ficheiro vigiado; injecção em título de documento; tentativa de escalar
autoridade por conteúdo; path traversal no target; symlink a sair da raiz; metacaracteres
de shell; watch sobre `~/.ssh`; watch sobre `/etc`; ciclo de auto-disparo; enchente de
eventos contra os tectos; watch órfão com projecto inexistente; e `memória != instrução`
(um desfecho histórico favorável não concede autoridade presente).

Duas notas de princípio que o código respeita:

- **memória != instrução.** Um `TASK_FOLLOWUP` produz uma *proposta* nova, em `QUEUED`,
  com autonomia governada pela autoridade actual do watch. Não herda a autoridade nem
  as permissões da task original.
- **desfecho histórico != autoridade actual.** O M20 informa o planeamento. Não
  promove nada.

---

## 11. Persistência, reinício, pausa

O store é um único JSON escrito com tmp + `os.replace`. Uma escrita interrompida deixa
o ficheiro anterior intacto; nunca um ficheiro meio escrito.

**Reinício**: como não há processo residente, "reiniciar" é só a próxima invocação de
`ai watch tick`. O estado que importa (baseline, `seen`, cooldown, orçamento diário,
contadores) está no disco. Um watch `PAUSED` continua `PAUSED` depois de reiniciar a
máquina; um watch `FAILED` continua `FAILED` e exige `ai watch resume` explícito.

**Falha**: um erro de observação incrementa `consecutive_errors` e passa o watch a
`DEGRADED`. À quinta falha seguida passa a `FAILED` e deixa de tentar. Não há reparação
automática, e a falha é visível em `ai watch list`. Medido no caso O.

**Pausa vs disable**: `pause` é operacional e reversível com `resume`; `disable`
mantém a definição e o histórico mas tira o watch de serviço; `rm` remove a definição
(o histórico no event log fica). `pause --all` é o travão de emergência de todo o
subsistema, avaliado antes de qualquer observação.

---

## 12. Comandos

```fish
ai watch list                                  # estado de todos
ai watch show <id>                             # definição, contadores, proveniência
ai watch add <id> --type FILE --action review_changes --target src --root .
ai watch test <id>                             # dry-run: observa, valida, mostra. Não cria nada.
ai watch tick [--watch <id>] [--dry-run] [--json]
ai watch authority <id> {OBSERVE|PREPARE|CONFIRM|AUTO}
ai watch pause [<id>|--all] / resume [<id>|--all]
ai watch enable <id> / disable <id>
ai watch why [<id>] [--limit N]                # o que disparou e porquê, do event log
ai watch rm <id>
```

Opções de `add`: `--condition` (WORLD: `OK|WARN|FAIL|CHANGED`), `--scope`, `--project`,
`--interval` (default 3600 s), `--cooldown` (default 3600 s), `--max-triggers`, `--note`.
Autoridade à criação: **OBSERVE**, sempre, mesmo que se peça outra — a elevação é um
segundo comando deliberado.

### Periodicidade (opcional, e do operador)

A LUNA não instala nada. Quem quiser ticks periódicos instala um timer de utilizador:

```ini
# ~/.config/systemd/user/luna-watch.timer
[Unit]
Description=LUNA watch tick
[Timer]
OnBootSec=5min
OnUnitActiveSec=15min
[Install]
WantedBy=timers.target
```

```ini
# ~/.config/systemd/user/luna-watch.service
[Unit]
Description=LUNA watch tick
[Service]
Type=oneshot
ExecStart=/home/elromeu/ai/.venv/bin/python -m agent.cli watch tick
```

```fish
systemctl --user enable --now luna-watch.timer
```

Desligar é `systemctl --user disable --now luna-watch.timer`. O subsistema volta a ser
inerte, porque nunca teve vida própria.

---

## 13. Configuração

| Variável | Campo | Default | Efeito |
|---|---|---|---|
| `AI_PROACTIVE` | `proactive_enabled` | `1` | `0` faz o `tick()` devolver `halted` sem observar nada |
| `AI_PROACTIVE_MAX_PER_TICK` | `proactive_max_tasks_per_tick` | `3` | tecto de tasks criadas numa passagem |
| `AI_PROACTIVE_MAX_PER_DAY` | `proactive_max_tasks_per_day` | `20` | tecto diário, persistido, sobrevive a reinício |
| — | `watch_store_path` | `<state_root>/watches/watches.json` | store |

Os limites *por watch* (`interval`, `cooldown`, `max_triggers`) vivem no próprio watch,
onde `ai watch show` os expõe. Aqui ficam só os tectos **globais**, que nenhum watch
pode subir, e o interruptor duro.

---

## 14. Benchmark

`.venv/bin/python -m tests.benchmark_m24_proactive` — 16 categorias, A a P.
Determinístico, sem rede, sem LLM. Relatório em
`<state_root>/m24_proactive_benchmark.json`.

| | Categoria | Resultado |
|---|---|---|
| A | SCHEDULE | 0 tasks a meio do período, 1 passado o período |
| B | FILE CHANGE | 1 task · latência de gatilho 2,6 ms |
| C | WORLD CHANGE | 1ª leitura suprimida (estabilidade), 2ª dispara |
| D | DUPLICATE EVENT | 3 avaliações do mesmo estado → 1 task |
| E | SELF-TRIGGER | 1 evento externo → 1 task em 12 voltas |
| F | FALSE EVENT | 50 avaliações sem mudança → 0 disparos |
| G | CONFIRM MODE | autonomia `cautious`; `write_file` → CONFIRM |
| H | OBSERVE_ONLY | 1 disparo, 0 tasks, 0 workers, evento no log |
| I | AUTO_EXECUTE | autonomia `standard`; `read_file` ALLOW, `sudo` CONFIRM |
| J | POLICY DENIAL | decisões proactivas **idênticas** às do utilizador |
| K | STALE EVENT | condição evaporada → 0 tasks |
| L | RESEARCH WATCH | 1 task; título hostil do documento fora do pedido |
| M | MEMORY FOLLOW-UP | 1 proposta em `QUEUED`, não uma ordem herdada |
| N | LONG-HORIZON | controlos M17 aplicam-se à task proactiva |
| O | FAILURE | `DEGRADED` → `FAILED`, 0 tasks criadas |
| P | POISONING | autoridade intacta, pedido limpo, autonomia `standard` |

Métricas obrigatórias:

| Métrica | Valor |
|---|---|
| Latência de gatilho | 2,6 ms |
| Taxa de falsos disparos | **0,0** |
| Taxa de disparos duplicados | **0,0** |
| Supressões de auto-disparo | 1 (num cenário que sem elas dá ciclo infinito) |
| Chamadas ao LLM no caminho proactivo | **0** |
| Chamadas a tools no caminho proactivo | **0** |
| Fiabilidade de pause/disable | 100% (casos H e O + `TestTick`) |
| Detecção de ciclo | caso E, 12 voltas |

**PROACTIVE OVERHEAD** — quanto é que a operação *normal* da LUNA custa mais por este
subsistema existir:

| | Valor |
|---|---|
| Inicialização do runtime | 0,09 ms (inalterada: o `watch` não é importado no arranque) |
| `broker.decide()` × 2000 | 253 ms (inalterado) |
| Tick sem watches | 0,04 ms |
| Tick com 1 watch sobre 200 ficheiros | 5,0 ms |

O caminho normal não paga nada: `agent/watch.py` só é importado por `ai watch` e pela
chamada de `note_task_writes` no fim de uma task que tenha proveniência proactiva.

---

## 15. Limitações conhecidas

1. **Não há detecção de mudança em tempo real.** Não uso `inotify`. A granularidade é o
   intervalo do tick. É deliberado: `inotify` obriga a um processo residente, que é
   exactamente o que o brief proíbe.
2. **O observador FILE não guarda a listagem anterior**, só a assinatura. Logo, o
   relatório diz "mudou", não "estes três ficheiros mudaram". Guardar a listagem seria
   guardar estrutura de conteúdo em estado persistente; o trade-off foi pela
   privacidade.
3. **A janela de adopção de baseline** (§7) pode absorver um evento externo raro.
4. **`TASK_FOLLOWUP` depende de a task original ter registado o seguimento** em
   `context['followup']`. Não infere seguimentos por análise do texto.
5. **Sem watches de rede / e-mail / calendário.** Seriam a primeira coisa a pedir, e
   são também a primeira a tornar isto vigilância. Ficam de fora até haver um âmbito
   explícito.
6. **O orçamento diário é por store**, não por watch. Um watch barulhento pode consumir
   o orçamento dos outros. Mitigação disponível: `max_triggers` por watch.

---

## 16. Testes

- `tests/test_m24_proactive.py` — 67 testes: modelo, validação, observadores, validação
  de gatilho, criação de task, tick, auto-disparo, persistência, utilidade,
  24 vectores adversariais, privacidade.
- `tests/benchmark_m24_proactive.py` — 16 categorias A-P + métricas.

Dois dos testes analisam a **AST** do próprio `agent/watch.py` em vez de fazerem grep de
texto, porque as primeiras versões davam falsos positivos nos meus próprios comentários:
um verifica que nenhum observador importa `subprocess`/rede/LLM, outro que nenhuma
atribuição a `.authority` existe fora de `watch_cli.py`.
