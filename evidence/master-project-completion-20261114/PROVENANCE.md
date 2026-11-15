# Provenance e estado live (2026-11-14)

Base HEAD e9ebd567c1fa73f9344ce0b6747210886b593454. Nada commitado.

## Evidência consolidada (cp -an, sem sobrescrever; verificada com sha256sum -c, 27/27 OK)
- Origem: /home/elromeu/ai-worktrees/luna2-final-reliability/evidence/{final-qualification-closure-20261111,master-project-completion-20261114/logs} (origem intacta)
- Em falta no destino: final-qualification-closure-20261111/ inteiro e master-project-completion-20261114/logs/. Nenhum ficheiro divergente.
- Não verificado: tools/__pycache__/oracle_strict.cpython-314.pyc copiado mas fora da lista de hashes (artefacto gerado).
- runs/e2e-1/stdout.log tem 0 bytes: o E2E real de 2026-11-11 nunca produziu saída (preflight rc=6). Não é prova live.
- logs/suite-baseline.log: suite iniciada 20:43:44Z, exit=124 (timeout) 21:38:44Z, ~70% concluída, sem sumário final. Não é resultado de teste.

## SHA-256 (caminhos relativos a evidence/)
```
7fb9c1a6bf32630f2ec46909992cad840af03ac3cc5ed5e6492a23dec6d92a81  final-qualification-closure-20261111/logs/b1-team-deterministic.log
ed1f6714a3d17dfa0d39db16f720823425e185e6631d8039f213474b64b38deb  final-qualification-closure-20261111/logs/b2-planner-failure.log
a4c120a434c76f12ad56b9839e7e03cbcab20c7549c72f60568e32e237c08e92  final-qualification-closure-20261111/logs/b3-agent-runtime-hier-verif.log
4b404b9f50393657299602513a38d2dc2732c3f0ddbba77ed2895c4fdf8ed61c  final-qualification-closure-20261111/logs/b4-strict-evidence.log
e58c00a336bb55b8a0d4dc912c97451a9b4b69bea53b6526d76b6738e2e8ab0b  final-qualification-closure-20261111/logs/b5-authz-hardening.log
92584c79a51c0d5b153acf23105fcb5077eb06aad10e8d1dbe9a2f0f2f9fc20c  final-qualification-closure-20261111/logs/b6-delegation-artifacts-sandbox.log
64a7be673aee221f089d38063d746f10dec307175aa5d5c4977d83efbf5f419b  final-qualification-closure-20261111/logs/c0-prefix-red-on-HEAD.log
c9a39f30f9c00ff6468a3f8648ab300d5093d1d4321776d0d08c713b2ef19abc  final-qualification-closure-20261111/logs/c1-postfix-team-deterministic.log
b707fd4bd895e6e333b52fc01b288038462182664fcb06f1e31e591637f7f055  final-qualification-closure-20261111/logs/c2-postfix-planner-failure.log
90affca7522cf58705de2f917a685bda7cbfa6a2a96b3bf95f947b4cb8fd4816  final-qualification-closure-20261111/logs/c3-postfix-agent-runtime-hier-verif.log
194b79955e00b84de3848118923b6d974b6f12b37663b7dee2da6997420ea55f  final-qualification-closure-20261111/logs/c4-postfix-strict-evidence.log
788fd1c1734aa9c594dfac366e9261c597f4f1ce3643af3f06b7acccdb73dd46  final-qualification-closure-20261111/logs/c5-postfix-authz-hardening.log
0c654ed0791106216c43a75d4020040aafe7a3646f9f822234402a6e1b5cfd30  final-qualification-closure-20261111/logs/c6-postfix-delegation-artifacts-sandbox.log
731a570a330cf1badb4f530521a0758002fbd252cdcdf432409a755c2a5ab31d  final-qualification-closure-20261111/logs/environment-check-2.log
6dba4b99d2257b86a8990828a99314d042659ea8248142071cfef1729aeb70c0  final-qualification-closure-20261111/logs/environment-check-3.log
9b122891231a992951e1aac2d5769ca436a97d95681482fa61216003f14d52c0  final-qualification-closure-20261111/logs/preflight-refusal.log
d6051043bc326000c77d8d36d0a2cd8e14464ee3b2d3a23982c418485efdf39d  final-qualification-closure-20261111/logs/probe-role-infra-after-fix.log
2e7e7ea9344e8c1891af100ec04dac0802d8bbdabd875c00f0f614cfdaf2f3db  final-qualification-closure-20261111/logs/probe_role_infra.py
660ecf0288900685a23172c33f9cd1dadf10b048ba9977eb0bfcf700bb377bbc  final-qualification-closure-20261111/tools/oracle_e2e.py
59aeec6b252b2355469669fe9e31a1a5dd66270dc2e167bad39cdb9078c2f4a9  final-qualification-closure-20261111/tools/oracle_strict.py
1bdd8eea2c66c6b06ad11689f0927230f357151d041a9870f5adba2b7b5f1324  final-qualification-closure-20261111/tools/preflight.sh
dffd934f3b19301bd486ffad581dc8327915dc0bc4b952d8e0d0825896a85351  final-qualification-closure-20261111/tools/run_live_e2e.sh
dc4c5f63c61357052481d83bccee735262a94aae4bbc60660296122881747a18  final-qualification-closure-20261111/tools/run_live_strict.sh
1fdf460cfdcdeb9a87c44d6caf85b083a20b71fc86038275693359649623cd13  final-qualification-closure-20261111/runs/e2e-1/effective-env.txt
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  final-qualification-closure-20261111/runs/e2e-1/stdout.log
c5a3fb8a1f1a4007f9b68daa21ab0294f1f6ab4df4dc085364e5037f4c5a4cb9  master-project-completion-20261114/logs/suite-baseline.log
3cff807c8e89af6728448da150aaeab32addd80aea3a1b8794fa35c26314e304  master-project-completion-20261114/logs/suite-baseline.start
```

