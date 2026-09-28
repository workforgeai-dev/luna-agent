# LUNA — CURRENT STATE (Auditoria read-only, 2026-09-21)

> Suite desta auditoria (2026-09-21, fim de sessão): HARDWARE_CAPABILITY_MATRIX.md,
> OS_SECURITY_AUDIT.md, CURRENT_REPOSITORY_MAP.md, MODEL_RUNTIME_MATRIX.md,
> GAP_ANALYSIS.md (13 gaps, 1 fechado), TARGET_ARCHITECTURE.md,
> IMPLEMENTATION_ROADMAP.md (F0-F5). Gap G1 FECHADO pela missão M-A
> (agent/sectools.py, docs/LUNA-SECTOOLS.md).

Auditoria executada sobre o sistema real (comandos, ficheiros, código, testes), não sobre a
documentação. Cada subsistema tem **estado**, **confiança** (HIGH/MEDIUM/LOW) e **fonte**
(OBSERVED/TESTED/DOCUMENTED/INFERRED). Base de código: `~/ai` @ `0d800ff` (M33), git main.

> Nota de método: esta auditoria correu dentro de um namespace de rede isolado (sem acesso ao
> loopback do host). Os endpoints locais (Ollama :11434, Qdrant :6333) responderam *connection
> refused* **a partir daqui** — isso é propriedade do sandbox, não do sistema. Onde isso afeta
> uma classificação, está explícito.

---

## 1. Hardware — HIGH / OBSERVED
AMD Ryzen AI MAX+ 392 "Strix Halo" (12C/24T, ZEN5, AVX-512 completo + AVX-512 VNNI + BF16 +
SHA-NI, AMD-V/NPT). GPU integrada Radeon 8060S (RDNA 3.5, amdgpu, /dev/kfd, Vulkan 1.4.354,
OpenCL radeonsi). Memória **unificada**: 58 GiB RAM, 29 GiB zram; partição VRAM visível 4 GiB +
GTT 58 GiB (o Ollama corre com Vulkan + iGPU, KV f16, keep_alive 20m, max 3 modelos carregados).
NVMe 953,9 GB LUKS2→btrfs (467G usados / 485G livres). USB: webcam, Foxconn Wi-Fi/BT,
SanDisk 3.2Gen1 (Tails/arsenal, ver §18). Detalhe: `HARDWARE_CAPABILITY_MATRIX.md`.

## 2. OS — HIGH / OBSERVED
CachyOS (Arch) kernel 7.2.6-1-cachyos PREEMPT_DYNAMIC. GRUB + initramfs; `/boot` NÃO é
partição separada (kernel/initramfs dentro do btrfs cifrado — verificável, não alterado).
Ambiente KDE Plasma Wayland. Sem passwordless sudo; user `elromeu` nos grupos wheel, kvm,
libvirt, network, storage, render, video. CachyOS é um Linux padrão endurecido — **não** Tails
nem Whonix (Tails vive no USB externo, ver §18).

## 3. Filesystems — HIGH / OBSERVED
btrfs sobre LUKS2 com subvolumes montados em `/`, `/home`, `/root`, `/srv`, `/var/log`,
`/var/cache`, `/var/tmp`. `/tmp` no rootfs (verificar opção tmpfs em evolução futura).
`crypto_keyfile.bin` na RAIZ do FS cifrado (auto-unlock): trade-off conhecido — ver Riscos.

## 4. Segurança (host) — MEDIUM / OBSERVED
Sysctl endurecido: `kptr_restrict=2`, `dmesg_restrict=1`, `unprivileged_bpf_disabled=2`,
`ip_forward=0`. Regras nft/iptables não inspecionáveis sem sudo (não alteradas nesta auditoria).
`ai doctor` tem 11 checks (LLM/EMBED/QDRANT/SPARSE/RERANK/ESTADO/TASKS/MCP/TUNEL/ARTIFACTS).

## 5. Rede — HIGH / OBSERVED
Topologia real: `wlan0` (VillaDasAreias) + WireGuard `surfshark` (ativo) + `tailscale0`
(unmanaged) + netns `clearnet`. Esta sessão corre num **netns próprio** com RFC1918 em
blackhole e único caminho via `veth-cn-p` → 10.200.0.1: isolamento observado first-hand — o
agente/aplicações sandboxed não falam com o LAN por omissão. SSH: `um790` 192.168.1.199:2222
(user erico; segundo user `luna-media` para media). MAC randomization configurada p/ Wi-Fi.

