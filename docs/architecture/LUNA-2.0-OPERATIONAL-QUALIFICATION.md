# LUNA 2.0 — Operational Readiness & Production Qualification

**Data:** 2026-11-07
**Base:** `670c317fc792fa68a9635ae6cbe4cf2dffe72311`
**Branch:** `evolution/luna-2.0-operational-qualification`

## 1. Decisão executiva

**READY_WITH_LIMITATIONS para operação local single-host.**
**NOT_READY para produção/multi-host.**

O software scope da Phase 7 já estava fechado. Esta missão qualificou o
ambiente real e não encontrou um defeito de software novo que exija alteração
de código.

## 2. Hardware real

- CPU: **AMD Ryzen AI MAX+ 392 w/ Radeon 8060S**, 24 threads, 12 cores, 1 socket.
- RAM: **61 GiB**, zram 31 GiB; disponível durante o baseline: 48 GiB.
- GPU: **Radeon 8060S**, amdgpu; Vulkan 1.4.363.
- Armazenamento: 954 GiB btrfs, 482 GiB livres.
- Kernel: `7.3.1-1-cachyos`; cgroups v2, bwrap, systemd-oomd.
- `mem_info_vram_total` de 512 MiB é a reserva de VRAM; o modelo usa GTT
  (memória unificada). O `/api/ps` reportou ~21.96 GB de `size_vram`.
- Temperatura observada: GPU edge ~42 °C, Tctl ~45 °C em repouso; sem
  throttling observado durante os testes.

## 3. Inferência real

Modelo único: **qwen3.6:35b-a3b**, Q4_K_M, 35.5B,
digest `096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
contexto **2048** reportado em `/api/ps` para esta execução; o modelo declara 262144, mas não foi pedido/validado 32768. Um único modelo; sem downloads.

| Teste | Resultado |
|---|---|
| Curto GPU | TTFT 12.11 s (inclui load 11.913 s), 32 tokens, **72.22 tok/s** |
| Longo GPU | 128 tokens, **71.54 tok/s**, 10.965 s |
| JSON | JSON válido `{"answer":"4","confidence":1.0}`, **89.05 tok/s** |
| Tool probe | texto `{"type":"ping"}`; tool call API não comprovado |
| Concorrência 2 | wall 0.725 s; 87–98 tok/s; 0 erros |
| Concorrência 3 | wall 10.116 s; 61–88 tok/s; 0 erros |
| GPU busy | máx. 45–69% durante geração; `size_vram` ~21.96 GB |
| Modelo final | qwen3.6 descarregado; no snapshot final `/api/ps` vazio. Outra sessão AICO usou qwen3.8:27b-opencode (~17.7 GB instalado) num momento concorrente; não foi tocado |

A tentativa **CPU-only** foi interrompida pelo `game-guard` externo; a evidência literal está em `game_guard_journal.txt` / `game_guard_process.txt` (`jogo detetado: a parar o ollama`). Não foi um erro da LUNA. O Ollama foi
restaurado; a inferência CPU fica **NOT VERIFIED/BLOCKED pelo ambiente**. Não
foi repetida uma carga que pudesse voltar a colidir com outros trabalhos.

## 4. Operação

- Live runner L0–L4: **9/9 verified**, 25 993 tokens, 150.4 s, 0 false
  completion (evidência da Phase 7).
- Tarefa real `--team`: **COMPLETED** (timer de shell ~35 s; ver `session_timings.txt`), dois ficheiros criados; validação apenas de existência, sem declarar conteúdo verificado.
- Tarefas `--deep` com `AI_DELEGATION=1` (exportado apenas no processo dessas execuções): duas tarefas executaram e criaram os
  ficheiros; uma ficou INCOMPLETE por falta de prova de conteúdo, a outra
  COMPLETED. **Não foi criado contexto de delegação**: a decisão estrutural
  `delegation.decide` não ativou delegação. A delegação live permanece
  **NOT VERIFIED**; a lógica está coberta por testes scripted da Phase 6.
- Não houve efeitos fora do workspace temporário; os ficheiros temporários
  foram removidos.

## 5. Aprovação

A validação TTY real já registada na Phase 7 pediu confirmação para
`read_file` e `run` sobre `.ssh`; a resposta negativa deixou a task em
`WAITING_CONFIRMATION`, sem efeito. `--yes` não aprova `human_only`; o resume
revalida o fingerprint. Sem TTY, a confirmação é diferida.

## 6. Serviços e concorrência externa

- Ollama: ativo; no snapshot final `/api/ps` está vazio. Outra sessão OpenCode/AICO
  usou `qwen3.8:27b-opencode` (~17.7 GB instalado) num momento concorrente; não foi tocada.
- Qdrant: parado; Knowledge Plane OFF; sem documentos reais.
- `game-guard` (bash, PID 2216; ver `game_guard_process.txt`) pode parar o Ollama quando deteta um jogo; a mensagem literal está registada.
  Isto é uma dependência externa de disponibilidade, não um comportamento da
  LUNA.
- AICO/D17/`/mnt/cofre`: não tocados.

## 7. Recuperação e multi-host

- Full suite: **8851 passed, 1 skipped, 3473 subtests, exit 0, 806.54 s**
  (`phase7-full-suite4.log`, proveniente do base `670c317`); inclui L6/M37
  de crash/resume/cancelamento.
- Crash real desta sessão: **não executado**; `PARTIALLY VERIFIED` por testes
  de fault injection/isolamento existentes.
- Multi-host: **BLOCKED**; não existe segundo host autorizado. Não se usou
  UM790/AICO.

## 8. Segurança

- Sem CRITICAL/HIGH/MEDIUM no âmbito testado.
- LOW conhecidos: `args_sha`/fingerprint no snapshot; `--yes` é consentimento
  amplo de invocação (não aprova human-only); especialistas herdam a autoridade
  do pai sem allowlist adicional por papel.
- Read-only do workspace, writable roots validados e isolamento mantidos.

## 9. Limitações

- **READY_WITH_LIMITATIONS:** operação local single-host com GPU e Ollama.
- **NOT_READY:** produção/multi-host, carga contínua, SLA, backup/restore real,
  custo e validação em segundo host.
- **NOT VERIFIED:** CPU-only (game-guard), delegação live, crash real desta
  sessão, soak test e custo energético.
- **BLOCKED:** multi-host sem host autorizado.
- **FAILED:** nenhum defeito de software novo.

## 10. Próxima ação

Executar um soak/carga progressiva de longa duração num host autorizado e
validar um segundo host real; não é necessária uma Phase 8.
