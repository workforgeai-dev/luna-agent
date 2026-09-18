# Plano de commit (preparado, não executado)

O repositório tem 49 ficheiros por commitar: trabalho da expansão de capacidades
(manhã de 2026-09-18) e da activação no host + quality gates (tarde). Nada foi
commitado sem revisão. `git diff --check` está limpo e não há segredos reais nos
ficheiros (os `sk-...`/`ghp_...` que aparecem são fixtures dos testes de redacção).

Três commits, por natureza do conteúdo:

```bash
cd ~/ai

# 1. CÓDIGO — capacidades novas e quality gates
git add agent/ bin/
git commit -m "capacidades e quality gates: superfícies, media tools, jobs, validação por nível

- superfícies code/content/data/docs/ops/research sobre o mesmo core
- media: probe, convert, frames, transcribe, image_describe (registo aditivo)
- jobs: resume/approve na CLI, lock por job, aprovação de uso único
- validação: checks com nível execution/content e veredicto EXECUTED
- conteúdo falhado faz a task FAILED (deixou de haver COMPLETED com FAIL)"

# 2. TESTES — regressão, baterias e gates
git add tests/
git commit -m "testes: quality gates, bateria next-generation e baseline reproduzível

- tests/test_quality_gates.py: execução vs conteúdo, 27 casos
- tests/next_generation_benchmark/: 24 casos, REAL/MOCK/SKIPPED explícitos
- tests/baseline.py: baseline num comando, skips com categoria obrigatória
- tests/_env.py: sondas de ambiente partilhadas (nada é assumido)"

# 3. DOCUMENTAÇÃO — catálogo, relatórios e runbooks
git add DOCS/ README.md MODEL-CATALOG.json MODEL-CATALOG.md NOTAS.md COMMIT-PLAN.md \
        RELATORIO-HOST-ACTIVATION.md RELATORIO-NEXT-GENERATION.md experiments/
git commit -m "docs: catálogo com números medidos, relatório de activação e runbooks

- MODEL-CATALOG com latências e qualidade medidas no host (markdown gerado do JSON)
- RELATORIO-HOST-ACTIVATION: baseline, falso COMPLETED, UM790, limitações
- NOTAS.md: invariantes e armadilhas que têm de sobreviver à sessão
- UM790-CHECKLIST: procedimento para descobrir o endereço novo do servidor"
```

Verificar antes: `git status`, `git diff --check`, `python3 tests/baseline.py`.
