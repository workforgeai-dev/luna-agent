# LUNA UM790 — Secure Worker Setup (missão M23)

> ## ⛔ DOCUMENTO HISTÓRICO — M23.2 retirou esta capacidade
>
> O worker MEDIA do UM790 **não faz parte do runtime activo** desde 2026-09-21.
> A conta `luna-media` continua a existir na máquina, sem privilégios e sem
> consumidor; nada no core a contacta. Este runbook descreve como o worker foi
> construído e endurecido — é referência de restauro e de threat model, não
> instruções a aplicar hoje. Ver `docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`.

Documento operacional de referência para o worker remoto UM790
(`execution_class=MEDIA`, geração de imagem via sd.cpp). Complementa
`docs/LUNA-REMOTE-WORKER-SECURITY.md` (threat model completo, histórico
M22→M23) com o estado final consolidado, de ponta a ponta, num único lugar
para o operador consultar antes/depois de aplicar o runbook.

## Modelo de confiança final

```
LUNA -> AUTENTICA O WORKER -> AUTORIZA UM JOB MEDIA ESTREITO -> ENVIA O
MÍNIMO NECESSÁRIO -> WORKER EXECUTA EM AMBIENTE RESTRITO -> WORKER DEVOLVE
UM RESULTADO AUTENTICADO -> LUNA VERIFICA LOCALMENTE -> LUNA DECIDE.
```

O worker **nunca** é uma autoridade: nunca declara as suas próprias
capacidades (configuradas em `remote_workers/registry.json`, lidas só daí),
nunca decide o que lhe é permitido, e um resultado nunca é aceite só porque
o SSH teve sucesso. A conta remota **nunca** é um administrador implícito —
mesmo com a conta dedicada aplicada, o worker continua sem sudo, sem
grupos privilegiados, sem shell arbitrário.

## Conta dedicada

**Estado actual: NÃO PROVISIONADA.** A conta real usada pelo alias SSH
`um790` continua a ser `erico` (pessoal, com sudo passwordless e grupos
`docker,libvirt,kvm,lxd,adm`) — confirmado de novo nesta missão, sem
mudanças desde M22. `remote_workers/registry.json` já declara a conta
ESPERADA (`"expected_user": "luna-media"`) e os grupos proibidos, mas isto é
CONFIGURAÇÃO, não facto — a conta real continua a existir e a ser diferente.

`agent/remote_worker.py::check_worker_compliance()` compara as duas coisas
a cada dispatch de produção; hoje falha sempre, correctamente:

```
compliant=False, actual_user='erico',
reasons=["conta actual ('erico') difere da esperada ('luna-media')",
         "conta pertence a grupos proibidos: ['adm','docker','kvm','libvirt','lxd','sudo']",
         "sudo passwordless disponível para esta conta — não aceite para produção"]
```

O runbook completo (18 passos numerados, com comando de verificação exacto
para cada um) está em `remote_workers/um790/setup_runbook.md`. Resumo dos
passos: conta não-root dedicada → sem sudo → sem grupos desnecessários →
chave SSH própria → `authorized_keys` restrito (flags `no-agent-forwarding,
no-port-forwarding,no-pty,no-user-rc,no-X11-forwarding` + `command=`
forçado) → entrypoint que valida o comando recebido → directório de staging
dedicado (`chmod 700`) → ACL de leitura só ao ficheiro do modelo → limites
de recursos (`systemd-run --user`, já validado a funcionar sob QUALQUER
conta) → rotação/revogação/rollback documentados.

Depois de aplicado: actualizar `~/.ssh/config` (novo `Host um790-media`),
`remote_workers/registry.json` (`ssh_alias` → `um790-media`), e confirmar
`check_worker_compliance()` reporta `compliant=True` antes de considerar o
worker pronto para produção.

## Modelo de privilégio

Com a conta dedicada aplicada: `uid` próprio, sem entrada em nenhum
`sudoers`, grupos limitados a `video,render` (acesso GPU, nada mais), HOME
próprio contendo só `media/sd.cpp/` (binário + jobs/), acesso de LEITURA
(ACL, não cópia) ao ficheiro do modelo fora do HOME. Sem acesso a: dados
pessoais do utilizador, código-fonte do LUNA, chaves SSH privadas, outros
projectos, dados de browser, credenciais cloud, socket Docker, gestão
libvirt, filesystem arbitrário do host. Testado explicitamente no runbook
(secção 12: `test -r` a ficheiros que DEVEM falhar).

## Identidade SSH

