#!/usr/bin/env bash
# LUNA M23 — wrapper de produção v3 para jobs MEDIA no UM790 (sd.cpp / sd-cli).
#
# Herda a v2 (M22): job_id hex16 validado aqui também (defesa em profundidade
# através da fronteira de rede), promptfile/outname derivados internamente —
# não existe caminho de argumento para escrever fora de jobs/.
#
# Novo em M23:
#   - nonce (hex32) recebido e ECOADO no marcador final — vínculo job/
#     resultado forte (GAP 3), nunca só job_id/caminho.
#   - pidfile por job_id, escrito ANTES de arrancar o sd-cli, com trap que
#     propaga TERM ao grupo de processos e limpa o pidfile na saída —
#     suporta cancel_remote_job() em agent/remote_worker.py.
#   - invocação do sd-cli sob `systemd-run --user --scope` com limites de
#     memória/CPU/processos, quando disponível (confirmado a funcionar no
#     UM790 sem qualquer provisionamento adicional). Sem systemd-run, corre
#     sem limites e avisa — nunca finge um limite que não foi aplicado.
#   - remove do ambiente variáveis conhecidas como sensíveis antes de
#     invocar o binário (defesa em profundidade; não é um ambiente
#     hermético — ver nota abaixo).
#
# Uso: job_wrapper.sh <job_id_hex16> <nonce_hex32> <steps 1..50>
set -euo pipefail

JOB_ID="${1:?job_id em falta}"
NONCE="${2:?nonce em falta}"
STEPS="${3:?steps em falta}"

if ! [[ "$JOB_ID" =~ ^[0-9a-f]{16}$ ]]; then
    echo "WRAPPER_ERROR: job_id inválido" >&2
    exit 2
fi
if ! [[ "$NONCE" =~ ^[0-9a-f]{32}$ ]]; then
    echo "WRAPPER_ERROR: nonce inválido" >&2
    exit 2
fi
if ! [[ "$STEPS" =~ ^[0-9]+$ ]] || [ "$STEPS" -lt 1 ] || [ "$STEPS" -gt 50 ]; then
    echo "WRAPPER_ERROR: steps fora do intervalo (1..50)" >&2
    exit 2
fi

# defesa em profundidade: nunca confiar que o ambiente de login não tem
# segredos (auditoria M23). NÃO usamos `env -i` (ambiente hermético): partir
# de um `env -i` não testado arriscava quebrar variáveis de driver
# Vulkan/DRI de que o sd-cli pode depender e que nunca foram testadas sem
# elas no UM790 real — risco maior do que o que resolve. Em vez disso,
# removemos só os nomes concretos que não fazem sentido nenhum para uma
# geração de imagem local.
for _v in SSH_AUTH_SOCK AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY GITHUB_TOKEN \
          GODBOT_TOKEN DOCKER_HOST KUBECONFIG NPM_TOKEN OPENAI_API_KEY \
          ANTHROPIC_API_KEY HF_TOKEN; do
    unset "$_v" 2>/dev/null || true
done

cd ~/media/sd.cpp
JOBS_DIR="$HOME/media/sd.cpp/jobs"
PROMPT_FILE="$JOBS_DIR/${JOB_ID}.prompt.txt"
OUT_FILE="$JOBS_DIR/${JOB_ID}.png"
PID_FILE="$JOBS_DIR/${JOB_ID}.pid"

if [ ! -f "$PROMPT_FILE" ]; then
    echo "WRAPPER_ERROR: ficheiro de prompt em falta" >&2
    exit 2
fi

PROMPT="$(cat -- "$PROMPT_FILE")"

# pidfile ANTES de arrancar o sd-cli — cancel_remote_job() confirma via
# /proc/<pid>/cmdline que este pid pertence mesmo a este job_id antes de
# enviar qualquer sinal; nunca confia só no conteúdo do ficheiro.
echo "$$" > "$PID_FILE"
_cleanup_pidfile() { rm -f -- "$PID_FILE"; }
trap '_cleanup_pidfile' EXIT
# "-$$" = sinal ao GRUPO de processos (este bash é o líder do grupo numa
# sessão ssh não-interactiva) — propaga TERM ao timeout/systemd-run/sd-cli
# em vez de matar só este bash e deixar o filho órfão a correr.
trap 'kill -TERM -- -$$ 2>/dev/null; _cleanup_pidfile; exit 143' TERM

# limites de recursos (M23, GAP "RESOURCE LIMITS"): systemd-run --user
# --scope confirmado a funcionar no UM790 sem qualquer provisionamento —
# usa cgroups reais (memory.max), não ulimit -v (que partiria mmaps grandes
# do driver Vulkan). MemoryMax/CPUQuota/TasksMax são pontos de calibração
# iniciais (modelo cabe em ~2-4GB; UM790 tem 60GB/16 núcleos partilhados
# com o resto da máquina do operador), não valores medidos ao limite.
RUN_PREFIX=()
if command -v systemd-run >/dev/null 2>&1; then
    RUN_PREFIX=(systemd-run --user --scope --collect --quiet \
      -p MemoryMax=8G -p CPUQuota=800% -p TasksMax=64 --)
else
    echo "WRAPPER_WARN: systemd-run indisponível — a correr SEM limites de recursos" >&2
fi

# bounded: nunca um processo sd-cli indefinidamente vivo. NÃO usa setsid/
# nohup de propósito: se a ligação SSH cair, o processo deve morrer com ela
# (SIGHUP), não continuar órfão em background.
timeout 600 "${RUN_PREFIX[@]}" ./build/bin/sd-cli -M img_gen \
  -m /home/erico/media/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors \
  -p "$PROMPT" --cfg-scale 7.0 --steps "$STEPS" -H 512 -W 512 -s 123 \
  --backend vulkan0 -o "$OUT_FILE" >/dev/null 2>&1 || true

# sd-cli é conhecido por poder devolver rc=0 mesmo em falha interna — a
# única prova de sucesso aceite aqui é o ficheiro de saída existir e não
# estar vazio; o chamador (LUNA) fará ainda decodificação real (PIL) depois
# do download.
if [ ! -s "$OUT_FILE" ]; then
    echo "WRAPPER_ERROR: nenhuma saída produzida" >&2
    exit 3
fi

SHA="$(sha256sum "$OUT_FILE" | cut -d' ' -f1)"
SIZE="$(stat -c%s "$OUT_FILE")"
echo "WRAPPER_DONE:${NONCE}:${SHA}:${SIZE}"
