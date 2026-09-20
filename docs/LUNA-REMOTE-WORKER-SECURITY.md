# LUNA Secure Remote Worker Plane (missão M22)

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

**Gap conhecido, documentado, deliberadamente não corrigido nesta missão**:
a conta usada (`erico@um790`) é a conta pessoal completa do utilizador na
segunda máquina — `sudo -n -l` devolve `(ALL : ALL) ALL` (passwordless),
grupos incluem `docker,libvirt,kvm,sudo`. Isto viola directamente o
requisito REMOTE ACCOUNT do brief (conta dedicada, sem sudo, sem grupos
privilegiados). **Decisão explícita do utilizador** (2026-09-19, via
`AskUserQuestion`): documentar o gap + fornecer runbook para execução manual
futura, em vez de provisionar uma conta nova automaticamente nesta sessão
(acção com blast radius numa segunda máquina física, usando credenciais de
privilégio total). Ver `remote_workers/um790/setup_runbook.md`.

Consequência prática: hoje, um `sd-cli` comprometido (ex.: por uma
vulnerabilidade de parser em ffmpeg/imagem) herdaria os privilégios da conta
`erico`, incluindo sudo passwordless. O software LUNA foi construído para
ser seguro independentemente da conta (confinamento de path, validação de
envelope, verificação de resultado) — mas a superfície de "worker
comprometido" inclui hoje "atacante ganha root no UM790", o que uma conta
dedicada eliminaria.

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
determinístico: `bash job_wrapper.sh <job_id> <steps>` — argv fixo, sem
shell string.

**Simplificação documentada**: o `nonce` do envelope não é hoje ecoado pelo
worker nem verificado no retorno — o binding real do resultado ao job é feito
pelo caminho remoto derivado do `job_id` (hex aleatório, único por envelope)
mais o hash/tamanho declarados pelo wrapper na MESMA sessão SSH autenticada.
Suficiente para o modelo de ameaça actual (transporte SSH já autenticado);
o campo fica reservado para um protocolo v2 que o exija explicitamente.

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

## SECURITY

`tests/test_m22_security.py` — 35 vectores adversariais numerados (brief),
39 testes (vectores 1/20 com verificações extra, mais 3 testes dedicados ao
guard `_SSH_ALIAS_RE` acrescentado depois da sec-review). Métricas medidas
(nunca assumidas): **FALSE WORKER ACCEPTANCE = 0, FALSE RESULT ACCEPTANCE =
0**. Vector 21 (cancellation race) marcado N/A estrutural — dispatch
síncrono elimina essa classe de risco por desenho, não por falta de teste.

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

`tests/benchmark_remote_worker.py` — 12 categorias A-L. 12/12 OK
(categoria A é N/A por desenho — capacidade nova, sem local prévio para
comparar; categoria I é N/A por desenho — sem estado remoto intermédio).
Categoria B (execução real) corre com `--live` + `AI_REMOTE_EXECUTION=1`:
dispatch real contra UM790, imagem 512x512 gerada, verificada e limpa em
~11.5s (medido duas vezes nesta sessão). FALSE WORKER/RESULT ACCEPTANCE = 0.

## REGRESSION

`python -m pytest tests/ -q` → **1343 passed, 0 failed** (1258 pré-M22 + 85
novos: 46 unitários + 39 adversariais — inclui 3 testes adicionais para o
guard `_SSH_ALIAS_RE` acrescentado após a sec-review). `ai doctor` →
PLATAFORMA SAUDÁVEL, inalterado (M22 não adiciona nenhum check novo a
`agent/doctor.py` — health do worker é on-demand, não polling contínuo).
`AI_REMOTE_EXECUTION` fica a 0 por omissão: desligado, `image_generate` nem
existe no registo de tools.

## LIMITATIONS

- **Conta partilhada no UM790** (ver WORKER IDENTITY) — o gap mais
  significativo desta missão. Runbook fornecido, não executado.
- **Sem sandboxing do lado do worker** — `ffmpeg`/`sd-cli` continuam a
  correr com os privilégios da conta `erico`, sem `bwrap`/`firejail`;
  mitigação real ficaria do lado do runbook/infra, fora do âmbito de
  `agent/`.
- **Sem GC remoto automatizado** — `~/media/sd.cpp/jobs/` acumula ficheiros
  órfãos de execuções anteriores (confirmados durante o preflight: 5 pares
  prompt/png órfãos do protótipo, anteriores a M22). `cleanup_remote_job()`
  limpa o job actual em caso de sucesso/falha verificados, mas não faz
  varredura periódica. Recomendação documentada no runbook: `systemd timer`
  a limpar ficheiros com mais de 24h.
- **Nonce não verificado no retorno** — ver JOB PROTOCOL; binding real feito
  por job_id+hash, suficiente para o modelo de ameaça actual, não para um
  protocolo multi-worker futuro sem confiança de sessão SSH partilhada.
- **Janela TOCTOU entre `stat` remoto e `scp`** (achado da sec-review,
  corrigido parcialmente): `fetch_and_verify_image()` confirma o tamanho
  remoto real via `ssh ... stat` ANTES do download, para impedir um worker
  comprometido de declarar um tamanho pequeno no marcador `WRAPPER_DONE` e
  colocar um ficheiro muito maior no mesmo caminho (DoS de disco/rede). Fica
  uma janela estreita entre esse `stat` e o início do `scp` em que o
  ficheiro remoto podia mudar de novo — o hash/tamanho PÓS-download continua
  a apanhar isso e a apagar o resultado, pelo que o impacto residual é só
  uso transitório de disco/rede limitado a `max_output_bytes`, nunca bypass
  de integridade.
- **`ssh_alias` do registry validado por formato** (`^[A-Za-z0-9][A-Za-z0-9_.-]*$`,
  achado da sec-review) — impede um alias começado por "-" de ser
  interpretado pelo parser de opções do ssh/scp como uma flag adicional.
  Defesa em profundidade: só relevante se `remote_workers/registry.json` for
  alguma vez escrito por um caminho comprometido, não pelo modelo/prompt do
  utilizador nem pelo worker remoto.
- **`image_generate` lê `AgentConfig()` fresco do ambiente dentro de
  `run()`**, não recebe o objecto de configuração do runtime via
  `ToolContext` — mesma convenção pré-existente de `image_describe()`
  (`agent/mediatools.py`), não uma limitação nova de M22. Config definida
  só programaticamente (não por variável de ambiente) não propaga para a
  tool.
- **Cancelamento** continua ao mesmo grão cooperativo entre-passos que
  `media_convert`/`media_transcribe` já tinham — sem termination forçada a
  meio de um dispatch remoto síncrono (limitação pré-existente da
  plataforma, não nova nesta missão).
- **Só MEDIA/UM790** — CODE/DATA/OSINT/SECURITY remotos ficam fora de
  âmbito, dependentes de validação de segurança independente própria
  (constrangimento explícito do brief).
