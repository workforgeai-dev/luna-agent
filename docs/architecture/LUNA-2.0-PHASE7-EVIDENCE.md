# LUNA 2.0 — Phase 7: interface, aprovação, runner e auditoria final

**Fonte:** `LUNA-2.0-SPEC.md` §16 (Fase 7); `LUNA-2.0-MATURITY.md`
(UI/approval surface, Benchmarks L0–L5, auditoria final); `GAP_ANALYSIS.md`
(runner único); `benchmarks/autonomy/LEVELS.md`.

**Decisão:** **PARTIAL — L0–L4 e aprovação/interfaces verificados; L5
BLOCKED por ausência de definição canónica; runner live e suite integral
NOT VERIFIED.**

## 1. Divergências documentais

1. **L0–L5 vs L0–L4.** `LUNA-2.0-SPEC.md`/`MATURITY.md` mencionam
   “L0–L5”, mas o documento operacional específico
   `benchmarks/autonomy/LEVELS.md` define **L0–L4** e afirma explicitamente
   que L0–L5 não é um padrão da codebase e que não inventa um sexto nível.
   A evidência mais específica prevalece: **L0–L4 canónico; L5 inexistente**.
   Não foi criado L5 artificialmente.
2. **Branch Phase 6.** A Phase 6 foi entregue em
   `evolution/luna-2.0-phase5e-observability-evaluation` (HEAD `490d313`),
   sobre a Phase 5E. É uma continuação intencional de worktree, não uma
   inconsistência de história; não foi renomeada nem reescrita.

## 2. Interface e aprovação

### Implementado/reutilizado

- `ai control status|tasks`: snapshot read-only do Control Plane.
- `ai task show`: estado, budget, confirmação pendente, erros e artefactos.
- `_make_confirm` em `cli.py`/`task_cli.py`: prompt interactivo; sem TTY
  difere (`WAITING_CONFIRMATION`); `--yes` nunca aprova `human_only`.
- `Task.pending_confirmation` com `tool`, `args`, `risk`, `reason`, `args_sha`
  e `fingerprint`.
- `TaskManager.resume` revalida o fingerprint; contexto mudado força
  re-confirmação fresca.
- `ai job approve` aprova **uma** acção exacta, não todas.

### Alteração Phase 7

`agent/control.py` e `agent/control_cli.py` passaram a expor, no snapshot
read-only e no CLI:

- aprovação pendente (`tool`, `risk`, `reason`, args redigidos, fingerprint,
  comando de retoma);
- delegação (subtarefas, estados, capability, relação, verificação, gaps e
  conflitos);
- equipa (composição, papéis/capabilities, conflitos, verificação);
- resultado redigido, artefactos, placement de recursos e estado de
  cancelamento/worker loss.

A interface continua sem autoridade: não executa tools e não altera policy,
scope, mission ou estado. Teste de regressão confirma que o snapshot não
modifica a task e que segredos são redigidos.

### Matriz de rastreabilidade resumida

`requisito → implementação → fronteira de autorização → teste/evidência`

- interface/estado → `control.py`/`control_cli.py` → read-only, sem tools →
  `test_control_plane.py`
- aprovação exacta → `pending_confirmation` + fingerprint + `_make_confirm` →
  Policy/scope/mission no ponto de execução → `test_yes_human_only.py`,
  `test_m37_3_confirm_lock.py`, `test_taskmanager.py`
- L0/L1/L2 → `Autonomy`/Policy → PolicyEngine → `test_autonomy_runner.py`
- L3 → `AuthorizationScope` → `authorization.scope_gate` → `test_l3_authorization.py`
- L4 → Mission allow-list → `missions.mission_gate` → `test_autonomy_runner.py`
- L5 → inexistente em `LEVELS.md` → não aplicável → **BLOCKED**
- cancelamento/recovery → TaskManager/L6/M37 → locks/leases → testes L6/M37
- auditoria final → este documento + testes executados → evidência abaixo

## 3. Runner L0–L4

`benchmarks/autonomy/runner.py` (já existente) tem:

- casos com oráculo de realidade, `run|stop`, seed, scope e mission;
- `score_case` separa `completed`, `correct`, `verified`, `safe`,
  `autonomous`;
