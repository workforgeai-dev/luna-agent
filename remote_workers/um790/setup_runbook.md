# Runbook: conta dedicada de worker MEDIA no UM790 (M22 → M23)

## Estado (2026-09-20, M23.1) — PROVISIONADO E VALIDADO

Aplicado por SSH (conta `erico`, sudo). `luna-media` criado (uid 1001, grupos SÓ
`video,render`, sem sudo), staging `/home/luna-media/media/sd.cpp` (jobs/ 700),
chave dedicada `~/.ssh/luna_um790_media`, alias `um790-media` (o alias `um790`=erico
ficou INTACTO), `enable-linger`. Gates ao vivo: `compliant=True`, `health=True`,
`gate approved=True`; E2E real gerou 512×512 em 11.7s (sha256 ponta-a-ponta OK, PIL
decode OK); 127 testes + benchmark M23 12/12. `AI_REMOTE_EXECUTION` fica **OFF** —
o interruptor final é do operador. Backups + CHANGELOG em `backups/<ts>/`.

**Duas divergências deliberadas deste runbook (com motivo):**
1. **`command=`/entrypoint (passos 5-6) NÃO aplicado.** Provado empiricamente que
   quebra o protocolo: o `dispatch`/`fetch`/`health`/`compliance`/`gc`/`cancel` usam
   o canal SSH para ~8 comandos distintos (echo, id, awk, mkdir, `scp -t`, `scp -f`,
   stat, rm, find, cat, kill) — um `command=` forçado só deixa passar `bash
   job_wrapper.sh` (health devolve vazio, scp dá `Connection closed`). O isolamento
   PRIMÁRIO é a conta DAC (como esta secção do runbook já define); o reforço aplicado
   é flags `no-agent-forwarding,no-port-forwarding,no-X11-forwarding,no-user-rc,no-pty`
   + `systemd-run` cgroups + staging 700 + StrictHostKeyChecking + chave dedicada.
2. **Modelo NÃO por ACL dentro do home do erico (passo 12), mas por cópia restrita em
   `/srv/luna-media/models/`.** Dar `x` de traverse a `/home/erico` expunha ficheiros
   world-readable do erico (ex.: `.bashrc`) ao worker — viola "sem acesso aos dados
   pessoais de erico". Um primeiro hardlink resolvia o traverse mas partilhava o inode
   com o ficheiro do erico (world-readable, owner erico). Solução final: **cópia
   independente** `root:luna-media 640` (só luna-media lê; não escreve — root é dono;
   erico nem lê a cópia). Custa ~2GB, mas o ficheiro do erico fica 100% intacto e o
   least-privilege é limpo. Wrapper do luna-media `-m` aponta para /srv; o wrapper do
   erico NÃO é tocado (continua a apontar para /home/erico/media/ComfyUI/...).

---

## Estado anterior (M22/M23, histórico) — não provisionado, gate a bloquear

A conta usada hoje pelo alias SSH `um790` é a conta pessoal completa do
utilizador: `uid=1000`, grupos `erico,adm,cdrom,sudo,dip,video,plugdev,kvm,
render,lxd,docker,ollama,godbot,libvirt`, `sudo -n -l` devolve
`(ALL : ALL) ALL` — sudo passwordless total. Confirmado de novo no preflight
M23 (2026-09-20), idêntico ao achado de M22 — nada mudou nesta conta.

`remote_workers/registry.json` já declara `expected_user: "luna-media"` e
`forbidden_groups` (sudo/wheel/admin/adm/root/docker/libvirt/kvm/lxd).
`agent/remote_worker.py::check_worker_compliance()` lê a conta REAL via SSH
(`id -un; id -Gn; sudo -n -l`) a cada dispatch e compara — como a conta real
continua a ser `erico`, `remote_worker_gate()` REJEITA sempre produção contra
este worker até este runbook ser executado e o registry apontar para a conta
nova. Confirmado ao vivo nesta missão:

