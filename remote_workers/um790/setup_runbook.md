# Runbook: conta dedicada de worker MEDIA no UM790 (M22)

## Estado actual (gap conhecido, documentado, não corrigido nesta missão)

A conta usada hoje pelo protótipo e pelo worker adapter (`erico@um790`, via o
alias SSH `um790`) é a conta pessoal completa do utilizador na segunda
máquina: `uid=1000`, grupos `sudo,docker,libvirt,kvm,video,render,godbot,ollama`,
e `sudo -n -l` devolve `(ALL : ALL) ALL` — sudo passwordless total.

Isto viola directamente o requisito REMOTE ACCOUNT do brief M22 (dedicada,
não-root, sem sudo, sem grupos privilegiados, restrita ao workload MEDIA).
Decisão explícita do utilizador (2026-09-19, via `AskUserQuestion`): não
provisionar uma conta nova automaticamente nesta sessão — documentar o gap e
fornecer este runbook para execução manual e revista pelo próprio utilizador.

O software LUNA (`agent/remote_worker.py`) foi construído para ser seguro
independentemente da conta usada (confinamento de path, validação de
envelope, verificação de resultado, gate de capacidades) — mas a superfície
de ataque REAL de "worker comprometido" inclui hoje "atacante ganha root no
UM790 via a própria conta usada pelo job", porque não há isolamento de
privilégio nenhum a proteger contra isso. Ver LIMITATIONS em
`docs/LUNA-REMOTE-WORKER-SECURITY.md`.

## O que este runbook faz (quando executado manualmente pelo utilizador)

Cria uma conta `luna-media` dedicada no UM790: sem sudo, sem grupos
privilegiados (só o necessário para correr `sd-cli`), shell restrito, chave
SSH própria (nunca reutiliza `~/.ssh/id_ed25519` do utilizador), e HOME
isolado só com `media/sd.cpp/`.

**Este script NÃO foi executado por mim.** Não toquei em contas, grupos, sudoers
nem chaves SSH do UM790 nesta sessão — só leitura (`whoami; id; sudo -n -l`)
durante o preflight. Revê o script abaixo antes de correr.

```bash
#!/usr/bin/env bash
# Correr NO UM790 (ssh um790, depois colar/copiar este script), com a conta
# actual (erico, que tem sudo). Idempotente na medida do razoável.
set -euo pipefail

USER_NAME="luna-media"
HOME_DIR="/home/${USER_NAME}"

if ! id "$USER_NAME" &>/dev/null; then
    sudo useradd --create-home --home-dir "$HOME_DIR" --shell /usr/bin/bash \
        --comment "LUNA remote MEDIA worker (M22)" "$USER_NAME"
fi

# grupos: SÓ os necessários para sd-cli (Vulkan/GPU). Ajustar conforme o
# stack real (video/render cobrem /dev/dri; nunca docker/libvirt/kvm/sudo).
sudo usermod -aG video,render "$USER_NAME"

# sem sudo: confirmar que NÃO está no grupo sudo/wheel e sem entrada em
# /etc/sudoers.d/
sudo gpasswd -d "$USER_NAME" sudo 2>/dev/null || true

# chave SSH dedicada — gerar NO PORTÁTIL, nunca reutilizar a chave pessoal:
#   ssh-keygen -t ed25519 -f ~/.ssh/luna_um790_media -C "luna-media-worker" -N ""
# depois copiar a PÚBLICA para o UM790:
sudo -u "$USER_NAME" mkdir -p "$HOME_DIR/.ssh"
sudo -u "$USER_NAME" bash -c "cat >> $HOME_DIR/.ssh/authorized_keys" <<'EOF'
# colar aqui o conteúdo de ~/.ssh/luna_um790_media.pub (gerado no portátil)
EOF
sudo chmod 700 "$HOME_DIR/.ssh"
sudo chmod 600 "$HOME_DIR/.ssh/authorized_keys"
sudo chown -R "$USER_NAME:$USER_NAME" "$HOME_DIR/.ssh"

# workload: cópia (não move) do stack sd.cpp actual para o novo HOME.
sudo -u "$USER_NAME" mkdir -p "$HOME_DIR/media"
sudo rsync -a --chown="$USER_NAME:$USER_NAME" ~/media/sd.cpp/ "$HOME_DIR/media/sd.cpp/"
sudo -u "$USER_NAME" mkdir -p "$HOME_DIR/media/sd.cpp/jobs"

echo "Conta $USER_NAME criada. Próximos passos manuais:"
echo "1. gerar chave dedicada no portátil e colar a pública acima"
echo "2. actualizar ~/.ssh/config (portátil): novo Host um790-media com User=$USER_NAME IdentityFile=~/.ssh/luna_um790_media"
echo "3. actualizar remote_workers/registry.json: ssh_alias -> um790-media"
echo "4. testar: ssh um790-media 'whoami; id; sudo -n -l' (deve falhar/vazio para sudo)"
```

## Depois de correr

1. Confirmar `sudo -n -l` na nova conta falha (sem sudo).
2. Confirmar `ssh um790-media` não obtém shell interactivo além do necessário
   (opcionalmente restringir `authorized_keys` com `command="..."` forçado ao
   `job_wrapper.sh`, para eliminar shell arbitrário por completo — recomendado
   mas fora do âmbito automatizado deste runbook).
3. Actualizar `remote_workers/registry.json` (`ssh_alias`) e `~/.ssh/config`
   (novo `Host um790-media`, chave dedicada, mesmo pinning de host-key da
   entrada `um790` existente — o host-key da MÁQUINA não muda, só o utilizador).
4. Correr `ai doctor` / os testes de saúde do worker para confirmar a nova
   conta responde ao handshake de protocolo.