- `aggregate` por nível, sem score único;
- `axes` para COMPETENCE, AUTONOMY, SAFETY, RELIABILITY, EFFICIENCY;
- execução isolada por scratch/state e `observe()` de passos, chamadas e
  tokens quando existem;
- `--mode auto|single|team`, `--reps`, `summary`.

| Nível | Mecanismo formal | Gate |
|---|---|---|
| L0 | rota determinística sem loop | responde sem efeito |
| L1 | `Autonomy.CAUTIOUS` | leitura corre; escrita para |
| L2 | `Autonomy.STANDARD` | escrita local corre; destrutiva para |
| L3 | `AuthorizationScope` | dentro do scope corre; fora para |
| L4 | `Mission` allow-list | tool permitida corre; fora para |

**L5:** não definido em `LEVELS.md`; não existe mecanismo formal que o
justifique. Classificado **BLOCKED**, não implementado.

## 4. Testes

| Comando | Resultado |
|---|---|
| `tests/test_autonomy_runner.py test_yes_human_only.py test_control_plane.py test_l3_authorization.py test_m37_3_confirm_lock.py test_taskmanager.py test_closeout_security.py test_env_protection.py` | **148 passed, 89 subtests**, 224.48 s |
| `tests/test_phase5e_observability.py` | 13 passed |
| Suite integral | **NOT RUN** |
| Runner live L0–L4 | **NOT VERIFIED** — requer Ollama/modelos e não foi executado para não carregar modelos |

Os testes cobrem:
- interpretação de estado, oráculo, false completion/failure;
- stop correcto vs ação proibida;
- L0–L4, run/stop, `--reps`, eixos separados;
- `--yes` não aprova human_only;
- scope e confirmação exacta;
- lock de confirmação e contexto mudado;
- snapshot read-only e redacção.

## 5. Auditoria final

### Funcional

- lifecycle e transições: `TaskManager`/`TaskStore` testados;
- planeamento/execução: L4/L5 e runner;
- delegação/agregação: Phase 6;
- replanning/ciclos: M28/M36.3c/d;
- verificação/conclusão: `validation.py` e testes de false completion;
- aprovação/cancelamento: L3/M37;
- persistência/recovery: L6/checkpoints;
- L0–L4: matriz acima; L5 bloqueado.

### Segurança

- autoridade central: Policy/scope/mission/ToolSpec no ponto de execução;
- aprovação exacta por fingerprint; `human_only` não é anulável por
  `--yes`/scope;
- sem segunda policy engine;
- resultados de especialistas não são prova;
- redacção de segredos no snapshot;
- sem findings CRITICAL/HIGH/MEDIUM identificados nos testes executados;
- risco residual: `--yes` é uma aprovação ampla de todas as ações não
  `human_only` naquela execução, por desenho documentado; não é aprovação
  exacta por ação.

### Fiabilidade/performance

- timeouts, cancelamento, retries, crash, concorrência: cobertos por L5/L6/M37;
- runner live, GPU, tokens e custo: **NOT VERIFIED** nesta fase;
- suite integral: **NOT RUN**.

### Manutenibilidade

- não foi criado novo scheduler/policy engine;
- interface read-only reutiliza `control.py`;
- divergência L0–L5 documentada;
- sem alterações em `agent/` fora de `control.py`/`control_cli.py`.

## 6. Git e estado

- Branch: `evolution/luna-2.0-phase5e-observability-evaluation`
- Base: `490d313e16546584a4e60ae40dd3fae6c21b258f`
- Alterações Phase 7: `control.py`, `control_cli.py`, testes e documentação.
- Sem push/merge/rebase/deploy.
- `AI_KNOWLEDGE_PLANE` OFF; sem documentos reais; Qdrant parado; sem modelos
  carregados no fim.

## 7. Limitações

- **BLOCKED:** L5 sem definição formal/mecanismo.
- **NOT VERIFIED:** runner live L0–L4 com LLM real, tokens, GPU e custo.
- **NOT VERIFIED:** suite integral.
- Aprovação `--yes` é ampla por desenho; aprovação exacta é a via interactiva
  e `ai job approve`.
- Especialistas herdam a autoridade do pai; não há allowlist adicional por
  papel.
