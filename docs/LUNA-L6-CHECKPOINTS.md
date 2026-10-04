# LUNA L6: checkpoints selados e resume verificado (runbook)

Estado: L6 commitado em `951301d`, hardening desta auditoria por cima (ver
`.claude/NOTAS.md`, secção «L6 Long-Horizon» e subsecção «L6 hardening»).
Este ficheiro é operacional: o que existe no disco, o que cada veredicto
significa e o que fazer quando um comando recusa.

## O que há em `<AI_STATE>/tasks/`

| Ficheiro | Dono | Função |
|---|---|---|
| `<id>.json` | `TaskStore.save` | estado da task + bloco `checkpoint` {revision, digest sha256 do JSON canónico, mac HMAC(task_id|revision|digest)} |
| `<id>.head` | `TaskStore.save` (escrito DEPOIS do rename do json, com fsync) | âncora anti-replay: revisão + MAC; `<id>.json` com revisão inferior é STALE |
| `.checkpoint.key` | criada no primeiro `save` (0600, 32 bytes, atómica) | chave do HMAC; leituras nunca a criam |
| `.save.lock` | `TaskStore.save` | `flock` entre processos à volta do ciclo revisão+escrita |
| `<id>.run.lock` | `TaskManager.run`/`resume` | `flock LOCK_EX|LOCK_NB`: uma execução por task em toda a máquina; libertado pelo kernel se o processo morrer; **nunca apagar** |
| `<id>.worker` | `jobs.run_worker` | marcador do worker de job (não substitui o `.run.lock`) |

Permissões: tudo 0600. O lock de execução não precisa de PID nem de limpeza:
depois de um SIGKILL o `resume` seguinte entra sem intervenção.

## Veredictos de `TaskStore.load_checked`

| Veredicto | Significado | Acção |
|---|---|---|
| `OK` | selo, identidade e cabeça batem | nada |
| `LEGACY` | ficheiro sem selo E sem cabeça (anterior ao L6) | aceite; sela-se no primeiro save |
| `MISSING` | não existe | `get`/`list` devolvem None/omitem, sem evento |
| `CORRUPT` | JSON ilegível, profundo demais, selo malformado, `from_dict` rebenta | rejeitado |
| `TAMPERED` | MAC ou digest não batem, selo removido com cabeça presente, sem chave, chave ≠ 32 bytes | rejeitado |
| `IDENTITY_MISMATCH` | `task.id` do conteúdo ≠ nome do ficheiro | rejeitado |
| `STALE` | revisão do json < revisão da cabeça (ficheiro reposto) | rejeitado |

Rejeitado ≠ inexistente: `resume` levanta `CheckpointRejected` (exit 1 nas
CLIs), `get`/`list` omitem a task e registam `checkpoint.rejected` no log da
task (`ai task events <id>`), com `on` = `archive`, `list` ou `resume` consoante
o caminho. Um checkpoint rejeitado nunca é executado nem reescrito: o estado em
disco fica intacto para análise.

## Mensagens e o que fazer

**`task <id> já está a ser executada por outro processo`** (`TaskBusy`, exit 1).
Outro `ai task resume`, `ai --resume`, `ai agent` ou worker de job tem o
`.run.lock`. Nada foi escrito. Confirmar com `ai job show <id>` / `ps`; se o
detentor morreu o lock já foi libertado pelo kernel e o comando seguinte entra.
Não apagar `<id>.run.lock`.

**`task <id> mudou para <estado> desde a leitura; relê antes de correr`**
(`TaskBusy`, exit 1). O chamador passou a `run()` um objecto lido antes do lock
e, entretanto, outro executor correu a task. Reler (`ai task show <id>`) e
decidir; nunca se executa por cima de um estado mais novo.

**`checkpoint da task <id> rejeitado: <veredicto>`** (`CheckpointRejected`,
exit 1). Ver tabela. Para `STALE`/`TAMPERED` o ficheiro não é de confiança:
inspeccionar `<id>.json`/`<id>.head` à mão antes de qualquer decisão. Para
`LEGACY` não há recusa.

**`ai task list` sem a task, com `checkpoint.rejected on=list` nos eventos**:
o ficheiro existe mas foi rejeitado. Mesmo tratamento.

**`job.worker_failed busy=True`** no log do job: o worker encontrou o
`.run.lock` tido por outro executor (resume manual em simultâneo) e saiu sem
tocar no estado. Não é `worker_lost`.

## Crash e recuperação (o que está provado)

