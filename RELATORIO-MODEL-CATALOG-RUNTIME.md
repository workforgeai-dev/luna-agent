# RELATÓRIO — MODEL CATALOG LIGADO AO RUNTIME

Data: 2026-09-18 · Missão: fechar a dívida técnica encontrada pelo `verifier` na
revisão adversarial pré-commit (findings 1-3), sem reabrir arquitectura nem
iniciar a media expansion.

---

## Finding 1 — catalog desligado do broker em produção

**Causa**: `agent/catalog.py::model_overrides_from_catalog()` existia e tinha
lógica correcta (respeita override explícito do utilizador), mas nenhum
código de produção o chamava — só testes o exercitavam. `agent/cli.py` e
`agent/runtime.py` passavam sempre `config.model_general`/`config.model_security`
directamente para `broker.decide()`, ignorando o catálogo.

**Fix**: nova função `agent/catalog.py::resolve_models(config) -> (general, security)`,
ponto único de fio `routing/config -> catalog -> broker`. Chamada nos dois
call sites reais, imediatamente antes de `broker.decide()`:
- `agent/cli.py:262-271` (linha `[exec: ...]` impressa ao utilizador)
- `agent/runtime.py:76-85` (persistência em `task.model`/`context.exec_plan`)

`broker.py` continua sem importar `catalog` — mantém-se puro/offline (0 I/O),
como o seu próprio docstring exige ("decisão ~0ms, auditável por teste"). O
catálogo resolve o nome do modelo ANTES do broker decidir; o broker continua
cego a JSON/ficheiros.

**Runtime proof**: `tests/test_broker.py::test_catalog_drives_model_in_real_runtime`
— catálogo temporário com `PRIMARY GENERAL = catalog-runtime-proof:1b`, corre
`TaskManager.run()` real (LLM mockado, sem rede), confirma
`done.model == "catalog-runtime-proof:1b"` e
`done.context["exec_plan"]["model"] == "catalog-runtime-proof:1b"`. Este teste
falha se a chamada a `resolve_models()` for removida de `runtime.py` outra vez
— é a prova exigida de que "MODEL-CATALOG = REAL RUNTIME INPUT", não só
`unit test passes` sobre `decide()` isolado.

**Regression test**: o mesmo teste acima serve de sentinela de regressão
(catalog disconnected volta a fazer o teste falhar).

---

## Finding 2 — mismatch `CONTENT` vs `CONTENT-STT/IMAGE/VIDEO/TTS/3D`

**Causa**: `model_overrides_from_catalog()` tinha `slot_cap = {"media": "CONTENT"}`,
mas nenhum modelo do catálogo declara a capability nua `"CONTENT"` — todas as
entradas de conteúdo usam sub-capabilities (`CONTENT-STT`, `CONTENT-IMAGE`,
`CONTENT-VIDEO`, `CONTENT-TTS`, `CONTENT-3D`). O lookup falhava sempre e
devolvia `None` silenciosamente; hoje inofensivo (nenhuma promoção "media" a
PRIMARY), mas pronto para mascarar um bug assim que alguém promovesse
`faster-whisper`/`kokoro-82m`/etc.

**Fix**: duas mudanças, sem esconder a incompatibilidade:
1. Removida a entrada `"media": "CONTENT"` de `model_overrides_from_catalog` —
   deixou de tentar resolver uma capability que nunca existirá. `CONTENT` cobre
   backends fisicamente distintos (faster-whisper / ComfyUI / kokoro), não faz
   sentido como UM slot de modelo de chat único (ao contrário de general/security,
   que são sempre um único endpoint Ollama).
2. Nova API explícita `ModelCatalog.model_name_for_content(kind)` em
   `agent/catalog.py`, com mapa `CONTENT_KINDS = {"stt", "image", "video", "tts", "3d"}
   -> CONTENT-*`. Kind desconhecido levanta `ValueError` (erro explícito, nunca
   fallback silencioso). Kind válido mas sem modelo PRIMARY/SECONDARY (ex.: "image"
   hoje) devolve `None` — estado honesto ("sem backend"), não um bug.

**Runtime proof**: `tests/test_nextgen.py::TestCatalog` —
`test_content_kind_resolves_stt_to_real_model` confirma que `model_name_for_content("stt")`
resolve ao modelo real do catálogo (`faster-whisper`, hoje PRIMARY).

**Regression tests**:
- `test_content_kind_experimental_returns_none_not_wrong_guess` — image/video/tts/3d
  devolvem `None`, nunca um palpite errado.
- `test_content_kind_unknown_raises_not_silent` — kind fora do mapa levanta,
  não engole.
- `test_no_bare_content_capability_in_real_catalog` — nenhuma entrada real do
  catálogo pode voltar a declarar `CONTENT` nu (guardaria a reintrodução do bug
  original).

---

## Finding 3 — estatística desactualizada em NOTAS.md

**Causa**: `NOTAS.md` linha 39 registava "13 REAL / 3 MOCK / 5 SKIPPED" da
bateria next-generation, escrito antes dos últimos ajustes da sessão anterior.
O número real (confirmado por `tests/baseline.py`) é 14 REAL / 5 MOCK / 5 SKIPPED.

**Fix**: corrigida a linha em `NOTAS.md` para "14 REAL / 5 MOCK / 5 SKIPPED / 0 FAIL".
Nenhum relatório histórico (`RELATORIO-HOST-ACTIVATION.md`,
`RELATORIO-NEXT-GENERATION.md`) foi tocado — permanecem histórico.

---

## 6. Override do utilizador continua a vencer

`tests/test_broker.py::test_catalog_never_overrides_explicit_model_override`
confirma que `AI_MODEL_GENERAL` explícito continua a vencer o catálogo mesmo
com um catálogo temporário a apontar para outro modelo. FAST/DEEP, LOCAL/REMOTE,
`--cap` forçado e a selecção de vision não foram tocados — cobertos pela suite
completa (334 passed / 20 skipped / 0 failed, orchestration 116/116, e2e 32/32,
next-gen 14 REAL/5 MOCK/5 SKIPPED/0 FAIL — sem regressões vs. baseline anterior).

---

## Estado final

```
MODEL-CATALOG = REAL RUNTIME INPUT        ✓ (prova: test_catalog_drives_model_in_real_runtime)
CONTENT capability = correct resolution   ✓ (prova: model_name_for_content + 3 regression tests)
tests green                               ✓ 334 passed / 20 skipped / 0 failed
working tree clean                        ✓ (após commit desta dívida)
```

Não foi tocado: UM790, media worker, ComfyUI, instalação de modelos, MCPs,
`.claude/test-cmd`. Ficam para missão separada.
