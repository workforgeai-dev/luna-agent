# UM790Pro, auditoria de preservação de dados e pré-limpeza

Data: 2026-10-03
Natureza: inspeção read-only no UM790Pro mais escrita exclusiva de backups no laptop.
Nada foi apagado, parado, reiniciado ou reconfigurado em nenhuma das máquinas.
Único efeito no UM790: criação de 4 snapshots Qdrant via REST, a pedido desta fase.

Acesso usado: `ssh um790-media` (chave sem passphrase `~/.ssh/luna_um790_media`, utilizador
`luna-media`, sem sudo, sem acesso a `docker.sock`).

---

## FACTO CONFIRMADO

### Qdrant do UM790

Versão 1.18.3 (commit db8fa43), a escutar em `127.0.0.1:6333`/`6334`. Storage em
`/opt/ai-stack/qdrant_storage` (514M, `erico:erico`, `drwxrwxr-x`). **26 coleções, 0 aliases,
0 snapshots existentes antes desta sessão.**

| Coleção | Pontos | Vetores indexados | Vetores | Disco |
|---|---:|---:|---|---:|
| `kb_hybrid` | 25703 | 53677 | `dense` 1024/Cosine + sparse `sparse` | 215M |
| `kb` | 23621 | 22601 | `default` 1024/Cosine | 155M |
| `ai_skills` | 4148 | 0 | `default` 1024/Cosine | 66M |
| `ai_memory` | 643 | 0 | `default` 1024/Cosine | 10M |
| `buzz_semantic_cache` | 269 | 0 | `default` 1024/Cosine | 6.3M |
| `closeout0927_mem` | 155 | 0 | `default` | 4.5M |
| `buzz_memory` | 78 | 0 | `default` | 5.1M |
| `closeout0927_skills` | 72 | 0 | `default` | 3.7M |
| `m341_mem` | 35 | 0 | `default` | 3.2M |
| `closeout0927_docs` | 34 | 0 | `default` | 3.0M |
| `m32_exp_skills1` | 33 | 0 | `default` | 3.7M |
| `m32_exp1` | 32 | 0 | `default` | 3.1M |
| `m34_mem` | 16 | 0 | `default` | 2.9M |
| `m31_exp2`, `m31_exp3`, `m31_exp_skills3` | 14 cada | 0 | `default` | 2.8-3.1M |
| `m31_exp_skills2` | 13 | 0 | `default` | 3.1M |
| `m34_skills` | 12 | 0 | `default` | 2.8M |
| `m31_exp_skills` | 11 | 0 | `default` | 2.9M |
| `m31_exp` | 10 | 0 | `default` | 2.8M |
| `m341_skills`, `m35_mem` | 8 cada | 0 | `default` | 2.8M |
| `ai_memtest_ad424776` | 5 | 0 | `default` | 2.5M |
| `m30_1_exp` | 4 | 0 | `default` | 2.2M |
| `m35_skills` | 3 | 0 | `default` | 2.1M |
| `ai_documents` | **0** | 0 | `default` | 2.3M |

Todas em `status: green`, `optimizer_status: ok`, 8 segmentos cada.

### Corpus `/opt/ai-stack/KB`

382M, 2897 ficheiros, 440 diretórios, 1 link simbólico. **Todos os mtime em 2026-07.**

Estrutura: `hacktricks` 313M, `owasp-wstg` 34M, `payloads` 22M, `index.npy` 8.6M,
`chunks.jsonl` 5.2M, `awesome-pentest` 328K.
Tipos: 1336 `.md`, 980 `.png`, 80 `.txt`, 67 `.jpg`, 56 `.sample`, 26 `.yml`, 25 `.svg`,
20 `.py`, 18 `.zip`, restantes residuais.

SHA256 por ficheiro em `manifests/KB-files-sha256.txt`, cujo SHA256 global é
`fcb29cad6ce443bb2d8095a277c69d413418630ab519bf61d2b4e199d4f8bbac`.

