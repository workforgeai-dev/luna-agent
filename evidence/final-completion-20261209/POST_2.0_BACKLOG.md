# POST_2.0_BACKLOG — melhorias futuras (não são critérios de conclusão)

1. **Piloto Inspect AI** num venv isolado: tasks multi-turn com o `agent.cli`,
   scorer determinístico para artefactos e testes em que o agente deve falhar.
   Não substituir o orquestrador.
2. **Piloto Promptfoo** local, sem credenciais: injeção, jailbreak, data leakage,
   policy bypass; alvos mock, nada remoto.
3. **OpenTelemetry**: export OTLP local opcional para missões/planeamento/
   ferramentas/autorizações, sem Collector permanente.
4. **OpenSandbox**: comparação formal com a sandbox P1-C (leases, write-back,
   cgroups, rede); só adotar com ganho medido.
5. Fixar a imagem Qdrant por digest no gate.
6. Benchmark dos modelos `ornith-1.5:35b` e `qwen4-heretic:smx4_l` (um de cada
   vez, com preflight de RAM).
7. Cobertura de `benchmarks/` e `experiments/` pelo guard de Qdrant (hoje só
   pytest).
8. Soak de 4 h com a versão final e relatório de estabilidade.