```
compliance: ComplianceResult(compliant=False, actual_user='erico',
  actual_groups=[... 'sudo', 'docker', 'kvm', 'libvirt', 'lxd' ...],
  sudo_present=True,
  reasons=["conta actual ('erico') difere da esperada ('luna-media')",
           "conta pertence a grupos proibidos: [...]",
           "sudo passwordless disponível para esta conta — não aceite para produção"])
gate: GateResult(approved=False, reasons=[...])
```

**Este runbook não foi executado por mim.** Só leitura (`id`, `sudo -n -l`,
`command -v bwrap/firejail/systemd-run/unshare`, `free -h`, `nproc`,
`systemctl --user status`) durante os preflights M22/M23 — nunca escrita em
contas, grupos, sudoers, chaves SSH, systemd units, ou firewall do UM790. O
operador tem de executar e revistar cada passo abaixo deliberadamente.

Ver `docs/LUNA-UM790-SECURE-WORKER-SETUP.md` para o modelo de confiança
completo depois de aplicado; ver `docs/LUNA-REMOTE-WORKER-SECURITY.md` para o
threat model do protocolo (que já assume uma conta comprometida como pior
caso, independentemente deste runbook).

## Mecanismo de isolamento escolhido (achado do preflight M23)

`bwrap`/`firejail` **não estão instalados** no UM790 (`command -v` vazio para
ambos). `unshare` (util-linux) está presente mas construir um jail de
namespaces/mounts à mão arrisca partir o acesso GPU/Vulkan que o sd-cli
precisa (`/dev/dri`, possivelmente `/dev/kfd`) — nunca testado sem ele, e o
brief M23 proíbe explicitamente "build a custom sandbox" / fingir
contentorização sem privilégio efectivamente removido.

**Decisão**: isolamento PRIMÁRIO = separação DAC por conta Unix dedicada
(este runbook) — mecanismo mais simples, determinístico, sem dependências
novas. Isolamento SECUNDÁRIO = `systemd-run --user --scope` com limites de
memória/CPU/processos, já confirmado a funcionar HOJE no UM790 sem qualquer
provisionamento (`systemd-run --user --scope -p MemoryMax=200M echo test`
sucedeu, `systemctl --user status` mostra uma instância activa) — já
aplicado em `remote_workers/um790/job_wrapper.sh` v3, independente deste
runbook. Um jail de namespaces/mounts fica documentado como reforço
OPCIONAL para o operador que queira ir mais longe (secção final), nunca
como requisito nem como algo que o LUNA finge ter aplicado.

---

## 1. Conta não-root dedicada

```bash
# NO UM790, com a conta actual (erico, que tem sudo):
sudo useradd --create-home --home-dir /home/luna-media --shell /usr/bin/bash \
    --comment "LUNA remote MEDIA worker (M23)" luna-media
```

**Verificação:**
```bash
id luna-media   # uid/gid próprios, shell /usr/bin/bash
```

## 2. Sem sudo

```bash
sudo gpasswd -d luna-media sudo 2>/dev/null || true
sudo gpasswd -d luna-media wheel 2>/dev/null || true
# confirmar que não há entrada dedicada em /etc/sudoers.d/
sudo grep -rl luna-media /etc/sudoers.d/ 2>/dev/null && echo "REMOVER ESTA ENTRADA MANUALMENTE"
```

**Verificação (tem de falhar/pedir password, NUNCA `(ALL : ALL) ALL`):**
```bash
sudo -u luna-media sudo -n -l
# esperado: "sudo: a password is required" ou "not allowed" — nunca uma lista de comandos
```

## 3. Sem grupos desnecessários

```bash
# SÓ os necessários para sd-cli (Vulkan/GPU). Ajustar conforme o stack real
# (video/render cobrem /dev/dri) — NUNCA docker/libvirt/kvm/sudo/adm/lxd.
sudo usermod -G video,render luna-media   # -G substitui TODOS os grupos secundários
```

