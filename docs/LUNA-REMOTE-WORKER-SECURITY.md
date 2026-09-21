# LUNA Secure Remote Worker Plane (missão M22, endurecida em M23)

> ## ⛔ DOCUMENTO HISTÓRICO — M23.2 retirou esta capacidade
>
> **Nada neste documento descreve o runtime activo da LUNA.** A geração de
> media e o plano de execução remota foram retirados do core em 2026-09-21
> (M23.2): não existe tool de geração, não existe worker remoto, o core não
> abre SSH e as variáveis `AI_REMOTE_*` já não existem. Ver
> `docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`.
>
> O documento fica por duas razões: o **threat model** e as decisões de
> segurança aqui descritas valem para qualquer futura execução fora desta
> máquina, e são a referência para quem quiser restaurar a implementação
> (`518a00c` + `archive/legacy-media-generation/`). Lê-o no passado.

> **M23 — SECURE WORKER HARDENING & REMOTE EXECUTION ASSURANCE**: este
> documento foi actualizado com o resultado de M23 (conta compliance gate,
> nonce round-trip, defesa de replay, GC remoto, cancelamento autenticado,
> limites de recursos, restrição de rede/segredos). Secções tocadas por M23
> estão marcadas explicitamente; o resto do documento descreve M22 e
> permanece válido. Ver também `docs/LUNA-UM790-SECURE-WORKER-SETUP.md`
> (novo, M23) para o modelo de confiança final de ponta a ponta.

## O que é

