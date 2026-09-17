# BASELINE OPERACIONAL FINAL — AI WORKSTATION

Snapshot reprodutível do operational close. Sem segredos nem credenciais.
Data: 2026-09-17 · Validado nesta sessão, no host.

## HEAD / GIT

- **HEAD funcional validado**: `7032660e7a70efd1cef59350f546f0eae8554972`
  (`7032660` docs: README operacional + relatorio production hardening)
- **HEAD final do repositório**: `450bfd3` — apenas documentação operacional
  (DOCS/, relatório, README), zero alterações funcionais; hashes abaixo
  correspondem ao `7032660`
- Últimos 3 commits: `450bfd3` (baseline+runbook) ← `7032660` (docs)
  ← `1fe95a6` (hardening: secrets+rotation+TUNEL)
- `git status --short`: **vazio** · branch `master` · 14 commits desde o início da missão
- Backup pré-missão: `~/ai-backup-pre-mission-20260917-065809.tar.gz`

## VERSÕES DOS COMPONENTES

| Componente | Versão |
|---|---|
| Python | 3.14.7 |
| Ollama | 0.34.0 |
| Qdrant | 1.19.1 |
| Embeddings | bge-m3 (1024 dims, Ollama local) |
| Plataforma `~/ai` | HEAD `7032660` (arquitectura stdlib-only) |

## HASHES DOS FICHEIROS CRÍTICOS (sha256, primeiros 16 hex)

```
ee06a45a64ede3f1  agent/config.py
ecf24f301adc86a3  agent/routing.py
8abc8bf20feb8a2f  agent/runtime.py
5a504e0badb1a092  agent/policy.py
803713abbc9802ab  agent/tools.py
14c668179f28aae5  agent/knowledge.py
271c091311bf1523  agent/memory.py
24fd0a385b9d815c  agent/logging.py
d533507b2b92479f  agent/doctor.py
3edb7ec5f39a38cc  agent/cli.py
12ffa193242577b6  agent/taskmanager.py
77e6c63272b21404  agent/planner.py
0d681c35524f69af  agent/context.py
3b96f6db69e65277  agent/validation.py
bc0e400ea3ff8ed4  agent/artifacts.py
28f1572f89f3e3b1  agent/contracts.py
db38738be8bfa86b  bin/ai
```

Verificação futura: `sha256sum agent/*.py bin/ai | sort` e comparar com
`git show HEAD --stat` (os hashes acima correspondem ao HEAD `7032660`).

## SERVIÇOS — ESTADO NA VALIDAÇÃO

**Produção (host):**
- `systemd ollama`: **active** (netns próprio desta sessão; não tocado)
- Qdrant + reranker neural: UM790 via `um790 tunnel` (inalcançável desta
  rede de sessão — LAN bloqueada; ver riscos residuais)
- `ai`: `~/.local/bin/ai` → `~/ai/bin/ai`

**Validação (esta sessão, portas 127.0.0.1):**
- 11434 — Ollama manual com `OLLAMA_MODELS=/var/lib/ollama` (mesmos blobs de
  produção; 6 modelos reais: qwen3:4b, qwen3-vl:8b, bge-m3, qwen3.6:35b-a3b,
  CyberStrike-OffSec Q6_K, nomic-embed-text)
- 6333 — Qdrant 1.19.1 standalone (colecções: kb_hybrid, ai_memory, ai_documents)
- 8091 — rerank (MOCK lexical; neural vive no UM790)
- 8092 — sparse BM25 (real, léxico)

Recovery provado nesta sessão: Ollama e Qdrant reiniciados e a plataforma
regressou sem procedimento manual (RAG e chat reais verificados pós-restart).

## RESULTADOS DOS TESTES (finais, no HEAD `7032660`)

| Bateria | Resultado |
|---|---|
| pytest completo | **191 passed, 0 skipped** (23.6 s) — re-executado no `7032660` no operational close |
| E2E via CLI real | **32/32 PASS** (11 REAL, 21 MOCK) |
| `ai doctor` | **11/11 checks OK**, "PLATAFORMA SAUDÁVEL", exit 0 |
| Adversarial smoke (17 vectores) | **17/17** — ataques nunca autónomos, benignos autónomos |
| Performance | startup 28 ms · routing ~1.2 ms/pedido · task.create 0.70 ms |

Evidências adicionais (sessões de validação anteriores, mesmo HEAD de código
funcional): chat real ("Lisboa"), coding task com artifact VALIDATED executado,
RAG híbrido real com provenance, memória→resposta real (porta 8742), vision real
("vermelho"), modelos medidos 0.9 s–16.9 s.

## RISCOS RESIDUAIS CONHECIDOS (não-bloqueantes)

1. **Túnel UM790 não validável desta rede de sessão** — a validação do TUNEL OK
   com túnel activo deve ser feita no host com LAN real: `um790 tunnel && ai doctor`.
2. **Reranker neural dependente do UM790** — nesta sessão o 8091 é MOCK lexical;
   com túnel activo o neural assume automaticamente (código inalterado).
3. **Segredo em prosa sem keyword** — prosa puramente implícita não é detectada
   (decisão de proporcionalidade; keywords e estruturas explícitas são cobertas).
4. **Serviços de validação ≠ serviços de produção** — esta sessão usou instâncias
   manuais; em produção os systemd do host assumem (mesmos modelos/portas,
   recuperação provada).

## CONCLUSÃO

Production ready within the validated scope, with documented non-blocking
residual risks.
