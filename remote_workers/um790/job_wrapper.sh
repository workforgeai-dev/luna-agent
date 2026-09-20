#!/usr/bin/env bash
# LUNA M22 — wrapper de produção para jobs MEDIA no UM790 (sd.cpp / sd-cli).
#
# Corrige, em relação ao protótipo (experiments/media-worker-um790/job_wrapper.sh),
# a lacuna documentada na própria sec-review do protótipo: o wrapper anterior
# recebia outname como argumento e confiava inteiramente no chamador para o
# validar. Este wrapper aceita SÓ job_id (hex de 16, validado aqui também —
# defesa em profundidade através da fronteira de rede) e deriva promptfile/
# outname internamente a partir dele: não existe um caminho de argumento que
# um chamador comprometido possa usar para escrever fora de jobs/.
#
# Uso: job_wrapper.sh <job_id_hex16> <steps 1..50>
set -euo pipefail

JOB_ID="${1:?job_id em falta}"
STEPS="${2:?steps em falta}"

if ! [[ "$JOB_ID" =~ ^[0-9a-f]{16}$ ]]; then
    echo "WRAPPER_ERROR: job_id inválido" >&2
    exit 2
fi
if ! [[ "$STEPS" =~ ^[0-9]+$ ]] || [ "$STEPS" -lt 1 ] || [ "$STEPS" -gt 50 ]; then
    echo "WRAPPER_ERROR: steps fora do intervalo (1..50)" >&2
    exit 2
fi

cd ~/media/sd.cpp
JOBS_DIR="$HOME/media/sd.cpp/jobs"
PROMPT_FILE="$JOBS_DIR/${JOB_ID}.prompt.txt"
OUT_FILE="$JOBS_DIR/${JOB_ID}.png"

if [ ! -f "$PROMPT_FILE" ]; then
    echo "WRAPPER_ERROR: ficheiro de prompt em falta" >&2
    exit 2
fi

PROMPT="$(cat -- "$PROMPT_FILE")"

# bounded: nunca um processo sd-cli indefinidamente vivo (lacuna documentada
# no protótipo). NÃO usa setsid/nohup de propósito: se a ligação SSH cair, o
# processo deve morrer com ela (SIGHUP), não continuar órfão em background —
# o inverso do que setsid produziria. Invocação idêntica à do protótipo
# validado (experiments/media-worker-um790/job_wrapper.sh) — binário e
# modelo reais confirmados no UM790, só o mapeamento de argumentos muda.
timeout 600 ./build/bin/sd-cli -M img_gen \
  -m /home/erico/media/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors \
  -p "$PROMPT" --cfg-scale 7.0 --steps "$STEPS" -H 512 -W 512 -s 123 \
  --backend vulkan0 -o "$OUT_FILE" >/dev/null 2>&1 || true

# sd-cli é conhecido por poder devolver rc=0 mesmo em falha interna (achado
# do protótipo) — a única prova de sucesso aceite aqui é o ficheiro de saída
# existir e não estar vazio; o chamador (LUNA) fará ainda decodificação real
# (PIL) depois do download.
if [ ! -s "$OUT_FILE" ]; then
    echo "WRAPPER_ERROR: nenhuma saída produzida" >&2
    exit 3
fi

SHA="$(sha256sum "$OUT_FILE" | cut -d' ' -f1)"
SIZE="$(stat -c%s "$OUT_FILE")"
echo "WRAPPER_DONE:${SHA}:${SIZE}"