### Serviços RAG

| Unidade | Estado | Desde | ExecStart |
|---|---|---|---|
| `rag-sparse.service` | enabled, active, MainPID 8477, 2 restarts | 2026-10-02 06:46:34 UTC | `/home/erico/rag-rerank/venv/bin/python /home/erico/rag-sparse/server.py` |
| `rag-rerank.service` | enabled, active, MainPID 8499, 1 restart | 2026-10-02 06:46:34 UTC | `/home/erico/rag-rerank/venv/bin/python /home/erico/rag-rerank/server.py` |

`rag-rerank` é descrito na própria unidade como **fastembed jina-v2-multilingual**, não
bge-reranker. Contratos testados ao vivo nesta auditoria:

```
POST 127.0.0.1:8092/  {"query":"test injection"}
  -> {"indices":[1046968773,1167338989],"values":[1.0,1.0]}
POST 127.0.0.1:8091/  {"query":"sql injection","documents":["sql injection basics","cooking pasta"]}
  -> {"scores":[1.4993765354156494,-3.741528034210205]}
```

Coincidem exatamente com o contrato que `agent/knowledge.py` espera.

Portas em escuta no UM790: `4000`, `8080`, `8091`, `8092`, `6333`, `6334`, `11434`.
**`8081` não está em escuta** e `8080` responde HTML Next.js, portanto **nem `tei-embed`
nem `tei-rerank` estão a correr**; a porta 8080 pertence hoje a outra aplicação.

### Pipeline da KB (o que é reproduzível)

- `/opt/ai-stack/kb_ingest.py`: `KB/**/*.md` para `KB/chunks.jsonl` mais `KB/index.npy`.
- `/opt/ai-stack/kb_reindex_qdrant.py`: `chunks.jsonl` mais TEI em `:8080` para a coleção
  `kb`, com `DELETE` e recriação (idempotente por destruição). Como o TEI já não corre,
  **este script não é executável no estado atual do UM790**.
- **Nenhum ficheiro legível em `/opt/ai-stack` menciona `kb_hybrid`.** O construtor do índice
  híbrido não é recuperável por este acesso.

### Comparação feita com Qdrant efémero, sem tocar no runtime

Para ler as coleções locais sem arrancar o `luna-qdrant` (que está `Exited (143)` desde
2026-10-01), copiei o volume `luna-qdrant` para `/tmp/luna-audit/qcopy` e corri um Qdrant
descartável em `127.0.0.1:7333` sobre a cópia. O contentor `luna-qdrant` permaneceu parado
do princípio ao fim, e o contentor efémero foi removido no fim.

### LUNA no laptop, depois dos backups

| Superfície | Resultado |
|---|---|
| `ai doctor` | `OPERACIONAL COM AVISOS`; TUNEL WARN, UM790 OFFLINE, RAG e MEMORY DEGRADED, SECTOOLS 26 ferramentas OK, MCP 1 servidor OK |
| `ai` one-shot com escrita | `Validação: PASS`, `entregavel:fase8.txt`, ficheiro escrito |
| `ai --team` | `Validação: PASS`, `entregavel:fase8b.txt`, ficheiro escrito |
| planner e gate de segurança | pedido ambíguo levou a `WAITING_CONFIRMATION` com passo `run [DESTRUCTIVE]` bloqueado à espera de confirmação, que recusei nesta fase |
| `ai documents status` | `projeto=wd-10065bb0 documentos=0` |
| `ai memory health` | `memória indisponível`, `127.0.0.1:6333 Connection refused` |
| escrita de memória e skills | falha `[infrastructure] KnowledgeUnavailable` em `PUT /collections/ai_skills` e `POST /collections/ai_memory/points/scroll` |

A degradação de memória e RAG é a mesma de antes desta sessão e tem causa local (contentor
`luna-qdrant` parado), não no UM790. Não arranquei esse contentor, para não mascarar o estado.

### UM790 depois dos backups