## 6. AI Runtimes — HIGH / OBSERVED
- **Ollama** (systemd, PID ativo): Vulkan=1, IGPU=1, FlashAttention, KV f16, keep_alive 20m,
  MAX_LOADED_MODELS=3. Endpoint OpenAI-compatible `127.0.0.1:11434/v1`.
- **llama.cpp** (`llama-server`) instalado.
- **stable-diffusion.cpp + Vulkan** no UM790 (imagem, medido 2026-09-19).
- **faster-whisper** (STT), **kokoro-onnx** (TTS), Piper PT-PT (`tugão`), onnxruntime — no venv.
- venv Python **3.14.7**, stdlib-first (sem torch/transformers no agente — intencional).

## 7. Modelos — HIGH (inventário) / MEDIUM (perf. documentada, não re-medida nesta auditoria)
Modelos em `~/ai/.cache/ollama` (21 GB): `qwen3.6:35b-a3b` (GENERAL/planner/coding/heavy),
`cy4k` = Huihui CyberStrike-35B (SECURITY; Q4_K medido 61 tok/s 100% GPU; Q6_K manual-only por
OOM), `qwen3-vl:8b` (VISION), `bge-m3` + `nomic-embed-text` (embeddings), `qwen3:4b` (rápido).
`MODEL-CATALOG.json` v4 com regra dura: **PRIMARY exige BENCH no host**; env/AgentConfig têm
sempre precedência sobre o catálogo. UM790 (80B class) é REMOTE_CANDIDATE apenas para
heavy/batch — nunca por defeito (broker determinístico, ~0 ms).

## 8. Repositórios — HIGH / OBSERVED
Único repo relevante: `~/ai` (git, main, limpo exceto `.claude/`, `remote_workers/`, 1 PNG de
experiência). 66 módulos Python (agent/ + mcp/) ≈ 28,9k LOC stdlib-only; 26 docs de missão;
114 ficheiros de teste; `bin/` com superfícies `ai code content data docs research ops ia hack
osint`. Mapa: `CURRENT_REPOSITORY_MAP.md`.

## 9. Agentes — HIGH (estrutura) / MEDIUM (runtime não exercitado nesta sessão)
`agent/team.py::TeamCoordinator` (701 LOC): ROLES = PLANNER, SPECIALIST, RESEARCHER, OPERATOR,
CRITIC, + (ver código), orçamento 6 passos/role, paralelismo 3 (`AI_TEAM_PARALLEL`). Conflitos
resolvidos por `validate()`, nunca por votação. `hierarchy.py` (1365 LOC, M28) goal graphs +
dependências. `subagents.py` é scaffold de compatibilidade (`executed: False`) — o caminho real
é TeamCoordinator. Regra "1 default / 2 em DEEP" vive no broker.

## 10. Tools — HIGH / OBSERVED
Registry core (FROZEN, `agent/tools.py`): read_file, list_dir, grep, find_files, run,
write_file, delete, sql_validate, doc_read, data_query + media (probe/convert/transcribe) +
MCP overlay (registry.json: 7 servidores, **só `echo` enabled** — default-deny real).
Risco efetivo decidido num único sítio (`effective_risk()`); `requires_confirmation` morto foi
removido desde o baseline 2026-09-19. Ferramentas de segurança no PATH (nmap, masscan, nuclei,
msf, hashcat, aircrack, spiderfoot, maigret, sherlock, theHarvester, amass, subfinder, httpx,
sqlmap, ffuf, gobuster, feroxbuster, nikto, wpscan, whatweb, hydra, john, responder, yara,
tcpdump, proxychains4, exiftool?) **ainda não registadas como ToolSpecs** — gap nº 1.

## 11. Memória — HIGH / OBSERVED
`ai_memory` (Qdrant, scoped) com governance (M14+): types/scope/confidence/status, TTL agora
lido (`memory_governance.py`, `expires_at`), supersede explícito, **sem write-path automático
do LLM** (só CLI `ai memory add`), gate de secrets (`looks_secret()` endurecido: padrões
token + prosa PT/EN + env-var + pares user/pass). Sem segunda vector DB por design.