- SIGKILL em qualquer ponto do ciclo: o passo em voo fica `UNKNOWN`
  (`worker_lost`) e nunca é reexecutado nem promovido a DONE; budget, scope,
  provenance de modelo, `plan_version` e replans sobrevivem; a task termina
  `INCOMPLETE` se a verificação não prova o objectivo
  (`tests/test_l6_long_horizon.py` crash A-J, `tests/test_l6_hardening.py`,
  E2E `experiments/l6_long_horizon/run_e2e.py` e `run_e2e_delegation.py`).
- Crash entre o rename do json e o da cabeça: json à frente da cabeça é `OK`
  e a revisão seguinte continua monótona.
- Falha de fsync (json ou cabeça): o save propaga `OSError`, sem `.tmp`
  órfão e com a versão anterior intacta.

## Limitações (não corrigidas, assumidas)

- Quem escreve em `tasks_dir` (mesmo uid) forja tudo: pode ler a chave, ou
  apagar `.head` (cabeça 0 torna OK qualquer checkpoint selado antigo). O
  anti-replay só apanha um json reposto SEM a sua cabeça (`STALE`): repor json e
  `.head` juntos (backup de `tasks_dir`) é `OK` e ressuscita uma task terminal,
  e `--resume --yes` volta a executar os efeitos. O mesmo com o arquivo e a
  cabeça antiga. Fechar isto exige uma âncora fora de `tasks_dir`.
- Apagar `.checkpoint.key` não falha logo: o próximo save cria chave nova e
  todas as tasks anteriores ficam `TAMPERED` para sempre (disponibilidade, não
  execução). Chave com tamanho errado rebenta com `ValueError`, sem executar.
- `--resume --budget` transporta o consumo com `TaskBudget.from_dict` sem
  verificar a assinatura; ledger ilegível dá consumo zero. Exige escrita em
  `tasks_dir` (mesmo uid).
- `--resume --budget` sobre uma task `INCOMPLETE` sobe o tecto mas não
  continua: `INCOMPLETE` é terminal por contrato. O teste L4.1 que mostra
  «novo ato humano alarga preservando consumo» força `RUNNING` à mão; a
  continuação real exige nova task. A vista `budget.consumed` fica `null`
  depois desse `--resume --budget`.
- Um `.worker` stale pode ficar ao lado de uma task terminal (ex.: worker
  morto e `ai --resume` manual até `COMPLETED`). Inócuo: o reconcile ignora
  terminais.
- `--yes` no resume aprova também acções NOVAS (o `ai job approve` aprova só a
  acção exacta pendente); `human_only` continua a perguntar.
- `archive()` não exige estado terminal e deixa `.head` órfão (também após
  delete).
- (Corrigido 2026-10-04, ver abaixo) `pause`/`cancel`/reconcile
  `worker_lost` gravavam sem o `.run.lock`. Agora só transitam o estado sob o
  lock e sobre uma releitura; com executor vivo só sinalizam.
- Excepção no worker com outro processo a segurar o `.run.lock`: o worker não
  grava (o estado é do outro) e a task pode ficar `RUNNING` sem `.worker`; só
  `ai --resume <id>` a tira daí. Sem perda de passos nem reexecução.
- `list_ids` não filtra nomes inválidos: um `a.b.json` em `tasks_dir` faz
  `list` rebentar com `ValueError`.
- Resume manual com worker vivo depende do `.run.lock`, não do `.worker`.

## Auditoria final recovery/liveness (2026-10-04)

**Fronteira de confiança.** O dono (uid do utilizador) é confiável: quem
escreve em `tasks_dir` lê a chave e forja checkpoints, cabeças e ledgers. O
que se protege é o modelo e o conteúdo que ele vê; o processo do agente não
escreve fora do workspace e do estado selado. Nada aqui é «à prova de
adulteração» nem «exactly-once» contra o dono.

**Pressupostos do dono.** Não repor backups de `tasks_dir` de tasks já
executadas; não resselar estado à mão; `ai --resume` é o único caminho para
tirar uma task `RUNNING` órfã.

**Bugs corrigidos (cada um com teste que falha em `e812ec8`):**

- C2 cancel perdido: um cancel pedido entre a leitura do resume e o arranque
  do run era apagado pelo `clear_control`, e a task acabava `COMPLETED` com
  efeitos (6/6 em HEAD). Agora o sinal `cancel` só se limpa depois de cumprido
  ou num estado terminal; `pause` não rebaixa um `cancel` pendente; `pause` e
  `cancel` transitam sob o `.run.lock` com releitura.