`healthz check passed`; 26 coleções; `ai_memory` 643, `ai_skills` 4148, `kb` 23621,
`kb_hybrid` 25703, `ai_documents` 0, todas green; `rag-sparse` e `rag-rerank` active;
corpus 382M e 2897 ficheiros. Estado idêntico ao do início, mais 1 snapshot por coleção
salvaguardada.

---

## ESTADO HISTÓRICO

- Stack TEI (`rag-up.sh`, `tei-embed:8080`, `tei-rerank:8081`, rede `aistack` MTU 1420)
  documentada e não a correr. `/opt/ai-stack/tei-data` ocupa 4.3G e contém apenas as caches
  HF `models--BAAI--bge-m3` e `models--BAAI--bge-reranker-v2-m3`, ambas redescarregáveis.
- 18 coleções de experiência e teste: `closeout0927_{docs,mem,skills}`, `m30_1_exp`,
  `m31_exp`, `m31_exp2`, `m31_exp3`, `m31_exp_skills`, `m31_exp_skills2`, `m31_exp_skills3`,
  `m32_exp1`, `m32_exp_skills1`, `m34_mem`, `m34_skills`, `m341_mem`, `m341_skills`,
  `m35_mem`, `m35_skills`, `ai_memtest_ad424776`.
- Última escrita no UM790: `ai_memory` 2026-09-30 21:56, `ai_skills` 2026-09-30 22:27.
- Última escrita no Qdrant local: `ai_memory` 2026-09-28 11:36, `ai_skills` 2026-09-28 21:43.
  **O histórico mais recente de memória e skills está no UM790, não no laptop.**
- Sem cron relacionado com RAG no UM790 (`/etc/cron.d` tem apenas `e2scrub_all`, `john`,
  `sysstat`). Nenhuma unidade `tei*` registada.
- Observação fora de âmbito, registada por ser material para decidir o destino do host:
  `/opt/ai-stack/CVE-KGRAG` ocupa 19G, `robin` 683M, `gateway` 682M.

---

## COMPARAÇÃO LOCAL / REMOTO

Hash de conteúdo normalizado por payload. Chave de negócio `mem_id` para memória e
`skill_id` para skills. IDs de ponto são UUID e **não têm uma única sobreposição**, logo a
comparação por ID isolada não serve de prova e foi complementada por hash.

| Coleção | Remoto | Local | BOTH_IDENTICAL | BOTH_DIFFERENT | REMOTE_ONLY | LOCAL_ONLY | Conteúdo único remoto |
|---|---:|---:|---:|---:|---:|---:|---|
| `ai_memory` | 643 pts | 10 pts | 0 | 0 | 643 | 10 | 478 de 479 hashes distintos |
| `ai_skills` | 4148 pts | 1152 pts | 0 | 0 | 4148 | 1152 | 140 de 187 hashes distintos |
| `kb_hybrid` | 25703 pts | **não existe** | 0 | 0 | 25703 | 0 | 100% |
| `kb` | 23621 pts | **não existe** | 0 | 0 | 23621 | 0 | 100% |
| `ai_documents` | 0 pts | **não existe** | 0 | 0 | 0 | 0 | nada a preservar |

Detalhe que fecha a questão da unicidade:

- `ai_memory`: 326 `project_id` distintos no remoto contra 5 no local, 1 em comum
  (`ai-9d9dc235`). Apenas 1 hash de conteúdo coincide entre os dois lados.
- `ai_skills`: 4134 `project_id` distintos no remoto contra 1148 no local, 9 em comum. 47
  hashes de conteúdo coincidem, ou seja skills aprendidas independentemente nos dois lados;
  140 existem só no remoto e 6 só no local.
- Esquema de payload idêntico nos dois lados (18 chaves em memória, 26 em skills), logo a
  divergência é de dados e não de formato.

**Conclusão factual: o remoto não é réplica do local. É um conjunto maior, mais recente e
em grande parte único. Apagá-lo sem backup destruiria dados não reproduzíveis.**

