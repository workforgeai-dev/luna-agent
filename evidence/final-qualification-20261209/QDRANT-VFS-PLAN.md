# Plano Qdrant VFS / desbloqueio

## Estado

BLOCKED. A imagem está local; o Podman rootless não abre o store `overlay`
sobre Btrfs. No sandbox, o Podman falha antes do storage por falta de cgroup v2.

## A. Sem instalação (tentar no host, primeiro)

```bash
cd /home/elromeu/ai-worktrees/luna2-master-completion-20261114
# 1) exportar a imagem local (pode falhar se o store não inicializar)
podman save -o /tmp/qdrant-local-20261209.tar docker.io/qdrant/qdrant:latest

# 2) store vfs exclusivo, fora do global
VFS="$HOME/.local/share/luna-podman-vfs-20261209"
[ -e "$VFS" ] && echo "JA EXISTE: $VFS" || mkdir -p "$VFS"
podman --storage-driver=vfs --root "$VFS" --runroot "$VFS-run" \
       load -i /tmp/qdrant-local-20261209.tar
podman --storage-driver=vfs --root "$VFS" --runroot "$VFS-run" \
       image inspect --format '{{.Id}}' docker.io/qdrant/qdrant:latest

# 3) gate com esse store
LUNA_QDRANT_GATE_STORAGE_DRIVER=vfs LUNA_QDRANT_GATE_PODMAN_ROOT="$VFS" \
bash qualification/run_qdrant_gate.sh "$PWD" /tmp/qdrant-gate-vfs.log
```

Critério: `image_id` = `dd57172b…`; contentor em 127.0.0.1:26333; `/readyz`;
testes Qdrant 0 skips; contentor removido; porto livre; store global intacto.

## B. Exige instalação (pedir autorização)

Se `podman save` falhar por storage, a via local é `fuse-overlayfs`:

```bash
# confirmar disponibilidade e tamanho antes
pacman -Si fuse-overlayfs
sudo pacman -S --needed fuse-overlayfs
```

- Origem: repositório Arch/CachyOS (`extra`), binário `/usr/bin/fuse-overlayfs`.
- Tamanho: ~200 KiB (confirmar com `pacman -Si`).
- Impacto: permite ao Podman rootless usar overlay sobre Btrfs; não altera
  contentores/imagens nem o store; não reinicia serviços.
- Reversível: `sudo pacman -Rns fuse-overlayfs`.
- Depois: `bash qualification/run_qualification.sh "$PWD" <novo-dir>`.
- Não instalar sem autorização explícita.

## C. Exige download (pedir autorização)

- `ollama pull bge-m3` (~1,2 GB) para RAG/memória live.
- Cache Docling (layout/tableformer) para PDF.
- `cy4k:latest` (29 GB) ou decisão de SECURITY alternativo.
- Gateway: `AI_GATEWAY_LIVE=1` + modelo (opcional).

## D. Exige alteração de configuração

- `AI_MODEL_SECURITY=<modelo>`: só com benchmark; não reduzir requisito em silêncio.
- `AI_GATEWAY_LIVE=1`: opt-in de teste.
- `AI_QDRANT_URL`: apenas efémero do gate; nunca 6333/6334.

## E. Impossível no ambiente atual

- Suite completa dentro do sandbox bwrap (sem cgroup2/systemd).
- Podman (mesmo VFS) sem cgroup v2; a tentativa no sandbox falhou em
  `Error determining cgroups mode`.

## Ordem recomendada

1. A (host, sem instalar) → evidência real do contentor.
2. Se A falhar, pedir autorização para B.
3. Só depois C (modelos), um de cada vez, com memória/espaço confirmados.
4. Reexecutar apenas os grupos de skips afetados; a suite completa só após
   alterações relevantes.