- C3 `.worker` stale: `_resolve_if_worker_lost` gravava `FAILED` com uma cópia
  stale por cima de um resume manual já terminado, mostrava `FAILED` durante
  um run vivo e destruía um `PAUSED` legítimo. Agora corre sob o `.run.lock`
  (ocupado: não toca) sobre releitura; `PAUSED`/`WAITING_CONFIRMATION` sem
  passo nem compensação em voo só perde o lock stale.
- L: fonte muito aninhada (~10 KB) faz `compile()` lançar
  `MemoryError`/`RecursionError` e rebentava `tm.run` com o artefacto
  `CREATED`. Agora é artefacto inválido.
- E: o TTL do scope só se verificava à entrada do run; 6 escritas foram
  autorizadas 2-18 s depois de `expires_at`. `scope_gate` verifica agora a
  expiração por operação (`SCOPE_EXPIRED`, pede humano).
- H: `ai research run` gravava a task depois do ciclo longo sem o `.run.lock`,
  apagando um cancel ou um resume concorrente (o resume reexecutava). O ciclo
  corre agora sob o lock.

**Limitações aceites.** Excepção no worker com outro executor no lock (task
`RUNNING` órfã, sai por `ai --resume`). `_acquire_worker_lock` com `OSError`
é fail-open: uma só execução (o `.run.lock` decide), perde-se só a detecção
de `worker_lost`. Carry de budget sem verificação de assinatura (só um
resselo do dono o lava). O regex de task id aceita `\n` final (`$`), sem
efeito medido em 700 ids. `_executor_context` injecta preferências sem
cerca após reidratação (exige resselo do dono). Mesmo padrão de H em
`watch.py` com janela desprezável.

**Matriz.**

| Propriedade | Estado |
|---|---|
| checkpoint integrity | PROVEN contra escritor sem chave; dono: KNOWN LIMITATION |
| head integrity | PROVEN (json sem cabeça: `STALE`) |
| replay protection | KNOWN LIMITATION (json+cabeça repostos = `OK`) |
| rollback integrity | PARTIALLY PROVEN (unidade e crash; sem E2E nesta auditoria) |
| budget integrity | PROVEN (E2E esgotamento e SIGKILL); `--resume --budget` em `INCOMPLETE`: KNOWN LIMITATION |
| authorization integrity | PROVEN após E (E2E expiração no resume e a meio do run); fronteira exacta `now==expires_at` só em unidade |
| requirements integrity | PARTIALLY PROVEN (vocabulário dos parsers; auditorias anteriores) |
| evidence integrity | PROVEN dentro da fronteira (selado; L corrigido) |
| concurrent resume | PROVEN (`.run.lock`; H corrigido) |
| worker loss | PROVEN (E2E SIGKILL a meio de chamada LLM) |
| cancellation | PROVEN após C2 (unidade 6/6 e E2E job vivo + resume/cancel concorrentes) |
| stale worker | PROVEN após C3 (unidade com pid morto real e E2E) |
| terminal states | PROVEN (matriz resume/cancel/pause/worker_lost) |
| confirmation | PROVEN para `job approve`; `--yes` aprova acções novas: KNOWN LIMITATION |
| long-horizon recovery | PARTIALLY PROVEN (crash A-J; replan material só por leitura de código) |

### Escape de sandbox via `/run/user/$UID` (CORRIGIDO 2026-10-04)

**Era (CRÍTICO).** O `--ro-bind / /` do bwrap não impede `connect()` a sockets
UNIX (EROFS só trava regular files): **todo** o IPC do host era alcançável e o env
(`DBUS_SESSION_BUS_ADDRESS`, `SSH_AUTH_SOCK`, ...) era herdado. Uma enumeração
real listou **86 sockets em `/run`** connect()-áveis: bus de sessão e de sistema
(`/run/dbus/system_bus_socket`), varlink do systemd (`io.systemd.Login`/`Manager`/
`FactoryReset`/`SysUpdate`), libvirt (controlo de VMs), tailscaled, polkit (permite
`poweroff`/`suspend` sem auth), ssh-mux. **Exploit reproduzido** (bwrap com o argv
real de HEAD, `--ro-bind / / --dev /dev --proc /proc --unshare-user`): `bus=unix:
path=/run/user/1000/bus`, `systemd-run --user bash -c 'echo ok > ~/.luna_bwrap'`
→ `Running as unit: ...service`, rc=0, **`~/.luna_bwrap` criado no host real** com
conteúdo `ok` (uid do dono, fora da mount ns — o `systemd --user` vive no host e a
unit transitória não herda o `--ro-bind` read-only). `touch` directo dava EROFS; o
escape era via o bus do systemd do utilizador. Segundo vector: só `--unshare-user`
deixava a **PID ns partilhada** (557 PIDs do host visíveis, `kill`/`/proc/PID/
environ` do mesmo uid). Isto anulava a premissa da fronteira.