Exportações legíveis guardadas em `compare/export-{remote,local}-ai_{memory,skills}.json.gz`
e listas de IDs por categoria em `compare/cmp-ai_memory.json` e `compare/cmp-ai_skills.json`.

---

## BACKUPS

Raiz: `/home/elromeu/backups/um790-preservation-2026-10-03/` (784M).
Manifest global com SHA256 de todos os ficheiros: `MANIFEST-GLOBAL.sha256`, ele próprio
`8869e06277756b95789016bfb05bbe9624d678ac71d465361194cb9dbf353736`.

| Origem | Destino | Bytes | SHA256 | Verificação | Recuperabilidade |
|---|---|---:|---|---|---|
| Qdrant UM790 `ai_memory` | `qdrant-snapshots/ai_memory-69714190933297-2026-10-03-08-13-52.snapshot` | 8949248 | `989a4812b57e1f433c868ceba16e9fc0bf1bdecc83f95b6eafaf18d358c589ae` | tamanho exato, SHA256 igual ao checksum calculado pelo próprio Qdrant na origem, tar com 19 entradas | **restauro real executado: 643 pontos, green** |
| Qdrant UM790 `ai_skills` | `qdrant-snapshots/ai_skills-69714190933297-2026-10-03-08-13-53.snapshot` | 66838528 | `29c8d5350c0249b02790bff926ff74b649772b8c799181c8c6eae72c8c4c3f7a` | idem, tar com 20 entradas | **restauro real: 4148 pontos, green** |
| Qdrant UM790 `kb` | `qdrant-snapshots/kb-69714190933297-2026-10-03-08-13-53.snapshot` | 160976896 | `9ce838142f11d890084952d5d6e2ec1f3e74da76d32fb43767d6b60b88e17f02` | idem, tar com 20 entradas | **restauro real: 23621 pontos, green** |
| Qdrant UM790 `kb_hybrid` | `qdrant-snapshots/kb_hybrid-69714190933297-2026-10-03-08-13-54.snapshot` | 224367104 | `1dcf4f25e6291d1b47537a48f331780c9ce3760b0c2b12eadd757a783ee3286d` | idem, tar com 20 entradas | **restauro real: 25703 pontos, 53677 vetores indexados, pesquisa densa e pesquisa sparse ambas a devolver resultados** |
| `/opt/ai-stack/KB` | `kb-corpus/KB-corpus-2026-10-03.tar.gz` | 358936842 | `1f94ed7ade1c4bb429b5b27b8cde457da6d49c9838b89dbc2ba9c344ff332d69` | **2897 de 2897 ficheiros com SHA256 igual ao da origem, 0 divergências, 0 ausências**, 440 dirs, 1 link | extração direta com paths relativos, owner numérico e timestamps preservados |
| Unidades e scripts RAG | `rag-config/` | 14K | ver manifest | conteúdo legível e completo | reconstrução das unidades e do pipeline `kb` |
| Metadados Qdrant | `manifests/remote-collections-detail.txt`, `remote-qdrant-du.txt`, `snapnames.txt` | 30K | ver manifest | inventário integral das 26 coleções | referência |

Prova de recuperabilidade: os quatro snapshots foram restaurados num Qdrant 1.18.3 descartável
(`127.0.0.1:7333`, sobre cópia de volume em `/tmp`) e devolveram exatamente as contagens de
origem. No `kb_hybrid_rt` restaurado, uma pesquisa densa com vetor aleatório devolveu hits com
payload `{src, text}` e uma pesquisa sparse com `indices` reais devolveu scores 9.44 e 9.31.
Isto demonstra que o índice híbrido sobrevive ao ciclo snapshot, transferência e restauro.

Os snapshots **continuam também no UM790** (1 por coleção). Atenção: o Qdrant do UM790 foi
arrancado por `rag-up.sh` sem volume montado em `/qdrant/snapshots`, logo esses ficheiros
vivem na camada de escrita do contentor e **desaparecem se o contentor for recriado**. A cópia
autoritativa é a do laptop.