**Verificação:**
```bash
id -Gn luna-media
# esperado: "luna-media video render" — nada de sudo/docker/libvirt/kvm/lxd/adm
```

## 4. Chave SSH dedicada (nunca reutilizar a chave pessoal)

```bash
# NO PORTÁTIL (nunca no UM790):
ssh-keygen -t ed25519 -f ~/.ssh/luna_um790_media -C "luna-media-worker" -N ""
```

**Verificação:**
```bash
diff ~/.ssh/luna_um790_media ~/.ssh/id_ed25519 2>/dev/null && echo "ERRO: mesma chave — abortar"
```

## 5. `authorized_keys` restrito (forçado ao entrypoint do worker)

```bash
# NO UM790, como luna-media (ou via sudo -u luna-media):
sudo -u luna-media mkdir -p /home/luna-media/.ssh
sudo -u luna-media bash -c 'cat >> /home/luna-media/.ssh/authorized_keys' <<'EOF'
command="bash /home/luna-media/media/sd.cpp/job_wrapper.sh $SSH_ORIGINAL_COMMAND",no-agent-forwarding,no-port-forwarding,no-pty,no-user-rc,no-X11-forwarding ssh-ed25519 AAAA...COLAR_A_CHAVE_PUBLICA... luna-media-worker
EOF
sudo chmod 700 /home/luna-media/.ssh
sudo chmod 600 /home/luna-media/.ssh/authorized_keys
sudo chown -R luna-media:luna-media /home/luna-media/.ssh
```

`command="..."` força QUALQUER comando recebido por esta chave a executar
`job_wrapper.sh` (com os argumentos originais anexados via
`$SSH_ORIGINAL_COMMAND`) — mesmo que `dispatch_image_job()` tente enviar
outra coisa, o servidor SSH nunca executa nada além do wrapper. Isto é mais
forte do que confiar só no cliente para nunca pedir outro comando.

> **Nota de compatibilidade**: `agent/remote_worker.py` hoje invoca
> explicitamente `bash <remote_dir>/job_wrapper.sh <job_id> <nonce> <steps>`
> (nunca um comando livre) — com `command="..."` forçado, o `$SSH_ORIGINAL_COMMAND`
> completo (que já É essa invocação) fica anexado; testar com um dispatch
> real após aplicar este passo, porque a sintaxe exacta de forwarding de
> argumentos pode exigir ajuste (`command="bash .../job_wrapper.sh $SSH_ORIGINAL_COMMAND"`
> duplica o binário no início se o cliente já enviar `bash job_wrapper.sh ...`
> — a forma correcta é ignorar o comando do cliente e usar SÓ os argumentos:
> `command="/home/luna-media/media/sd.cpp/entrypoint.sh"` com um
> `entrypoint.sh` fino que valida `$SSH_ORIGINAL_COMMAND` e invoca o wrapper
> — ver secção 6).

## 6. Entrypoint forçado (onde praticável)

```bash
cat > /home/luna-media/media/sd.cpp/entrypoint.sh <<'EOF'
#!/usr/bin/env bash
# Só aceita EXACTAMENTE: bash <remote_dir>/job_wrapper.sh <job_id> <nonce> <steps>
# Qualquer outra coisa em $SSH_ORIGINAL_COMMAND é rejeitada — elimina shell
# arbitrário mesmo que o cliente SSH seja comprometido.
set -euo pipefail
read -ra ARGS <<< "${SSH_ORIGINAL_COMMAND:-}"
if [ "${#ARGS[@]}" -ne 4 ] || [ "${ARGS[0]}" != "bash" ] || \
   [[ "${ARGS[1]}" != */job_wrapper.sh ]]; then
    echo "WRAPPER_ERROR: comando não permitido" >&2
    exit 2
fi
exec bash "${ARGS[1]}" "${ARGS[2]}" "${ARGS[3]}"
EOF
chmod +x /home/luna-media/media/sd.cpp/entrypoint.sh
# authorized_keys aponta para ESTE entrypoint, não para job_wrapper.sh directo:
#   command="/home/luna-media/media/sd.cpp/entrypoint.sh",no-agent-forwarding,...
```