## Preflight local, 2026-11-14 (read-only, preflight.sh)
```
REFUSE: 4 processo(s) AICO ativos
curl: (7) Failed to connect to 127.0.0.1:11434 after 0 ms: Could not connect to server
REFUSE: Ollama inacessível em http://127.0.0.1:11434
exit=4
```
Causas: AICO ativa (aico-mission-36 pytest + postgres + worker), ollama.service inactive (nenhum processo), Qdrant luna-qdrant Exited, jogo Steam ativo com game-guard a correr. Live NÃO tentado.


## Runs live pos-correcao (2026-11-15), HEAD e9ebd567 + diff nao commitado
Harness: final-qualification-closure-20261111/tools/run_live_strict.sh (inalterado). Modelo qwen3.6:35b-a3b, digest 096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47, Ollama local 127.0.0.1:11434.
| run | run_id | oraculo | acoes | nota |
|---|---|---|---|---|
| live-1 (pre-correcao) | b4844a3c5dac4245a4a1c4e56920fa19 | FALHOU | 8 | sub-t4 reescreveu relatorios |
| live-2 | 12ededa0ebd546d5854f24354b426685 | ok | 4 | valida |
| live-3 | 1eb0ce808e554fc99c89a009bbce46e7 | FALHOU | 4 | summary sem os nomes dos relatorios (modelo ignorou hint correto) |
| live-4 | ed4f9fd8ac7a46b2baa3b787c9182ea7 | ok | 4 | valida |
| live-5 | b43188773fe641a987eda62db0390bd3 | ok | 4 | valida |
Hashes de todos os ficheiros: MANIFEST.sha256 (desta pasta).
Interferencia conhecida: o hook de fecho corria pytest em ~/ai em paralelo as runs (nao verificado se afetou latencia).


## Notas de integridade (2026-11-15)
- "Live NÃO tentado" na secção de preflight de 2026-11-14 é histórico (Ollama inativo, AICO ativa nesse dia). Em 2026-11-15 o preflight deu rc=0 e as runs foram feitas com autorização explícita do utilizador.
- Qdrant (luna-qdrant) estava parado durante todas as runs; Knowledge Plane OFF. O oráculo regista em `errors_recorded` "[infrastructure] desfecho de skill falhou: KnowledgeUnavailable: PUT /collections/ai_skills: Connection refused" nas runs 1 a 5. É um erro pós-processamento (outcome learning), não afeta artefactos nem o oráculo; fica registado, não omitido.
- Correção final do hint e portão de propriedade: ver docs/architecture/LUNA-2.0-FINAL-RELIABILITY-QUALIFICATION.md §11. As runs live 2, 4 e 5 foram feitas com a versão do código anterior a `_own_artifact`/`_declared_owner` (diff_sha anterior); NÃO foram repetidas com o código final por decisão do utilizador (só se as evidências forem íntegras e os critérios demonstrados). O código final tem regressão e suites próprias, não prova live própria.
- Suite canónica FINAL (isolada da rede, worktree correto, código final): logs/canonical-suite-final2.log = 19 failed, 8762 passed, 120 skipped, exit 1, 567 s. logs/canonical-suite-final.log é a corrida anterior (código antes de `_declared_owner`: 8759 passed, mesmas 19 falhas); fica preservada. Delegação: logs/delegation-suites-final2.log (319 passed, 1 skipped). Os `diff_sha` dos logs diferem porque o §11 do doc (tracked) foi editado entre o arranque das duas corridas; `agent/team.py` e o teste não mudaram (inferência por mtime, não reproduzida). Falhas pré-existentes confirmadas no HEAD limpo: logs/baseline-head-19-failures.log.