### Lacuna declarada

`/home/erico` é `drwxr-x---+`. Com a chave `luna-media` **não é possível ler
`/home/erico/rag-sparse/server.py`, `/home/erico/rag-rerank/server.py` nem o venv**, por isso
o código dos dois serviços RAG e a lista de dependências **não estão salvaguardados**. O
contrato de API dos dois está integralmente caracterizado (secção FACTO CONFIRMADO), o que é
suficiente para reimplementar, mas não é o mesmo que ter o original.

---

## CANDIDATOS A LIMPEZA

Classificação apenas. Nada foi apagado.

### SAFE_LATER

| Candidato | Local | Tamanho | Último uso conhecido | Referências | Motivo |
|---|---|---:|---|---|---|
| `ai_documents` remoto | Qdrant UM790 | 2.3M | nunca teve pontos | código ativo (`agent/documents.py`, `config.py`), mas a coleção é criada na primeira ingestão | 0 pontos, nada a perder |
| `ai_memtest_ad424776` | Qdrant UM790 | 2.5M | corrida de testes | `tests/test_memory.py:94` cria `ai_memtest_<uuid>` e devia removê-la | sobra de teste que ficou órfã |
| `closeout0927_docs`, `_mem`, `_skills` | Qdrant UM790 | 11.2M | fecho de 2026-09-27 | `tests/test_freeze_a4_rag_ghosts.py` usa o prefixo e limpa no fim | sobras de um closeout concluído |
| `m30_1_exp`, `m31_exp*`, `m32_exp*`, `m34_*`, `m341_*`, `m35_*` | Qdrant UM790 | ~45M | benchmarks M30 a M35 | `tests/benchmark_m34_longhorizon.py:44`, `benchmark_m35_stress.py:44`, `benchmark_m341_closure.py:34`, `m34_evolution_drive.py:33` definem os nomes por env | os benchmarks recriam as coleções quando correm; os dados não são entrada de nada |
| `/opt/ai-stack/tei-data` | UM790 | 4.3G | stack TEI desligada | só `rag-up.sh` | apenas caches HF de bge-m3 e bge-reranker-v2-m3, redescarregáveis, e já existem equivalentes locais |
| MEDIA WORKER do UM790 | n/a | n/a | retirado | comentário em `agent/broker.py` | já não existe caminho de código |

### REQUIRES_MIGRATION

| Candidato | Porque não pode sair agora |
|---|---|
| `rag-sparse.service` em `:8092` | sem equivalente no laptop; sem ele o `rag_vector_mode hybrid` perde a componente BM25 |
| `rag-rerank.service` em `:8091` | o `reranker.service` local escuta em `:8192` com `llama-server` e bge-reranker, modelo e contrato diferentes do fastembed jina-v2 que o LUNA consome; `AgentConfig.rerank_url` aponta para `:8091` |
| `kb_hybrid` enquanto não estiver restaurado localmente | é a única fonte de retrieval documental do LUNA |
| `/opt/ai-stack/KB` enquanto não houver pipeline local | é a fonte para reconstruir chunks e índices |

### REQUIRES_DECISION

| Candidato | Decisão em aberto |
|---|---|
| `kb` (23621 pts, 155M) | legado, nenhuma config do LUNA aponta para ele; já tem snapshot verificado; só falta decidires se guardas o legado ou o descartas |
| `/home/erico/rag-sparse`, `/home/erico/rag-rerank`, respetivo venv | tens de copiar com a tua conta `erico`, não é acessível por `luna-media` |
| Toda a superfície OSINT dependente do UM790 | migrar ou descontinuar, ver secção seguinte |
| `CVE-KGRAG` 19G, `robin` 683M, `gateway` 682M, aplicação em `:8080`, litellm em `:4000` | classe B, não LUNA, destino a decidir separadamente |