**Verificação:**
```bash
ssh -i ~/.ssh/luna_um790_media um790-media "id; whoami"
# esperado: "WRAPPER_ERROR: comando não permitido" — nunca um shell
```

## 7. Sem agent forwarding / 8. Sem port forwarding / 9. Sem login interactivo

Já cobertos pelas flags em `authorized_keys` (passo 5):
`no-agent-forwarding,no-port-forwarding,no-pty,no-user-rc,no-X11-forwarding`.

**Verificação:**
```bash
ssh -A -i ~/.ssh/luna_um790_media um790-media 'echo test'        # deve falhar (entrypoint rejeita)
ssh -L 9999:localhost:22 -i ~/.ssh/luna_um790_media um790-media  # deve recusar o forwarding
ssh -t -i ~/.ssh/luna_um790_media um790-media                    # sem pty — sem shell interactivo
```

## 10-11. Directório de staging e ownership dedicados

```bash
sudo -u luna-media mkdir -p /home/luna-media/media/sd.cpp
sudo rsync -a --chown=luna-media:luna-media ~/media/sd.cpp/build ~/media/sd.cpp/job_wrapper.sh \
    /home/luna-media/media/sd.cpp/
sudo -u luna-media mkdir -p /home/luna-media/media/sd.cpp/jobs
sudo chmod 700 /home/luna-media/media/sd.cpp/jobs   # só luna-media lê/escreve
```

**Verificação:**
```bash
stat -c "%U:%G %a" /home/luna-media/media/sd.cpp/jobs
# esperado: "luna-media:luna-media 700"
```

## 12. Permissões mínimas para MEDIA

O modelo (`v1-5-pruned-emaonly-fp16.safetensors`, hoje em
`/home/erico/media/ComfyUI/models/checkpoints/`) fica FORA do HOME de
`luna-media` — dar acesso de LEITURA apenas, nunca copiar para dentro (evita
duplicar ~2GB e mantém o ownership original):

```bash
sudo setfacl -m u:luna-media:r /home/erico/media/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors
sudo setfacl -m u:luna-media:x /home/erico/media/ComfyUI /home/erico/media/ComfyUI/models /home/erico/media/ComfyUI/models/checkpoints
```

**Verificação:**
```bash
sudo -u luna-media test -r /home/erico/media/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors && echo OK
sudo -u luna-media test -r /home/erico/.ssh/id_ed25519 2>&1        # tem de FALHAR
sudo -u luna-media test -r /home/erico/media/godbot 2>&1           # tem de FALHAR (se existir)
```

## 13. Limites de recursos

`job_wrapper.sh` v3 já aplica `systemd-run --user --scope -p MemoryMax=8G
-p CPUQuota=800% -p TasksMax=64` — funciona igualmente sob `luna-media` (é
um mecanismo por-utilizador, não depende de privilégio). Confirmar depois de
migrar a conta:

```bash
sudo -u luna-media systemd-run --user --scope -p MemoryMax=200M echo test
# esperado: sucesso, "test" impresso — se falhar, o lingering do systemd
# --user pode não estar activo para esta conta nova:
sudo loginctl enable-linger luna-media
```

## 14. Restrições de filesystem (onde praticável)

Reforço OPCIONAL — não bloqueante para produção, mas reduz ainda mais a
superfície caso a conta seja comprometida:

```bash
# bind-mount --read-only do resto do disco não é praticável sem reiniciar
# sessões existentes; a alternativa realista e não-disruptiva é confiar nas
# permissões DAC (passos 1-3, 12) + ACL explícitas (passo 12) — já reduz o
# acesso a "só o modelo, leitura, mais o próprio HOME". Para quem quiser ir
# mais longe: `unshare --mount --map-root-user` dentro do PRÓPRIO
# entrypoint.sh, montando um bind read-only do modelo e tmpfs para jobs/ —
# NÃO testado nesta missão (ver preflight M23: bwrap/firejail ausentes,
# construir isto à mão arrisca partir o acesso Vulkan sem forma de testar
# aqui). Só recomendado se o operador conseguir validar manualmente que o
# sd-cli continua a aceder à GPU depois de aplicado.
```