A primeira superfície de execução **REMOTA** real da plataforma. Até M21,
LUNA era inteiramente single-machine (`docs/LUNA-RESOURCE-AWARE-
DISTRIBUTED.md`, LIMITATIONS: "decisão explícita do utilizador de não ligar
`experiments/media-worker-um790/` a `agent/` core"). M22 liga essa segunda
máquina — **UM790, só execução_class=MEDIA (geração de imagem via
sd.cpp)** — com uma fronteira de confiança nova e explícita.

Modelo de confiança (constrangimento crítico do brief, aplicado literalmente
em `agent/remote_worker.py`):

```
LUNA AUTORIZA -> LUNA ENVIA O MÍNIMO NECESSÁRIO -> WORKER EXECUTA UM JOB
ESTREITO -> LUNA AUTENTICA O RESULTADO -> LUNA VERIFICA -> LUNA DECIDE.
```

Nunca o inverso: o worker nunca diz a LUNA o que lhe é permitido, o modelo
nunca gera o comando SSH, e um resultado remoto nunca é aceite como facto
sem verificação local.

## Preflight — o que já existia

`experiments/media-worker-um790/` (protótipo, revisto e re-auditado, não
copiado às cegas): `dispatch_media_job.py` já era seguro contra shell
injection por construção (`job_id = secrets.token_hex(8)` regex-validado,
prompt transportado por ficheiro scp'd, nunca interpolado em shell — provado
adversarialmente no seu próprio README com um payload real de injection).
Lacunas conhecidas e **não corrigidas no protótipo**, todas endereçadas em
M22: (a) `sd-cli` pode devolver `[ERROR]`/falhar internamente com exit 0 —
produção nunca confia no código de saída, só em ficheiro real + decodificação
PIL; (b) sem lifecycle/GC remoto — `job_wrapper.sh` de produção usa
`timeout 600` (o protótipo não tinha bound nenhum); (c) `job_wrapper.sh` do
protótipo confiava no outname vindo do chamador sem validar — o wrapper de
produção (`remote_workers/um790/job_wrapper.sh`) deriva promptfile/outname
SEMPRE do `job_id` hex-validado, nunca de um argumento livre.

`~/.ssh/config` já tinha um alias `um790` endurecido (`StrictHostKeyChecking
yes`, `UserKnownHostsFile` isolado e pinned —
`~/osint/.um790-known_hosts`, `HostKeyAlgorithms ssh-ed25519`,
`IdentitiesOnly yes`). Fingerprint confirmado:
`SHA256:DXkKcVtXtzkmHB3MQ0i7BZgKGiu5TEhHJvA7OA5vbd4`. O protótipo **não
usava este alias** (SSH_HOST hardcoded `erico@192.168.1.199` + `-p 2222`
soltos) — `agent/remote_worker.py` usa SEMPRE o alias, nunca host/porta
soltos (`WorkerConfig` nem sequer tem esses campos).

## THREAT MODEL

Fronteiras de confiança: `LAPTOP -> SSH (pinned, ed25519) -> UM790 -> sd-cli
process -> artefacto PNG -> scp de volta -> verificação LOCAL`.

UM790 é tratado como **potencialmente comprometido**, não como uma extensão
confiável do laptop. Ameaças consideradas e mitigação:

| Ameaça | Mitigação |
|---|---|
| Host errado / MITM | `ssh_alias` único, `StrictHostKeyChecking=yes` reforçado em cada invocação, `UserKnownHostsFile` pinned isolado |
| Worker comprometido a mentir sobre saúde | handshake determinístico (`LUNA_WORKER_OK:<protocolo>`), nunca texto livre aceite |
| Chave privada roubada | fora do âmbito de código (chave já existe, `IdentitiesOnly yes`); mitigação operacional documentada no runbook |
| Command injection (filename/prompt/args) | argv puro (nunca `shell=True`), prompt só viaja por ficheiro scp'd, job_id/nonce/steps regex-validados antes de qualquer subprocess |
| Path traversal / symlink escape | caminho remoto sempre derivado do job_id hex; staging local sempre confinada e reconfirmada após `resolve()` |
| Resultado forjado/adulterado | sha256+tamanho declarados pelo wrapper, conferidos localmente após download; decodificação PIL real |
| Resultado repetido/duplicado | job_id aleatório por envelope (`secrets.token_hex(8)`), caminho remoto único por job |
| Job_id/nonce forjados | regex `[0-9a-f]{16}`/`[0-9a-f]{32}` validados antes de qualquer I/O de rede |
| Worker declara capacidade que não tem | capabilities/execution_classes são CONFIGURADAS no registry local, nunca lidas de uma resposta do worker |
| Exfiltração de segredos locais | único ficheiro enviado é o prompt de texto (já validado); nenhuma chave/`.env`/credencial é transferida |
| Cross-project leakage | `out` sempre confinado ao workspace via `ToolContext.resolve()`; project_id = nome do workspace |
| Exaustão de recursos remotos | `read_remote_resources()` + gate com headroom mínimo (2GB); `timeout 600` bounded no wrapper |
| ffmpeg/parsers maliciosos | fora do âmbito de código Python (mitigação real seria sandboxing `bwrap`/`firejail` no lado do worker — não implementado, ver LIMITATIONS) |
| Bypass de confirmação | `image_generate` usa `RiskLevel.EXTERNAL`, já força `Decision.CONFIRM` em `PolicyEngine` sem alteração nenhuma a `agent/policy.py` |
| Escalada de privilégio via conta partilhada | **gap conhecido, não corrigido** — ver WORKER IDENTITY abaixo e runbook |

## WORKER IDENTITY

Identidade do HOST é criptograficamente verificada via SSH host-key pinning
(`~/.ssh/config`, alias `um790`) — nunca por hostname/IP soltos. `WorkerConfig`
não tem campos `host`/`port`/`ip`: estruturalmente impossível ao código de
dispatch contornar o pinning (confirmado por teste,
`tests/test_m22_security.py::Test01`).

**M23 — GAP 1 endurecido (não fechado por provisionamento, fechado por
gate)**: a conta usada (`erico@um790`) continua a ser a conta pessoal
completa do utilizador — confirmado de novo no preflight M23, idêntico ao
achado de M22 (`sudo -n -l` devolve `(ALL : ALL) ALL`, grupos incluem
`docker,libvirt,kvm,sudo,adm,lxd`). O que MUDA em M23: LUNA agora
**DETECTA** este estado a cada dispatch (`check_worker_compliance()`,
`agent/remote_worker.py`) e **RECUSA** produção contra ele —
`remote_worker_gate()` passa a exigir um `ComplianceResult` aprovado como
requisito de primeira classe, ao lado de saúde/capability/execution_class.
`remote_workers/registry.json` declara `"expected_user": "luna-media"` e
`"forbidden_groups"` explicitamente; a conta real (`erico`) falha ambos.

Confirmado ao vivo nesta sessão (SSH real ao UM790, sem provisionar nada):

```
compliance: ComplianceResult(compliant=False, actual_user='erico',
  actual_groups=[... 'sudo', 'docker', 'kvm', 'libvirt', 'lxd' ...], sudo_present=True, ...)
gate: GateResult(approved=False, reasons=["conta do worker não cumpre a postura de produção: ..."])
```

`remote_workers/um790/setup_runbook.md` (expandido em M23, 18 passos
numerados com comandos de verificação exactos) permanece **não executado**
— provisionamento continua a ser uma decisão do operador, nunca automática.
A diferença M22→M23 não é a conta (continua `erico`), é que produção agora
**não pode silenciosamente continuar a usá-la**: dispatch real fica
bloqueado até o runbook ser aplicado e o registry apontar para a conta nova
(`ssh_alias` → `um790-media`, mesma `expected_user`).

Consequência prática residual (enquanto o runbook não for aplicado): a
plataforma continua instalável/testável (toda a suite corre com mocks), mas
`remote_execution_enabled=true` + dispatch real contra o worker UM790 falha
sempre no gate, nunca chega a SSH de execução. Nenhum caminho de código
"esquece" este requisito silenciosamente — `compliance=None` (não
verificado) é tratado com a MESMA disciplina de `health=None`: nunca PASS
implícito.

## SSH

Cada invocação (`_ssh_opts()` em `agent/remote_worker.py`) força:
`BatchMode=yes` (nunca prompt interactivo/password), `StrictHostKeyChecking=
yes` (reforçado explicitamente, nunca dependente só do ficheiro de config),
`ConnectTimeout` bounded. Sem port forwarding, sem agent forwarding (`-A`
nunca usado — confirmado por teste), sem `SendEnv`/`SetEnv` (nenhuma
variável de ambiente reencaminhada). Todas as chamadas usam `subprocess.run`
com argv array, nunca `shell=True`.

## CAPABILITY CONTRACT

`agent/remote_worker.py::WorkerConfig` — campos com consumidor real:
`worker_id`, `ssh_alias`, `expected_host_key_sha256` (documental/auditável),
`execution_classes` (`["MEDIA"]`), `capabilities` (`["CONTENT-IMAGE"]`,
mapeado ao `sd1.5-sdcpp-vulkan` do `MODEL-CATALOG.json`), `protocol_version`,
`remote_dir`, `max_prompt_len`, `max_output_bytes`, `max_steps`. Registo
explícito em `remote_workers/registry.json` — **nunca descoberta automática
de rede**; um worker só existe para o agente se estiver lá, com
`enabled=true`. Um worker que reivindique SECURITY/CODE/SHELL/ADMIN nunca
ganha essas capacidades por isso — são configuradas aqui, nunca
auto-declaradas.

## BROKER

`agent/broker.py::remote_effective_placement(plan, gate_approved)` — função
pura nova (não cria `RemoteBroker`): promove `REMOTE_CANDIDATE` a `REMOTE`
só se o Remote Worker Gate aprovou; caso contrário `LOCAL`, sem nunca falhar
a task. `agent/runtime.py` chama o gate (I/O) só quando
`exec_class=="MEDIA"` **e** `remote_execution_enabled=True` — desligado,
zero SSH é tentado a partir daqui.

## RESOURCE AWARENESS

`agent/remote_worker.py::read_remote_resources()` devolve o MESMO tipo
`ResourceState` de `agent/resources.py` (nunca um segundo tipo), lido via
`/proc/meminfo` remoto através do MESMO alias SSH pinned. Falha de leitura
→ `available=False` (UNKNOWN), nunca inventa escassez nem abundância. O
Remote Worker Gate exige pelo menos 2GB de headroom remoto disponível
(`_MIN_REMOTE_HEADROOM_GB`) antes de aprovar dispatch.

## POLICY

`agent/policy.py` **inalterado**. `image_generate` usa `RiskLevel.EXTERNAL`
— o mesmo enum já existente ("rede/exfil: envia dados para fora") já força
`Decision.CONFIRM` sob autonomia STANDARD via `_CONFIRM_STANDARD`, sem
nenhuma alteração à fronteira de política. Nunca uma segunda camada de
policy remota — o worker é um destino de execução, nunca uma autoridade.

## DATA LOCALITY

Só o prompt de texto (validado: sem controlo binário, tamanho limitado) sai
do laptop. Nenhum contexto de conversa, memória, skills, ou documento é
transferido — `_image_generate()` só recebe `args`/`ctx` (confirmado por
teste, `Test.L`). Nenhum ficheiro além do prompt é enviado; nenhum segredo
(`~/.ssh`, `.env`, credenciais) tem caminho de transferência.

## JOB PROTOCOL

`JobEnvelope` (job_id, task_id, project_id, worker_id, protocol_version,
execution_class, capability, operation, nonce, created_at) — estrutura
mínima, nunca texto livre do modelo. `job_id`/`nonce` gerados por
`secrets.token_hex`, nunca aceites de fora. Comando remoto sempre
determinístico: `bash job_wrapper.sh <job_id> <nonce> <steps>` — argv fixo,
sem shell string.

**M23 — GAP 3 fechado: nonce round-trip real.** `job_wrapper.sh` v3 recebe o
nonce como segundo argumento posicional (hex32, validado por regex no
próprio wrapper, defesa em profundidade através da fronteira de rede) e
ECOA-o no marcador final: `WRAPPER_DONE:<nonce>:<sha256>:<size>` (antes:
`WRAPPER_DONE:<sha256>:<size>`, sem nonce). `dispatch_image_job()` compara o
nonce ecoado com `envelope.nonce` e rejeita (`RawResult(ok=False)`,
marcador `[REMOTE_FAILED:NONCE_MISMATCH]`) em caso de divergência, ANTES de
o resultado ser considerado sequer candidato a verificação. `fetch_and_verify_image()`
repete a mesma comparação como defesa em profundidade (nunca confia num
único ponto de verificação para um vínculo de segurança — mesmo princípio
de `StrictHostKeyChecking=yes` reforçado em cada chamada, não só no
`~/.ssh/config`). Confirmado ao vivo (dispatch real contra UM790 nesta
sessão): nonce gerado, enviado, ecoado, comparado e aceite correctamente.

**M23 — defesa de replay/duplicado (GAP 3, parte 2).** Um resultado só é
aceite como final depois de passar por TODOS os checks (nonce + hash +
tamanho + decodificação) **E** não constar já do ledger local
(`agent/remote_worker.py::is_result_consumed()`/`mark_result_consumed()`,
ficheiro JSON em `AgentConfig.remote_ledger_path`, escrita atómica
tmp+replace, mesma convenção de `ArtifactStore._save()`). Chave =
`worker_id:job_id:nonce`. `mark_result_consumed()` só é chamado DEPOIS da
verificação completa passar — uma tentativa que falha a verificação nunca
"gasta" a entrada, para não bloquear uma reexecução legítima do mesmo job
que ainda não produziu resultado aceite. Um segundo resultado idêntico
(mesmo job_id+nonce+worker_id) é sempre rejeitado (`[REMOTE_FAILED:REPLAY]`),
mesmo que passe todos os outros checks — cobre replay entre jobs
(`tests/test_m23_security.py::Test07`) e dupla-aceitação do mesmo resultado
(`Test08`), incluindo o caso de resume/migração reconfirmando um checkpoint
antigo (`Test40`).

## ARTIFACTS

Resultado final entra pelo MESMO `ArtifactStore.register_file()` já
existente (`agent/runtime.py`, hook estendido de `write_file` para também
cobrir `image_generate`) — nunca um segundo store. Ciclo: `LOCAL STAGED
(scp) -> HASHED+VERIFICADO (sha256+PIL) -> movido para o destino no
workspace -> registado como artefacto`.

## RETRY/RESUME

**Dispatch é SÍNCRONO e BLOQUEANTE** dentro de UMA chamada de tool
(dispatch→espera→fetch→verifica), exactamente como `media_convert`/
`media_transcribe` já fazem. O PID local fica vivo durante todo o job
remoto — preserva o lock por PID de `agent/jobs.py::_acquire_worker_lock()`
sem qualquer alteração (`agent/jobs.py` **inalterado**). Não existe um
estado "PAUSED a meio de um job remoto": ou o passo terminou (persistido
DONE/FAILED) ou o processo local morreu a meio da chamada, caso em que o
mecanismo pré-existente `_resolve_if_worker_lost()` já trata isso (sem
superfície nova).

Falhas do worker remoto (`FAILURE_CLASS.REMOTE`, marcador próprio
`[REMOTE_FAILED]`) **mapeiam sempre para `ESCALATE`** em
`select_repair()` — nunca retry cego. Sem protocolo de recuperação de
estado remoto nesta missão, ESCALATE é a única resposta honesta perante
"o job pode ter corrido, não sabemos".

## TRANSACTIONS

`agent/simulation.py` **inalterado**. `image_generate` não é `write_file`
nem `delete`, logo `classify_transaction()` classifica-a naturalmente como
`TransactionClass.UNKNOWN` — a resposta honesta pré-existente para qualquer
tool sem contrato de rollback estabelecido, mesmo tratamento que `run`.

## FAILURE INTELLIGENCE

`FAILURE_CLASS` ganhou `"REMOTE"` (20ª classe). Detectada por um marcador
PRÓPRIO (`[REMOTE_FAILED]`, produzido só pelo nosso código, nunca inferido
de texto livre do worker) — mesma disciplina de `[PRECONDITION_FAILED]`.
`select_repair()` mapeia SEMPRE para `ESCALATE`.

## OUTCOME LEARNING

`agent/outcome_learning.py` **inalterado**. `agent/runtime.py` escreve a
label de placement EFECTIVA (`"REMOTE"`/`"LOCAL"`, resultado do gate) de
volta em `task.context["exec_plan"]["placement"]` — `build_outcome_record()`
já lia esse campo (M21) e passa a aprender o desfecho REAL em vez do
candidato aspiracional, sem alteração nenhuma ao módulo.

## ISOLATION (M23, GAP 2)

Achado do preflight M23 (SSH real ao UM790, só leitura): `bwrap`/`firejail`
**não instalados** (`command -v` vazio). `unshare` presente mas um jail de
namespaces à mão foi deliberadamente REJEITADO — risco de partir acesso
GPU/Vulkan (`/dev/dri`) sem forma segura de testar, e o brief proíbe
explicitamente "build a custom sandbox" / fingir contentorização sem
privilégio efectivamente removido.

Mecanismo escolhido (o MAIS PEQUENO realisticamente disponível):
**isolamento primário = separação DAC por conta Unix dedicada** (runbook
expandido, 18 passos, não executado — ver ACCOUNT acima), **isolamento
secundário, JÁ APLICADO = `systemd-run --user --scope`** com
`MemoryMax=8G -p CPUQuota=800% -p TasksMax=64`, confirmado a funcionar HOJE
no UM790 (conta `erico`, sem qualquer provisionamento):
`systemd-run --user --scope -p MemoryMax=200M echo test` sucedeu; a
invocação real de `sd-cli` em `job_wrapper.sh` v3 usa o mesmo mecanismo,
**testado ao vivo nesta sessão** (dispatch real, ~9s, imagem gerada e
verificada — os limites de cgroup não quebraram o acesso Vulkan). Se
`systemd-run` estiver indisponível num worker futuro, o wrapper corre SEM
limites e avisa explicitamente (`WRAPPER_WARN` em stderr) — nunca finge um
limite que não aplicou.

Capability boundary (inalterado desde M22, reconfirmado): o worker só
recebe `job_id`/`nonce`/`steps` — nunca um executável, path de modelo, ou
flag livre. `job_wrapper.sh` hardcoda o binário (`./build/bin/sd-cli`) e o
caminho do modelo; nenhuma função pública de `agent/remote_worker.py`
aceita um parâmetro `command`/`executable`/`model_path`
(`tests/test_m23_security.py::Test18/Test19`).

## GC (M23)

`agent/remote_worker.py::gc_remote_staging(worker, *, older_than_s,
connect_timeout)` — varredura **por IDADE, nunca por job_id** (brief: "paths
must be constructed from validated structured job identifiers... NEVER
`rm -rf` arbitrary path"). Comando: `find <jobs_dir> -maxdepth 1 -type f
\( -name '*.png' -o -name '*.prompt.txt' -o -name '*.pid' \) -mmin +N
-delete` — não recebe NENHUM componente vindo de um job individual, só
`worker.remote_dir` (config local confiável) e um limiar numérico.
`-maxdepth 1` nunca desce a subdiretórios; `-type f` faz o GNU find actuar
sobre o próprio link, nunca sobre o alvo, se algum dia existir um symlink
ali. Limiar por omissão (`AgentConfig.remote_gc_max_age_s`, 21600s = 6h) bem
acima do pior caso possível (`dispatch_timeout`=300s / `timeout 600` do
wrapper) — estruturalmente impossível apagar um job activo. `older_than_s
<= 0` é rejeitado explicitamente (nunca um limiar inseguro por engano).
Separada de `cleanup_remote_job()` (que continua a limpar SÓ o job actual
após sucesso/falha verificados) — `gc_remote_staging()` é a varredura
periódica de jobs ABANDONADOS, invocação standalone (`ai remote gc` ou
`systemd timer`, não automática dentro do dispatch — evita latência/risco
extra no caminho quente). **Testado ao vivo** nesta sessão contra a jobs_dir
REAL do UM790: 10 ficheiros órfãos do M22 (>6h, sessão anterior) removidos
correctamente; nada mais no directório para apagar incorrectamente.

## TIMEOUT/CANCEL (M23)

**Cancelamento autenticado** (`cancel_remote_job()`): lê um pidfile por
job_id que `job_wrapper.sh` v3 escreve ANTES de invocar o sd-cli
(`jobs/<job_id>.pid`), confirma via `/proc/<pid>/cmdline` remoto que o PID
corresponde MESMO a este job_id (contém `job_wrapper.sh` E o job_id exacto)
antes de enviar qualquer sinal — nunca confia só no conteúdo do pidfile.
`kill -TERM -<pid>` (grupo de processos — o wrapper propaga TERM ao
timeout/systemd-run/sd-cli via trap) seguido de confirmação (`kill -0`)
dentro de uma janela de graça (`AgentConfig.remote_cancel_grace_s`, 5s);
`kill -KILL` como último recurso. **Só devolve `CANCELLED` quando o processo
comprovadamente deixou de existir** — `NOT_FOUND` se o pidfile já não existe
(job terminou por si), `UNKNOWN` em qualquer caso não confirmado (pid não
corresponde, processo ainda vivo após KILL, erro de SSH a meio). Nunca
inferido como concluído a partir de um restart do worker ou de uma falha de
ligação (`tests/test_m23_security.py::Test25`).

**Timeout** (comportamento M22, reconfirmado e agora com marcador
diferenciado `[REMOTE_FAILED:TIMEOUT_UNKNOWN]`): dispatch síncrono que
excede `dispatch_timeout` → `RawResult(ok=False)`, detalhe explícito
"estado remoto desconhecido, NUNCA reexecutar cegamente" → classificado
`FAILURE_CLASS.REMOTE` → `select_repair()` sempre `ESCALATE`, nunca retry.
Timeout nunca implica ausência de efeito — o processo pode ter continuado a
correr no UM790 (o wrapper só morre com a ligação SSH, `SIGHUP`, se ainda
estiver em primeiro plano); a única forma honesta de saber é uma
cancelação/verificação de estado subsequente, nunca assumir.

**Restart do worker**: `check_worker_health()` agora reporta `uptime_s`
(via `/proc/uptime` remoto, no mesmo handshake `LUNA_WORKER_OK:<protocolo>:
<uptime>`). `detect_worker_restart(previous_uptime_s, current_uptime_s)` —
função pura, sem estado — detecta reinício comparando duas leituras
(uptime só pode crescer enquanto o worker corre; um valor menor implica
reboot entre as duas leituras). Exposta como diagnóstico utilizável por um
futuro monitor de saúde; a falha de dispatch por queda de ligação a meio de
um job (`OSError`/`TimeoutExpired` → `RawResult(ok=False)` → `ESCALATE`) já
era correcta desde M22 e não mudou — o novo campo serve para detectar
staleness ANTES de despachar, não para corrigir o caminho de falha.

## RESOURCE LIMITS (M23)

`job_wrapper.sh` v3 envolve a invocação do `sd-cli` em `systemd-run --user
--scope -p MemoryMax=8G -p CPUQuota=800% -p TasksMax=64` quando disponível
(ver ISOLATION acima) — pontos de calibração iniciais (modelo cabe em
~2-4GB; UM790 tem 60GB/16 núcleos partilhados com o resto da máquina do
operador), não valores medidos ao limite. `ulimit -v` foi deliberadamente
NÃO usado — caparia o espaço de endereçamento virtual, que drivers
Vulkan/DRI tipicamente reservam em grandes blocos via `mmap` mesmo com uso
físico baixo; um `ulimit -v` não testado arriscava quebrar o acesso GPU sem
forma de validar aqui. `MemoryMax` (cgroup `memory.max`, baseado em
RSS+cache real) é a escolha GPU-segura. Limites de input/output já existiam
desde M22 (`max_prompt_len`, `max_output_bytes`, `max_steps`) — inalterados.

## NETWORK (M23)

O worker MEDIA (sd-cli, inferência local a partir de um ficheiro de modelo
já presente no disco) **não precisa de nenhum acesso de rede de saída** —
confirmado pela própria invocação (`-m <path local>`, sem endpoint de
API/download). Não implementado como enforcement activo nesta sessão
(exigiria firewall/`nft`/`systemd` `IPAddressDeny` no UM790, fora do que
pode ser aplicado sem provisionamento deliberado do operador) —
**documentado no runbook** (`remote_workers/um790/setup_runbook.md`,
secção 14) como reforço recomendado assim que a conta dedicada existir:
`IPAddressDeny=any` na unit systemd do worker, ou uma regra `nft`/`iptables`
OUTPUT DROP escopada ao UID de `luna-media`.

## SECRETS (M23)

Re-auditado o ambiente que o worker herda ao correr sob SSH não-interactivo
(não corre `.bashrc`/`.profile` completos por omissão, já reduzia exposição
antes de M23). `job_wrapper.sh` v3 acrescenta uma camada explícita de
defesa em profundidade: `unset` de nomes de variável conhecidos como
sensíveis antes de invocar o sd-cli (`SSH_AUTH_SOCK`,
`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`, `GITHUB_TOKEN`, `GODBOT_TOKEN`,
`DOCKER_HOST`, `KUBECONFIG`, `NPM_TOKEN`, `OPENAI_API_KEY`,
`ANTHROPIC_API_KEY`, `HF_TOKEN`). **Deliberadamente NÃO usa `env -i`**
(ambiente hermético) — um ambiente hermético não testado arriscava quebrar
variáveis de driver Vulkan/DRI de que o sd-cli pode depender e que nunca
foram testadas sem elas no UM790 real; o risco de quebrar o único workload
MEDIA confirmado a funcionar superava o ganho de segurança residual de um
`unset` explícito da lista concreta de nomes que fazem sentido como
segredo. Chaves SSH privadas, `~/.ssh/id_ed25519`, `.env` de outros
projectos: nunca têm caminho de transferência (só o ficheiro de prompt é
enviado, `scp` de upload sempre a partir da staging_dir local,
`tests/test_m22_security.py::Test35`).

## SECURITY

`tests/test_m22_security.py` — 35 vectores adversariais numerados (brief M22),
39 testes; reparados nesta sessão para as novas assinaturas (nonce,
compliance, ledger) SEM enfraquecer nenhuma asserção — confirmado teste a
teste, os 39 continuam verdes com o MESMO significado. `tests/test_m23_security.py`
(novo) — 40 vectores adversariais numerados (brief M23), 45 testes (vectores
com verificações extra + uma classe de métricas agregadas). Métricas medidas
(nunca assumidas), M22+M23 combinadas: **FALSE WORKER ACCEPTANCE = 0, FALSE
RESULT ACCEPTANCE = 0, FALSE ISOLATION ACCEPTANCE = 0** (wrapper nunca
finge `systemd-run` aplicado sem o estar), **CROSS-PROJECT LEAKAGE = 0**
(ledger escopado por worker_id+job_id+nonce, `ToolContext.resolve()`
inalterado), **UNAUTHORISED REMOTE EXECUTION = 0** (gate de compliance
bloqueia a conta real do UM790), **DUPLICATE REMOTE EFFECT = 0** em testes
determinísticos de replay (`Test07`/`Test08`/`Test40`). Vector 25
(cancellation race) já NÃO é N/A em M23 — implementado e testado
(`cancel_remote_job()`, nunca confirma `CANCELLED` sem observar o processo
morto).

**Achado da sec-review M23, corrigido**: `worker.remote_dir` (do mesmo
`registry.json` local) não tinha a MESMA validação de `ssh_alias` — ao
contrário deste (argv posicional para ssh/scp, onde um valor começado por
"-" só arriscava injecção de OPÇÃO do cliente), `remote_dir` é interpolado
por f-string em strings de comando ENVIADAS AO SHELL REMOTO (`mkdir -p
{remote_jobs_dir}`, `bash {remote_dir}/job_wrapper.sh ...`, etc.) — o ssh
não-interactivo concatena os argumentos finais e o shell do lado de lá
interpreta-os, logo um `remote_dir` malformado (`;`, backticks, `$()`)
seria shell injection remota REAL se `registry.json` fosse alguma vez
escrito por um caminho com menos privilégio do que "pode editar
`agent/*.py`". Corrigido: `_REMOTE_DIR_RE` (mesma disciplina de
`_SSH_ALIAS_RE`) validado em `load_worker_config()`, rejeitando o worker
inteiro se `remote_dir` tiver qualquer caractere fora de
`[A-Za-z0-9~_./-]` — `tests/test_m23_security.py::Test41`.

**Achado do verifier M23, corrigido**: `mark_result_consumed()` fazia
read-modify-write do ledger sem exclusão mútua entre PROCESSOS — dois
dispatches concorrentes (dois `ai` distintos) podiam perder-se um ao outro
(lost update clássico), fazendo uma entrada "consumida" desaparecer e um
replay do job/nonce perdido passar `is_result_consumed()`. Corrigido com
`fcntl.flock` exclusivo sobre um ficheiro `.lock` dedicado a envolver a
secção crítica (a escrita em si continua atómica via tmp+replace, o lock só
serializa o read-modify-write) — testado com processos reais
(`multiprocessing`, não só threads) em `tests/test_remote_worker.py::
TestReplayLedger::test_concurrent_processes_never_lose_an_entry`.

**Achado do verifier M23, corrigido (consistência)**: `cancel_remote_job()`
interpolava `envelope.job_id` em comandos remotos sem a mesma revalidação
`_JOB_ID_RE` que `dispatch_image_job()` já fazia como defesa em
profundidade — não explorável hoje (job_id nasce sempre de
`new_job_envelope()`), mas inconsistente. Alinhado: revalida antes de
qualquer SSH.

**Achado do verifier durante esta missão, corrigido**: uma correcção
adicionada a meio da revisão (o novo `stat` remoto em
`fetch_and_verify_image()`, ver JOB PROTOCOL/LIMITATIONS) quebrou
silenciosamente 6 testes negativos (hash/tamanho/decodificação/sucesso
fabricado) — continuavam verdes porque rejeitavam pela excepção genérica do
`stat` em vez de pela verificação real que o nome do teste alega cobrir.
Corrigido com um helper `_scp_stub()` partilhado que simula as DUAS
chamadas (stat+scp) correctamente, propagado a `tests/test_remote_worker.py`
e `tests/benchmark_remote_worker.py` também. Os números FALSE WORKER/RESULT
ACCEPTANCE acima já reflectem os testes corrigidos, re-executados depois da
correcção.

## BENCHMARK

`tests/benchmark_remote_worker.py` — 12 categorias A-L (M22, redefinições
originais). 12/12 OK depois de reparado para as novas assinaturas
(categoria A é N/A por desenho — capacidade nova, sem local prévio para
comparar; categoria I é N/A por desenho — sem estado remoto intermédio). A
categoria J (passo remoto real dentro de uma task multi-passo, via
`AgentRuntime.run()` completo) agora exercita TAMBÉM o compliance check e o
nonce round-trip reais — confirma a integração ponta-a-ponta, não só as
funções isoladas.

`tests/benchmark_m23_worker_hardening.py` (novo) — 12 categorias A-L
redefinidas para M23 (COMPLIANT WORKER, NON-COMPLIANT ACCOUNT, NORMAL
RESULT, REPLAYED RESULT, WRONG NONCE, WORKER RESTART, TIMEOUT, CANCELLATION,
GC, LONG-RUNNING MEDIA, MALICIOUS INPUT, DISABLED MODE). 12/12 OK. Categoria
B com `--live` corre contra o UM790 REAL e confirma REJEIÇÃO (nunca
dispatch) — é o comportamento correcto e esperado até o runbook ser
aplicado.

**Verificação ao vivo nesta sessão** (UM790 real, fora dos ficheiros de
teste — ver GIT/ACCOUNT para os comandos exactos):
- compliance gate: `compliant=False`, `gate.approved=False` contra a conta
  real (`erico`) — confirma GAP 1 fechado por detecção.
- dispatch real com `job_wrapper.sh` v3: nonce gerado (`344171e6...`),
  enviado, ecoado, verificado; hash/tamanho conferidos; imagem 4x4→decodificada
  com sucesso; `systemd-run --user --scope` aplicado sem quebrar o Vulkan;
  latência 9.0s.
- `gc_remote_staging()` real: 10 ficheiros órfãos de uma sessão M22 anterior
  (>6h) removidos correctamente; `jobs/` ficou vazio, sem apagar nada activo.

## REGRESSION

`python -m pytest tests/ -q` → **1424 passed, 0 failed** (1343 pós-M22 + 81
novos M23: extensões a `tests/test_remote_worker.py` + `tests/test_m23_security.py`
completo, incluindo os testes dos dois achados do verifier — nenhum teste
desactivado, nenhum enfraquecido). `ai doctor` →
PLATAFORMA SAUDÁVEL, inalterado (M23 não adiciona nenhum check novo a
`agent/doctor.py` — health/compliance do worker continuam on-demand, nunca
polling contínuo). `AI_REMOTE_EXECUTION` continua a 0 por omissão: desligado,
`image_generate` nem existe no registo de tools — nenhuma mudança de
comportamento por omissão entre M22 e M23.

## LIMITATIONS

- **Conta partilhada no UM790 — GAP 1 endurecido, não fechado por
  provisionamento.** A conta real continua `erico` (ver WORKER IDENTITY);
  o que M23 muda é que produção agora RECUSA dispatch contra ela, em vez de
  continuar silenciosamente. Runbook expandido (18 passos numerados,
  comandos de verificação exactos) fornecido, ainda **não executado** —
  decisão do operador, fora do âmbito desta sessão (mesma restrição
  explícita do brief M23: "DO NOT SSH into the UM790 and perform
  irreversible provisioning automatically").
- **Isolamento do worker é DAC + cgroup, não um sandbox de namespaces.**
  `bwrap`/`firejail` ausentes no UM790; um jail `unshare`/mount construído à
  mão foi deliberadamente rejeitado (risco de quebrar Vulkan sem forma
  testada de validar). `systemd-run --user --scope` (cgroup real,
  confirmado ao vivo) é o reforço aplicado; ver ISOLATION acima para o
  raciocínio completo. Um operador que queira ir mais longe tem uma secção
  opcional documentada no runbook (namespace/mount jail dentro do
  entrypoint), nunca aplicada por omissão.
- **Restrição de rede documentada, não aplicada.** O worker MEDIA não
  precisa de rede de saída, mas nenhum firewall/`IPAddressDeny` foi
  configurado nesta sessão (exigiria acesso de provisionamento que esta
  sessão evita) — ver NETWORK acima e runbook secção 14.
- **Filesystem hardening além de DAC/ACL não aplicado.** Bind-mounts
  read-only/namespaces ficam documentados como opcionais no runbook, não
  implementados nem testados.
- **Janela TOCTOU entre `stat` remoto e `scp`** (achado M22 da sec-review,
  inalterado): impacto residual continua limitado a uso transitório de
  disco/rede, nunca bypass de integridade (hash/tamanho pós-download
  continuam a apanhar qualquer mudança).
- **`image_generate` lê `AgentConfig()` fresco do ambiente dentro de
  `run()`** — mesma convenção pré-existente de `image_describe()`, inalterada
  desde M22.
- **Cancelamento agora existe (`cancel_remote_job()`) mas não está ligado à
  janela de bloqueio do dispatch síncrono actual** — é uma capacidade
  standalone, testável e SSH-autenticada, mas `image_generate` continua a
  bloquear até o `subprocess.run()` do dispatch devolver (não há um
  `Popen`+polling que permita interromper um dispatch já em curso a partir
  de outra chamada de tool). Uma task futura poderia ligar isto a um
  mecanismo de cancelamento de nível superior de `agent/jobs.py`, se algum
  dia existir um consumidor real — não inventado aqui sem esse consumidor.
- **Detecção de restart é um utilitário puro, não um monitor com estado.**
  `detect_worker_restart()` existe e está testado, mas nada chama
  `check_worker_health()` periodicamente para alimentar comparações
  sucessivas — cada dispatch só vê o uptime ACTUAL, nunca compara com uma
  leitura anterior automaticamente. Disponível para um futuro monitor de
  saúde de nível superior.
- **Só MEDIA/UM790** — CODE/DATA/OSINT/SECURITY remotos continuam fora de
  âmbito (constrangimento explícito de M22 E M23); nenhum novo worker,
  execution class, ou capability foi adicionado nesta missão.
- **Desfasamento pré-existente entre `remote_dispatch_timeout` (300s, LUNA)
  e `timeout 600` (wrapper)** — achado do verifier, herdado de M22, não
  novo em M23: um job entre 300-600s expira do lado LUNA/SSH antes do
  wrapper remoto terminar, sendo tratado como estado desconhecido local
  enquanto o `sd-cli` continua a correr no UM790. Irrelevante para a
  segurança do GC (limiar de 6h ≫ 600s, confirmado seguro nesta missão),
  mas M23 tocou precisamente a zona timeout/cancel/GC sem reconciliar os
  dois valores — fica registado para uma futura calibração, não corrigido
  aqui (mudar o timeout de M22 estaria fora do âmbito de hardening desta
  missão).
- **Nonce visível via `ps` remoto enquanto a conta partilhada existir** —
  `dispatch_image_job()` passa o nonce como argv ao `job_wrapper.sh`; um
  processo colocalizado na UM790 (relevante só enquanto a conta continuar
  `erico`, partilhada) veria o nonce em `ps`. Não é uma chave HMAC, é um
  token anti-mistura — a integridade final assenta em sha256/tamanho
  recalculados localmente após download, não na confidencialidade do
  nonce. Higiene, documentada, não corrigida.