**Patch mínimo (`agent/tools.py`, `agent/sectools.py`).** Alterações de fronteira
de kernel/FS, sem segunda sandbox nem listas negras de binários:
1. `_bwrap_base`: `--unshare-pid --unshare-ipc --new-session` (isola processos,
   SysV/POSIX IPC e tty de controlo).
2. `_cred_blanks`: `--tmpfs /run` (tapa **todo** o runtime de serviços — bus de
   sessão e de sistema, systemd `--user`, varlink, libvirt, tailscale, polkit,
   ssh-agent, gpg-agent, keyring, podman/docker; `/var/run` é symlink → `/run`,
   coberto) + `--tmpfs` nas dirs de socket conhecidas de `/tmp` (`.X11-unix`,
   `.ICE-unix`, `.XIM-unix`, `.font-unix`) + `--tmpfs $XDG_RUNTIME_DIR` (runtime
   dir privado vazio e escrevível, re-exposto sob o `/run` já tapado). **Não** se
   tapa `/tmp` inteiro: leituras absolutas de `/tmp` são legítimas (`cp /tmp/x ws/`,
   fontes de sectools), e sombrear partia-as.
3. `_sandbox_env` (aplicado no Popen de `_run` e na `subprocess.run` das
   sectools): remove os ponteiros herdados de IPC do host (`_IPC_ENV`).

**Prova depois do patch (via `_run` real, não argv à mão).** Mesmo ataque →
`Failed to connect to user scope bus: No such file or directory`, nenhuma unit
arranca, marcador NÃO criado; `busctl --system`/`--user` falham; enumeração de
sockets: **0 IPC do host** alcançável (só 2 singletons de Chromium, ver limitação);
PID ns: PID 1 = `bwrap` (não o systemd do host), 4 PIDs; `/run/user/$UID` e
`/run/dbus` vazios/inexistentes; `.ssh`/`.gnupg` tmpfs vazios; `/etc/shadow`
permission denied; env sem `DBUS_SESSION_BUS_ADDRESS`/`SSH_AUTH_SOCK`/
`WAYLAND_DISPLAY`/`PULSE_SERVER`/`PIPEWIRE_REMOTE`/`XAUTHORITY`/`DISPLAY`.
Funcionalidade preservada: escrita no workspace, `TMPDIR`→ws + `mktemp`, `python3`/
`git`, `cp` de `/tmp` absoluto, DNS (`getent hosts`), HTTP a Ollama
`127.0.0.1:11434` (http=200 — net ns partilhada de propósito, apesar de `tmpfs
/run`). Regressão: suite completa **4653 passed, 25 skipped**, 1 falha
pré-existente (`test_broker::test_runtime_uses_forced_cap_from_context`, catálogo
de modelos, reproduzida idêntica em HEAD limpo) + suites M17-M21 verdes.

**KNOWN LIMITATION.** Sockets de aplicações em dirs aleatórias sob `/tmp` (ex.:
`/tmp/org.chromium.Chromium.XXXX/SingletonSocket`) continuam alcançáveis: fechá-los
exigiria `tmpfs /tmp`, que partiria leituras legítimas de `/tmp`. Impacto limitado
a controlar essa app já em execução (ex.: abrir um URL no browser do utilizador),
**sem execução de código no host** nem controlo de processos/serviços do host. Fora
da fronteira "o sandbox não executa nem controla o host", que fica PROVEN.

**Pré-existentes que o escape tornava exploráveis** (agora inalcançáveis por
esta via): `.ctrl`/`.worker` seguem symlinks (o `.run.lock` usa `O_NOFOLLOW`);
`expires_at` aceita `nan`/`inf`. Também: `research run` não lê `.ctrl` durante o
ciclo (um cancel só sinaliza até o processo acabar).

## Reproduzir

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_l6_long_horizon.py tests/test_l6_hardening.py tests/test_ce4_durable_save.py
# E2E real (Ollama local, HOME/AI_STATE isolados em /tmp, sem rede externa)
PYTHONPATH=. .venv/bin/python experiments/l6_long_horizon/run_e2e.py < /dev/null
PYTHONPATH=. .venv/bin/python experiments/l6_long_horizon/run_e2e_delegation.py < /dev/null
# L6_ONLY=DEL|REPLAN filtra cenários mas SOBRESCREVE o JSON de evidência só com esses
```