### KEEP

- `ai_memory` e `ai_skills` remotos até o conteúdo único (478 e 140 hashes) ser importado
  localmente ou explicitamente descartado por ti.
- `buzz_memory` e `buzz_semantic_cache`, pertencem à stack BUZZ.
- Qdrant do UM790 como serviço, enquanto hospedar as coleções acima.

---

## DEPENDÊNCIAS RESTANTES

### RAG híbrido

`AgentConfig` aponta para `127.0.0.1:8091` e `127.0.0.1:8092`, que só respondem quando o
túnel SSH para o UM790 está aberto. Sem túnel, `agent/knowledge.py` degrada para denso puro
ou retrieval vazio, e `doctor` reporta WARN. O índice `kb_hybrid` não existe no laptop. Logo o
RAG documental do LUNA **continua funcionalmente dependente do UM790**, mesmo que nenhum
processo do LUNA tenha contactado o UM790 nesta sessão nem na anterior.

### OSINT

Dependências confirmadas hoje, por leitura dos ficheiros vivos:

| Ficheiro | Dependência |
|---|---|
| `~/.config/fish/functions/osint.fish` | abre `ssh -p 2222 ... -L 11435:localhost:11434 -L 6333:localhost:6333 erico@192.168.1.199`, 2 ocorrências |
| `~/osint/bin/um790` | `192.168.1.199`, forwards 11435 e 6333, consumo em `localhost:11435` |
| `~/osint/bin/um790-kb` | idem, mais cliente de `kb_hybrid` |
| `~/osint/bin/um790-vault` | `192.168.1.199` |
| `~/osint/bin/um790-find` | `192.168.1.199` |
| `~/osint/bin/osint-findings` | `192.168.1.199` |
| `~/osint/bin/osint-preflight` | `192.168.1.199` |
| `~/osint/bin/clone-verify` | `192.168.1.199` |
| `~/.config/aichat/functions/tools/{heavy_scan,recon_deep,zap_scan,mobile_scan,secret_scan}.sh` | SSH direto para `192.168.1.199:2222` |
| `~/.config/aichat/functions/tools/{kb_search,kb_search_server,dup_check}.sh` | via `~/osint/bin/um790-kb` |
| `~/.config/aichat/config.yaml` | provider `um790` em `http://localhost:11435/v1` |

`~/osint/bin/game-mode` não tem dependência de rede do UM790. Os restantes 121 tools de
aichat não foram individualmente auditados nesta fase, apenas os que referenciam o UM790.
Nada aqui foi modificado.

### Dados únicos

`kb_hybrid`, `kb`, corpus KB, e as 478 memórias e 140 skills de conteúdo exclusivamente
remoto. Todos agora com backup verificado no laptop.

---

## RISCO

O que se perderia, hoje, se cada componente fosse apagado **sem** o backup desta sessão:

| Componente | Perda |
|---|---|
| `kb_hybrid` | todo o retrieval documental do LUNA, 25703 chunks e 53677 vetores; não reconstruível sem o corpus, sem um embedder bge-m3 e sem o construtor híbrido, que não é legível |
| `/opt/ai-stack/KB` | 2897 ficheiros de hacktricks, OWASP WSTG, payloads e awesome-pentest, mais `chunks.jsonl` e `index.npy`; reclonável da internet mas não na versão de 2026-07 nem com os chunks já calculados |
| `kb` | 23621 chunks do índice denso legado, irreproduzíveis porque o `kb_reindex_qdrant.py` depende do TEI que já não corre |
| `ai_memory` remoto | 643 memórias, das quais 478 conteúdos exclusivos, incluindo todo o histórico entre 2026-09-28 e 2026-09-30 que não existe localmente |
| `ai_skills` remoto | 4148 pontos, 140 conteúdos exclusivos, com `success_count` e proveniência acumulados |
| `rag-sparse` e `rag-rerank` | modo híbrido fica indisponível de forma permanente até reimplementação; o código original já não é recuperável por este acesso |
| Snapshots deixados no UM790 | nada, porque a cópia autoritativa está no laptop e foi verificada |
| `tei-data` | nada de material, só tempo de redownload |
| coleções de experiência | nada, os benchmarks recriam |
| `ai_documents` remoto | nada, está vazia |