Host pinned criptograficamente (`~/.ssh/config`, `StrictHostKeyChecking=yes`,
`UserKnownHostsFile` isolado, `HostKeyAlgorithms ssh-ed25519`), fingerprint
`SHA256:DXkKcVtXtzkmHB3MQ0i7BZgKGiu5TEhHJvA7OA5vbd4` — a máquina não muda
entre `um790` e `um790-media`, só a conta. Chave de cliente DEDICADA
(`~/.ssh/luna_um790_media`, nunca a chave pessoal), gerada no portátil,
rotação/revogação documentadas no runbook (secções 16-17).

## Isolamento

Ver `docs/LUNA-REMOTE-WORKER-SECURITY.md#isolation-m23-gap-2` para o
raciocínio completo. Resumo: `bwrap`/`firejail` ausentes no UM790 — isolamento
primário = separação DAC por conta dedicada (acima), isolamento secundário,
JÁ APLICADO independentemente da conta = `systemd-run --user --scope` com
`MemoryMax=8G`, `CPUQuota=800%`, `TasksMax=64` em `job_wrapper.sh` v3,
confirmado ao vivo nesta sessão (dispatch real, resource-limited, sem
quebrar Vulkan). Nunca um sandbox de namespaces construído à mão — nem
`unshare` nem contentorização retendo privilégio de host são apresentados
como isolamento real.

## Staging

`{remote_dir}/jobs/` (`~/media/sd.cpp/jobs/` hoje; `/home/luna-media/
media/sd.cpp/jobs/` após o runbook) — `chmod 700`, ownership exclusivo da
conta do worker. Cada job usa exactamente `{job_id}.prompt.txt`,
`{job_id}.png`, `{job_id}.pid`, nomes SEMPRE derivados de `job_id`
hex16-validado, nunca um argumento livre. `cleanup_remote_job()` remove os
3 ficheiros do job actual após sucesso/falha verificados;
`gc_remote_staging()` (ver abaixo) faz varredura periódica dos
abandonados.

## Protocolo

`bash job_wrapper.sh <job_id_hex16> <nonce_hex32> <steps>` — argv fixo,
nunca uma string de shell. `job_id`/`nonce` gerados por
`secrets.token_hex`, validados por regex em AMBOS os lados (LUNA antes de
despachar, wrapper antes de executar — defesa em profundidade através da
fronteira de rede). `protocol_version` verificado no handshake de saúde
(`LUNA_WORKER_OK:<protocolo>:<uptime>`) antes de qualquer dispatch.

## Nonce e defesa de replay

`job_wrapper.sh` v3 ecoa o nonce recebido no marcador final:
`WRAPPER_DONE:<nonce>:<sha256>:<size>`. `dispatch_image_job()` e
`fetch_and_verify_image()` comparam AMBOS o nonce ecoado com o enviado —
mismatch é rejeição explícita (`[REMOTE_FAILED:NONCE_MISMATCH]`), nunca
silenciosa. Um resultado só é aceite como final depois de TODOS os checks
passarem E não constar já de um ledger local
(`AgentConfig.remote_ledger_path`, JSON, escrita atómica) — chave
`worker_id:job_id:nonce`. Um segundo "resultado" idêntico é sempre
rejeitado (`[REMOTE_FAILED:REPLAY]`), cobrindo replay entre jobs, dupla
aceitação do mesmo resultado, e reconfirmação por resume/migração de um
checkpoint antigo.

## Garbage collection

`gc_remote_staging(worker, older_than_s=21600, ...)` — varredura por IDADE
(`find ... -mmin +360 -delete`), nunca por job_id; sem componente vindo de
um job individual no comando. `-maxdepth 1`/`-type f` impedem descida a
subdiretórios ou apagar através de um symlink. Limiar por omissão (6h) bem
acima do pior caso possível de duração de job (`dispatch_timeout`=300s,
`timeout 600` no wrapper) — estruturalmente impossível apagar um job
activo. Invocação standalone (nunca automática dentro do dispatch);
recomenda-se um `systemd timer`/cron no UM790, ou execução manual periódica
via este módulo.

## Timeout e cancelamento

Timeout do dispatch (`dispatch_timeout`, LUNA) nunca implica ausência de
efeito remoto — classificado `[REMOTE_FAILED:TIMEOUT_UNKNOWN]`,
`select_repair()` sempre `ESCALATE`, nunca retry cego.
`cancel_remote_job()` — cancelamento autenticado: lê o pidfile do job,
confirma via `/proc/<pid>/cmdline` remoto que o PID corresponde MESMO a
este job_id, envia `SIGTERM` ao grupo de processos, confirma morte dentro
de uma janela de graça, escala para `SIGKILL` se necessário. Só devolve
`CANCELLED` com confirmação real; caso contrário `UNKNOWN`, nunca inferido.

