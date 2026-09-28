# HARDWARE CAPABILITY MATRIX — 2026-09-21 (HIGH / OBSERVED)

## CPU
| Campo | Valor |
|---|---|
| Modelo | AMD Ryzen AI MAX+ 392 (Strix Halo, fam 26 mod 112) |
| Cores/Threads | 12C / 24T, boost 5.05 GHz |
| ISA relevante | AVX-512 F/DQ/CD/BW/VL/VBMI2/VNNI/VP2INTERSECT/BF16, VAES, GFNI, SHA-NI |
| Virtualização | AMD-V + NPT (svm, npt, avic, x2avic) — KVM nativo OK |
| Governação | amd_pstate (hw_pstate, CPPC), ananicy-cpp ativo |

## GPU / NPU
| Campo | Valor |
|---|---|
| GPU | Radeon 8060S (RDNA 3.5, 40 CU), driver amdgpu, /dev/kfd + renderD128 |
| Vulkan | 1.4.354 (radv 26.2.3) — usado pelo Ollama (OLLAMA_VULKAN=1, IGPU=1) |
| OpenCL | radeonsi/ACO disponível (clinfo OK) |
| Memória | Unificada: VRAM carve-out 4 GiB + GTT 58 GiB; RAM total 58 GiB |
| NPU (XDNA) | NÃO verificado driver/runtime nesta passada — em principio com driver AMD XDNA; confirmar antes de depender |
| AI stack | Ollama (FA=1, KV f16, keep 20m, 3 modelos), llama.cpp, sd.cpp Vulkan (UM790), onnxruntime, faster-whisper, kokoro |

## Memória / Storage
| Campo | Valor |
|---|---|
| RAM | 58 GiB (24 free + 26 cache em repouso) |
| Swap | 29 GiB **zram0** (sem swap em disco) |
| Disco | NVMe 953,9 GB → LUKS2 → btrfs; 467G usados / 485G livres |
| Externo | SanDisk 114,6 GB: sda1 TAILS (FAT32) + sda2 LUKS + sda3 LUKS "arsenal" |
| Modelos | 21 GB em `~/ai/.cache/ollama` (+ CyberStrike Q4_K gguf em .cache/models) |

## Rede / Wireless / USB
| Campo | Valor |
|---|---|
| Wi-Fi | Foxconn/Hon Hai (MediaTek) wlan0, STA ativa; **monitor-mode/injection: NÃO testado nesta passada** (rfkill soft) |
| Bluetooth | hci0 presente |
| VPN/Tor | surfshark WG ativo; tailscale0; tor ativo |
| Netns | `clearnet` + netns por-aplicação (veth 10.200.0.x); RFC1918 em blackhole nos sandboxes |
| USB | webcam Quanta; SanDisk (Tails/arsenal); sem SDR/adb externo detetado |

## Virtualização / Containers
KVM OK (kvm_amd carregado, /dev/kvm, grupo libvirt); qemu-system-x86_64 + virt-manager
instalados; **0 VMs definidas**. podman 6.1.2 (rootless), **0 imagens**. `systemd-detect-virt:
none` (bare metal).

## Implicações para o design
- Um modelo 30–35B Q4 cabe integralmente na memória unificada com contexto generoso; 80B só
  via UM790 ou swap pesado (evitar em interativo).
- Slots simultâneos: Ollama com 3 modelos carregados + KV f16 é a configuração real; o broker
  (LOCAL-first) está alinhado com o hardware.
- Zram 29G: sessions de teardown devem tratar swap (ver G4 em CURRENT_STATE).
- KVM + netns + podman = caminho de laboratório descartável sem comprar nada.
