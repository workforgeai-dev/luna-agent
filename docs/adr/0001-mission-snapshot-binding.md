# ADR 0001 — Missão ligada ao checkpoint da task

**Estado:** aceite (Fase 1 LUNA 2.0).
**Data:** 2026-11-05.
**Contexto:** O LUNA já tem `MissionSpec` assinada, `AuthorizationScope`, `PolicyEngine` e
`mission_gate` ligados ao runtime. A missão activa era, no entanto, lida no início de cada
execução (`missions.load_active`). Uma task criada sob a missão A podia, se o operador
trocasse `state/missions/active.json` para a missão B, executar sob B.

**Decisão:** O `TaskManager.create` captura a missão activa nesse instante e grava no
checkpoint da task:

```json
{"mission_bound": true, "mission": { ... MissionSpec assinada ... }}
```

O runtime resolve a missão com `missions.resolve_for_task(task, config)`:

- com binding: usa o snapshot assinado;
- sem binding: fallback legado à missão activa;
- snapshot inválido/adulterado: missão artificial expirada, fail-closed.

**Alternativas:**

1. Manter a missão global por sessão — simples, mas permite alteração de autoridade em
   voo.
2. Copiar apenas `mission_id` e reler o ficheiro — falha se o ficheiro for alterado.
3. Guardar a `MissionSpec` completa assinada — escolhida: resiste a troca, remoção e
   edição do ficheiro; a assinatura HMAC é verificada.

**Consequências:**

- Tasks antigas/directas continuam a usar a missão de sessão (compatibilidade).
- Uma missão expirada continua a expirar no gate; o binding não prolonga autoridade.
- O checkpoint cresce com um objeto pequeno; não inclui a chave HMAC.
- A missão de uma task não pode ser alargada por uma segunda sessão.

**Evidência:**

- `agent/missions.py::bind_task`, `resolve_for_task`;
- `agent/taskmanager.py::create`;
- `agent/runtime.py`;
- `tests/test_missions.py` (inclui troca de missão e snapshot adulterado).