## 12. RAG — HIGH / OBSERVED (estrutura) / MEDIUM (saúde hoje)
`kb_hybrid`: denso bge-m3 (embedding LOCAL no laptop) + sparse BM25 (:8092) + rerank (:8091) +
Qdrant (:6333) no **UM790 via túnel SSH**. O agente só conhece `KnowledgeProvider` — nunca
portas/Qdrant. Degradação para denso-só/vazio é testada e documentada (túnel fechado = agente
funciona sem RAG, nunca inventa). Nesta auditoria o túnel estava fechado (degradação WARN
correta no `ai doctor`).

## 13. Qdrant — MEDIUM / OBSERVED
Não existe no laptop; vive no UM790. Colecções: kb_hybrid, ai_memory, ai_documents, ai_skills
(todas as stores partilham o MESMO Qdrant + embeddings + reranker por decisão de design).

## 14. Execução — HIGH / OBSERVED
`runtime.run()`: route → resolve_models → **set_model_overrides (circuito catálogo→LLM FECHADO
no HEAD — achado do baseline corrigido)** → broker.decide (FAST/DEEP, exec_class
INTERACTIVE/BATCH/MEDIA) → planner → tools → PolicyEngine → validation (execution vs content;
veredictos honestos PASS/EXECUTED/FAIL) → self-review. Jobs de fundo (`jobs.py`) com
confirmação de uso único e âmbito fixo (fingerprint tool+args). Orçamentos M17: 3 replans, 3
falhas consecutivas, 2 reparações por causa diagnosticada.

## 15. Policy — HIGH / OBSERVED
`PolicyEngine`: ALLOW/CONFIRM/DENY por risco efetivo (READ_ONLY/SAFE_WRITE/PRIVILEGED/
DESTRUCTIVE/EXTERNAL). STANDARD: encadeia READ_ONLY + SAFE_WRITE local, confirma
PRIVILEGED/DESTRUCTIVE/EXTERNAL. Friction-minimization: editar dentro do workspace autorizado
não pede confirmação; escrever FORA do workspace é CONFIRM (project-escape guard); delete de
ficheiro criado pela própria task é isento (`_task_created`). Confinamento ao workspace era
reimplementado 3x no baseline — verificar consolidação no HEAD (pendente, ver Gaps).

## 16. Workers — MEDIUM / OBSERVED
Plano de remote workers foi RETIRADO na M23.2 (media generation): `AI_REMOTE_*` já não existe
(config.py documenta o porquê); o que fica é percepção local (probe/convert/transcribe) e o
túnel UM790 para RAG/heavy. `remote_workers/um790/` contém backups; `state/remote_jobs` 2 ficheiros.

## 17. Labs — LOW-MEDIUM / OBSERVED
KVM disponível (`kvm_amd`, `/dev/kvm`), user no grupo libvirt, qemu-system + virt-manager
instalados, podman 6.1.2 — **zero VMs, zero imagens, zero rede de laboratório definidas**.
Nenhum ciclo CREATE→…→DESTROY implementado. É o plano mais vazio do sistema.

## 18. Privacidade — MEDIUM / OBSERVED
- Tails USB (SanDisk 114 GB): sda1 TAILS FAT32 + sda2 LUKS + sda3 LUKS "arsenal".
- Host: LUKS2 + btrfs, netns por aplicação, Tor ativo+enabled, Surfshark WG, MAC randomization.
- **Nunca anonimato**: o design documentado é minimização (o que pode ser removido/minimizado,
  quem observa, que metadados escapa). Gap de session-zero/teardown: não há verificação de
  destruição (RAM/swap/GPU/logs) automatizada no host.
- `crypto_keyfile.bin` na raiz do FS (auto-unlock do disco): reduz postura cold-boot; trade-off
  a documentar, NÃO alterar nesta fase.

## 19. Benchmarks — HIGH (artefactos) / MEDIUM (atualidade)
`tests/next_generation_benchmark/`, `benchmark_m24..m33`, `experiments/bench_model.sh` +
`bench_hw.sh`. NOTAS: M29 20/20, M30 40/40, M31 35/35, M32 29/29. Regra do catálogo: PRIMARY só
com BENCH medido no host; candidatos PROSPECT nunca PRIMARY sem medição.

