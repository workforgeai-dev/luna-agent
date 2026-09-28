# OS SECURITY AUDIT — 2026-09-21 (read-only)

## Identidade
- CachyOS (Arch), kernel 7.2.6-1-cachyos PREEMPT_DYNAMIC, bare metal (`systemd-detect-virt: none`).
- KDE Plasma Wayland; display manager plasmalogin.
- **Não é Tails/Whonix**: host padrão endurecido; Tails vive no USB externo (sda1, com 2
  partições LUKS — persistence + "arsenal").

## Boot / Crypto
- GRUB + initramfs CachyOS + LTS; `/boot` NÃO é partição separada — kernel/initramfs estão
  dentro do btrfs cifrado (LUKS2, nvme0n1p2).
- `crypto_keyfile.bin` na RAIZ do FS (auto-unlock): conveniente, reduz cold-boot defence.
  **Classificação: aceite por agora; candidatos a mitigação ficam registados, não executados.**
- Swap exclusivamente em zram (nada de plaintext swap em disco) — positivo.

## Endurecimento observado
- sysctl: `kptr_restrict=2`, `dmesg_restrict=1`, `unprivileged_bpf_disabled=2`, `ip_forward=0`.
- Sem passwordless sudo; `wheel` com password.
- MAC randomization configurada para Wi-Fi (`802-11-wireless.cloned-mac-address`).
- clamav-freshclam ativo (atualização de BD); ananicy-cpp (QoS de processos).

## Rede
- wlan0 (VillaDasAreias) + `surfshark` WireGuard ativo + tailscale0 (unmanaged pelo NM).
- netns `clearnet` + netns por-aplicação (veth-cn-p 10.200.0.2/24; RFC1918 blackhole nos
  sandboxes). SSH para UM790 192.168.1.199:2222 (users erico / luna-media).
- Tor: serviço ativo + enabled.
- Firewall: regras nft não legíveis sem sudo nesta sessão — **PENDENTE: inspecionar com sudo
  no host** (read-only) antes de qualquer mudança de exposição.

## Superfícies de risco notadas (documentar, não alterar nesta fase)
1. `crypto_keyfile.bin` no FS (§ Boot/Crypto).
2. Tailscale roda no host (netns "unmanaged") — alcance de rede a validar quando a Mission
   authorization for desenhada.
3. Ferramentas ofensivas no PATH do host sem wrapper de policy (aceitável para um workstation
   de laboratório; torna-se relevante quando o agente as registar — ver G1).
4. /tmp no rootfs btrfs (sem tmpfs dedicado) — relevant para teardown (G4).

## Conclusão
Postura de host: SÓLIDA para o propósito (workstation de pesquisa local-first com isolamento
por netns + VPN + Tor disponível). Não reclama anonimato; alinha-se com o princípio
"minimização documentada". Nada foi modificado nesta auditoria.