## Limites de recursos

`systemd-run --user --scope -p MemoryMax=8G -p CPUQuota=800% -p
TasksMax=64` em `job_wrapper.sh` v3 — funciona sob qualquer conta Unix
(confirmado sob `erico`, deve funcionar igualmente sob `luna-media` depois
do runbook; `sudo loginctl enable-linger luna-media` pode ser necessário
para manter a instância `systemd --user` viva sem sessão interactiva). Sem
`systemd-run` disponível, o wrapper corre sem limites e avisa
explicitamente (`WRAPPER_WARN`) — nunca finge um limite não aplicado.

## Acesso de rede

O worker MEDIA não precisa de rede de saída (inferência local, modelo já em
disco). Não aplicado nesta sessão (exigiria firewall no UM790); recomendado
no runbook como reforço pós-conta-dedicada (`IPAddressDeny=any` ou regra
`nft`/`iptables` escopada ao UID de `luna-media`).

## Segredos

`job_wrapper.sh` v3 remove (`unset`) nomes de variável conhecidos como
sensíveis (chaves SSH, tokens cloud/CI, credenciais Docker) antes de
invocar o sd-cli — defesa em profundidade, não um ambiente hermético
(`env -i` foi deliberadamente evitado para não arriscar quebrar variáveis
de driver Vulkan/DRI não testadas sem elas). Nenhuma chave privada, `.env`,
ou credencial tem caminho de transferência para o worker — só o ficheiro de
prompt (texto validado) é enviado.

## Saúde operacional

`check_worker_health()` — handshake determinístico, nunca texto livre
aceite como "saudável": alcançabilidade, identidade SSH (pinned),
compatibilidade de protocolo, uptime (para detecção de restart).
`check_worker_compliance()` — conta/grupos/sudo, verificado a cada dispatch
de produção, nunca cacheado como facto permanente. Nenhum destes é polling
contínuo — só corre quando um dispatch MEDIA é efectivamente considerado.

## Gate de produção

`remote_worker_gate()` exige, simultaneamente, para aprovar QUALQUER
dispatch: `remote_execution_enabled=True`, worker registado e `enabled`,
`execution_class`/`capability` permitidas, saúde verificada e saudável,
**compliance verificada e conforme** (M23), headroom de recursos mínimo.
Qualquer requisito desconhecido (`health=None`, `compliance=None`) nunca é
tratado como aprovação implícita. Aprendizagem de placement (M20/M21) nunca
é sequer consultada antes deste gate aprovar — histórico nunca ultrapassa
segurança/recursos actuais.

**`remote_execution_enabled=False` é o valor por omissão** (`AI_REMOTE_EXECUTION`
não definida, ou definida a qualquer valor diferente de `"1"`). Neste
estado: `image_generate` nem é registada como tool, zero SSH é tentado a
partir do runtime, zero superfície de rede nova existe. Ligar exige uma
decisão explícita do operador (`AI_REMOTE_EXECUTION=1`) — e mesmo assim,
dispatch real continua bloqueado pelo compliance gate até a conta dedicada
existir.

## Resposta a incidentes

- **Suspeita de conta comprometida**: remover a linha de `authorized_keys`
  correspondente no UM790 (revogação imediata, secção 17 do runbook) —
  efectiva na próxima tentativa de ligação, sem TTL/cache.
- **Job preso/suspeito a correr**: `cancel_remote_job()` (autenticado por
  job_id, nunca um sinal cego); se `UNKNOWN` persistir, intervenção manual
  no UM790 via a conta administrativa (fora do LUNA).
- **Ficheiros órfãos acumulados**: `gc_remote_staging()` manual com um
  limiar mais agressivo (nunca `0`/negativo — rejeitado explicitamente).
- **Resultado suspeito de adulteração**: já rejeitado automaticamente
  (hash/tamanho/nonce/decodificação) — se algo chegar a `ArtifactStore`
  mesmo assim, tratar como incidente de integridade do pipeline, não do
  worker (reportar, nunca silenciar).
- **Rollback completo**: reverter `remote_workers/registry.json` para o
  `ssh_alias` anterior OU remover a entrada do worker (`enabled: false`);
  `userdel -r luna-media` no UM790 remove a conta por completo (secção 18
  do runbook).