## 20. Observability — HIGH / OBSERVED
EventLog por task (`task.routed`, `task.plan_decided`, …) em `state/logs` (112 ficheiros,
ativos nas últimas 2 semanas); `ai doctor` 11 checks com degradação explícita; state/ com
tasks (111), projects (92), control (32) — JSONs atómicos. `doctor --fix` ainda não implementa
tudo o que o docstring promete (pendente re-verificação no HEAD).

---

## Verificação de testes (desta auditoria)
`pytest tests/` com `AI_STATE` isolado: **2500 passed / 8 failed / 21 skipped em 75 s**.
Os 8 falhados foram reproduzidos com `ConnectionRefusedError` ao LLM loopback — dependência do
sandbox desta sessão (sem rota ao loopback do host), não regressão de código. **Ação P1: rerun
no shell do host para confirmar 2508/2508.** Suíte como um todo: TESTED.

## Gaps críticos (primeira passagem, ordenados por valor)
- **G1 — Bridge capability→tool**: ~~as ~33 ferramentas de segurança/OSINT instaladas não estão
  no registry LUNA~~ **FECHADO em 2026-09-21 (M-A)**: `agent/sectools.py` + wiring
  runtime/doctor + 21 testes. Ver `docs/LUNA-SECTOOLS.md`.
- **G2 — Lab fabric vazia**: KVM/podman/netns sem nenhum ciclo de laboratório descartável.
- **G3 — Mission authorization**: policy é por-tool, não existe objeto missão (mission_id,
  targets, âmbito de rede/dados/credenciais, expiração, escalada). Risco de "authorized=true"
  virar autoridade irrestrita não existe ainda porque não existe missão — desenhar antes de
  escalar autonomia.
- **G4 — Session zero/teardown**: sem script de teardown verificável (swap/ram/logs/GPU).
- **G5 — Rerun dos 8 testes no host** (classificação definitiva).
- **G6 — Túnel UM790/RAG fechado** nesta sessão: operacional, não arquitetural.
- **G7 — Pendentes do baseline 2026-09-19 a re-verificar no HEAD**: scan de secrets em
  `_write_file`/`_run` (era assimétrico); consolidação do confinamento-ao-workspace 3x;
  promessas do `doctor --fix`.

## Riscos (top)
1. `crypto_keyfile.bin` no FS — auto-unlock reduz cold-boot defence (documentar/mitigar depois).
2. Túnel UM790 é dependência dura do RAG completo (degradação provada; aceitável, monitorizar).
3. Ferramentas ofensivas no PATH sem registration/policy = risco de uso fora do policy engine
   quando G1 for fechado sem gates corretos (fazer G1 COM risk classes, nunca atalhos).
4. Python 3.14 muito recente — ecossistema de pentest (ex.: módulos pip) pode divergir; venv
   separado para tooling externo quando necessário.

## O que NÃO pode ser tocado
LUKS/boot/crypto_keyfile; topologia netns/firewall; `ollama.service.d` (tuning Vulkan medido);
dados `state/` (tasks/memória/projetos/world/policies/experiments); semântica do
`MODEL-CATALOG.json`; FROZEN CORE (`tools.py`/`policy.py` interfaces) sem testes; USB Tails
(sda); UM790; `~/brain` e projetos fora de `~/ai` (auditoria-*, averta-*, m365-access-audit).

## Próxima fase de implementação proposta (após aprovação do utilizador)
1. **M-A (G1)**: `agent/sectools.py` + registo de ToolSpecs por capacidade (RECON, ENUM, WEB,
   OSINT, WIFI, FORENSICS…), health checks, risk classes (EXTERNAL p/ tudo que fala à rede),
   integração no registry aditivo (padrão `mediatools.register_media_tools`), testes.
2. **M-B (G2)**: lab fabric MVP com podman + netns (sem VM churn): manifest de cenário →
   criar rede+alvos → health check → recolha → destruir → verificação.
3. **M-C (G3+G4)**: objeto Mission em contracts + gates no PolicyEngine + `ai session`
   (begin/teardown com verificação).
4. **M-D (G5/G6/G7)**: rerun no host, re-bench `bench_model.sh` (refresh PRIMARY), fechar
   pendências do baseline.
