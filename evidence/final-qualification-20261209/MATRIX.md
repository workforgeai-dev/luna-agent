# Matriz de componentes (2026-12-09)

| Componente | Implementação real | Testes/evidência | Lacunas | Risco | Ação |
|---|---|---|---|---|---|
| PolicyEngine / autoridade central | `agent/policy.py` + scope/mission | 170 testes de segurança; live deny | nenhuma material | baixo | manter |
| AuthorizationScope / MissionSpec | assinatura/HMAC, binding à task | testes scope/mission; live | nenhuma material | baixo | manter |
| TaskManager / estados | checkpoints assinados, locks | suite + testes L6 | nenhuma material | baixo | manter |
| RuntimeExecutor / WorkspaceSandbox | bwrap, leases, write-back | testes P1-C; host-dependentes no sandbox | sandbox não prova cgroup/root | médio (ambiente) | correr no host |
| Team / hierarchy / delegation | planner→subtasks, ownership | 238 testes + live 4/4 | nenhuma material | baixo | manter |
| Budget / limites | L4.1/L4.2, steps/writes/net | 43 testes + live steps=1 | nenhuma material | baixo | manter |
| Validation / verification | determinística + M29 | live injection INCOMPLETE; oráculos | critérios ambíguos podem bloquear (fail-closed) | baixo | manter |
| Jobs / supervisor | systemd scope + worker | host 2 passed; collector 9 testes | sem log host nesta sessão | médio (evidência) | registar host |
| Leases / fingerprints | P1-C universal | testes P1-C | nenhuma material | baixo | manter |
| MCP / tools | registry + sandbox/net | testes MCP/rede | wrapper histórico corrigido | baixo | manter |
| Model routing / gateway | catálogo + broker + placement | live qwen4; strict mission | SECURITY depende de cy4k | médio (dependência) | instalar/decidir |
| Memory / Knowledge Plane | SQLite/Qdrant, proveniência | testes 5A–5E | live com memória off | baixo | manter |
| Observabilidade | EventLog + eventos novos | logs live e host | nenhuma material | baixo | manter |
| bwrap / systemd / cgroups | sandbox real | host jobs OK; sandbox bloqueado | cgroup2 ausente no sandbox | médio (ambiente) | host |
| Qdrant gate | podman efémero + VFS | testes com fakes; tentativa VFS | storage overlay/Btrfs | alto (ambiente) | desbloquear no host |