Com o backup desta sessão, o risco de perda irreversível passa a ser **zero para os dados**
e **limitado ao código dos dois servidores RAG**, que continua apenas no UM790, em
`/home/erico`.

---

## CONCLUSÃO

**READY FOR RAG MIGRATION**

Justificação estritamente factual:

1. A unicidade dos dados foi resolvida, não inferida: zero sobreposição de IDs, 478 e 140
   hashes de conteúdo exclusivamente remotos, `kb_hybrid` e `kb` inexistentes no laptop.
2. Os quatro conjuntos únicos têm snapshot com SHA256 igual ao da origem **e restauro real
   verificado**, com contagens de pontos exatas e pesquisa densa e sparse funcionais.
3. O corpus KB está preservado com verificação por ficheiro, 2897 de 2897.
4. O RAG está documentado ao nível do contrato de API, das unidades systemd e do pipeline de
   ingestão.
5. A superfície OSINT está documentada e intacta, com 13 pontos de dependência identificados.
6. Os artefactos órfãos estão classificados e nenhum foi tocado.
7. O LUNA no laptop continua funcional, com a mesma degradação de memória e RAG que já tinha
   antes desta sessão, por causa local.

Não é `READY FOR PARTIAL CLEANUP` porque esta fase proíbe remoções e a próxima ação útil não
é apagar, é migrar. Não é `READY FOR FULL LUNA REMOVAL FROM UM790` porque `rag-sparse` e
`rag-rerank` continuam sem equivalente local, o seu código não está salvaguardado, e a
superfície OSINT continua a depender do host.

O UM790 **não** é declarado livre nesta fase.

---

## Próxima fase, plano concreto

Por ordem, cada passo verificável antes do seguinte. Nenhum destes passos foi executado.

1. **Copiar o código dos serviços RAG com a conta `erico`** (só tu consegues):
   `/home/erico/rag-sparse/server.py`, `/home/erico/rag-rerank/server.py` e
   `pip freeze` do venv `/home/erico/rag-rerank/venv`. Fecha a única lacuna de backup.
2. **Restaurar `kb_hybrid` no Qdrant local**, a partir do snapshot já verificado, para o
   volume `luna-qdrant`, com o `luna-qdrant` a correr. Confirmar 25703 pontos e pesquisa
   densa e sparse, exatamente como foi validado no Qdrant efémero.
3. **Levantar sparse local em `127.0.0.1:8092`** com o contrato
   `{"query":...} -> {"indices":[...],"values":[...]}`.
4. **Levantar rerank local em `127.0.0.1:8091`** com o contrato
   `{"query":...,"documents":[...]} -> {"scores":[...]}`. Decidir entre reimplementar com
   fastembed jina-v2-multilingual, igual ao UM790, ou adaptar o `reranker.service` de `:8192`.
   Esta decisão altera a qualidade do retrieval, não apenas a porta.
5. **Validar com `ai doctor` e um pedido documental**. Critério de aceitação: TUNEL deixa de
   ser WARN por ausência do UM790, RAG passa de DEGRADED a OK, e um pedido documental conclui
   com `retrieved_sources`.
6. **Importar o conteúdo único de `ai_memory` e `ai_skills`** para as coleções locais, usando
   as listas em `compare/cmp-ai_memory.json` e `compare/cmp-ai_skills.json`, ou decidir
   explicitamente descartá-lo.
7. **Só depois**, migrar ou descontinuar a superfície OSINT, 13 pontos de dependência.
8. **Só depois**, limpeza na ordem SAFE_LATER, e por fim a decisão sobre o host.
