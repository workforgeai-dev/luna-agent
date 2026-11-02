# Serviços de utilizador do LUNA

Unit files preparados para o ambiente existente. **Não são instalados nem ativados por
estarem neste diretório**: `~/.config/systemd/user/` (ou `~/.config/containers/systemd/`
para Quadlet) é que é lido pelo systemd.

## `luna-qdrant.container` (Quadlet, podman >= 5)

Reproduz o container que já existe nesta máquina (`podman inspect luna-qdrant`):
imagem `docker.io/qdrant/qdrant:latest`, portas `127.0.0.1:6333-6334`, volume
`luna-qdrant:/qdrant/storage`. Sem limites nem `SecurityOpt` novos: o ficheiro descreve o
estado atual, não uma política diferente.

### Ativar (requer autorização; altera o arranque da sessão do utilizador)

```bash
mkdir -p ~/.config/containers/systemd
cp /home/elromeu/ai/services/systemd/luna-qdrant.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user start luna-qdrant.service     # teste imediato
systemctl --user status luna-qdrant.service
# só depois de validado:
# systemctl --user enable luna-qdrant.service   # arranque automático no login
```

### Reverter

```bash
systemctl --user disable --now luna-qdrant.service
rm ~/.config/containers/systemd/luna-qdrant.container
systemctl --user daemon-reload
podman start luna-qdrant      # volta ao modo manual atual
```

### Pré-condições verificadas

- O container `luna-qdrant` já existe com o mesmo nome: o Quadlet recusa arrancar se o
  nome estiver ocupado por um container não gerido. Nesse caso, remover o container antigo
  **sem remover o volume** (`podman rm luna-qdrant`) depois de exportar/validar os dados.
- O volume `luna-qdrant` **não** é gerido pelo Quadlet; é o mesmo volume, logo os dados
  persistem.