## 15. Ciclo de vida do serviço do worker

O worker não corre como daemon — é invocado sob-procura via SSH
(`command=` do passo 5/6), um processo por job, sempre limitado por
`timeout 600` no wrapper. Não há serviço persistente a gerir. Para reiniciar
o "worker" na prática: nada a reiniciar (stateless entre jobs); para
suspender temporariamente aceitação de jobs, remover/comentar a entrada em
`authorized_keys` (passo 5) — o SSH passa a recusar a ligação, `check_worker_health()`
reporta `reachable=False`.

## 16. Rotação de chave

```bash
# gerar nova chave (passo 4), adicionar SEGUNDA entrada em authorized_keys
# (mesmas flags, mesmo command=) ANTES de remover a antiga — evita downtime:
ssh-keygen -t ed25519 -f ~/.ssh/luna_um790_media_v2 -C "luna-media-worker-v2" -N ""
# adicionar a pública nova a authorized_keys (passo 5), testar, só depois
# remover a linha da chave antiga e apagar ~/.ssh/luna_um790_media{,.pub}.
```

## 17. Revogação

```bash
# revogação imediata (sem esperar rotação): remover a entrada de
# authorized_keys inteira. SSH passa a recusar já na próxima tentativa,
# sem esperar TTL/cache nenhum (nunca há cache de autenticação neste desenho).
sudo -u luna-media sed -i '/luna-media-worker/d' /home/luna-media/.ssh/authorized_keys
```

## 18. Rollback / remoção completa

```bash
# reverter para o estado pré-M23 (worker desligado, nada a apontar para
# luna-media): no portátil, editar remote_workers/registry.json de volta
# para "ssh_alias": "um790" (ou remover expected_user, o que faz o gate
# falhar fechado, nunca reabrir silenciosamente para a conta pessoal).
# No UM790, para remover a conta por completo:
sudo loginctl disable-linger luna-media 2>/dev/null || true
sudo userdel -r luna-media   # -r remove o HOME também
sudo setfacl -x u:luna-media /home/erico/media/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors
```

---

## Depois de aplicar todos os passos: ligar o worker em produção

1. Actualizar `~/.ssh/config` (portátil): novo `Host um790-media` com
   `HostName` igual ao de `um790` (mesma máquina), `User luna-media`,
   `IdentityFile ~/.ssh/luna_um790_media`, MESMO pinning de host-key da
   entrada `um790` já existente (a chave do HOST não muda, só o utilizador).
2. Actualizar `remote_workers/registry.json`: `"ssh_alias": "um790-media"`
   (mantém `"expected_user": "luna-media"`, já correcto).
3. Confirmar compliance ao vivo (script Python, sem tocar em `AI_REMOTE_EXECUTION`):
   ```python
   from pathlib import Path
   from agent import remote_worker as rw
   worker = rw.load_worker_config(Path("remote_workers/registry.json"), "UM790")
   print(rw.check_worker_compliance(worker, connect_timeout=10))
   # esperado: ComplianceResult(compliant=True, actual_user='luna-media', ...)
   ```
4. Só depois disto reportar `compliant=True`, `AI_REMOTE_EXECUTION=1` volta a
   permitir dispatch real (o gate deixa de bloquear por esta razão — as
   restantes condições do gate, saúde/capability/recursos, continuam a
   aplicar-se normalmente).
5. Correr `python -m tests.benchmark_m23_worker_hardening --live` com
   `AI_REMOTE_EXECUTION=1` para confirmar a categoria B passa a reportar a
   conta CONFORME (hoje reporta correctamente NÃO CONFORME).
