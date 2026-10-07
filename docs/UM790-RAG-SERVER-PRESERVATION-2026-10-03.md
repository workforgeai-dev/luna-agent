# UM790Pro — Preservação do RAG sparse/rerank antes da migração

- Data: 2026-10-03
- Âmbito: serviços `rag-sparse` (:8092) e `rag-rerank` (:8091) do UM790Pro
- Modo: inspeção read-only + cópia dos artefactos legíveis. Zero paragens, zero reinícios,
  zero alterações a systemd, firewall, túneis, LUNA, `AgentConfig`, endpoints ou venv remoto.
- Acesso usado: `ssh um790-media` (conta `luna-media`). A conta `erico` **não** foi acedida.
- Veredicto: **BLOCKED — PRIVILEGED PRESERVATION REQUIRED**

---

## 1. FACTO CONFIRMADO

### 1.1 Processos reais

Recolhido em 2026-10-03T08:37:34Z (`contracts/service-evidence.txt`):

| PID | User | Arranque | etime | RSS | cmdline |
|---|---|---|---|---|---|
| 8477 | erico | 2026-10-02 06:46:34 UTC | 1-01:50:59 | 90 060 KB | `/home/erico/rag-rerank/venv/bin/python /home/erico/rag-sparse/server.py` |
| 8499 | erico | 2026-10-02 06:46:34 UTC | 1-01:50:59 | 1 809 052 KB | `/home/erico/rag-rerank/venv/bin/python /home/erico/rag-rerank/server.py` |

- Os dois serviços **partilham um único venv**: `/home/erico/rag-rerank/venv`. O `rag-sparse` não
  tem venv próprio; corre com o interpretador do `rag-rerank`.
- Os entrypoints estão em **dois diretórios distintos**: `/home/erico/rag-sparse/server.py` e
  `/home/erico/rag-rerank/server.py`.
- `/proc/<pid>/cmdline` é legível. `/proc/<pid>/cwd`, `/proc/<pid>/exe` e `/proc/<pid>/environ`
  devolvem *Permission denied* para `luna-media`.
- Ambos arrancaram no mesmo segundo (2026-10-02 06:46:34 UTC), coerente com arranque por systemd.

### 1.2 Unidades systemd

`/etc/systemd/system/rag-sparse.service` e `/etc/systemd/system/rag-rerank.service`
(preservadas em `contracts/units-rag.txt`):

```
[Unit] Description=RAG sparse (BM25 query vectors para hybrid search)
After=network.target
[Service] User=erico
ExecStart=/home/erico/rag-rerank/venv/bin/python /home/erico/rag-sparse/server.py
Restart=on-failure
[Install] WantedBy=multi-user.target
```

```
[Unit] Description=RAG reranker (fastembed jina-v2-multilingual)
After=network-online.target
[Service] User=erico
ExecStart=/home/erico/rag-rerank/venv/bin/python /home/erico/rag-rerank/server.py
Restart=on-failure
```

`systemctl show` confirma, para as duas unidades: `Environment=` **vazio**,
`EnvironmentFiles=` **ausente**, `WorkingDirectory=` **vazio**, `Restart=on-failure`,
`User=erico`, estado `active`.

Consequência verificada: **não existe configuração por ambiente**. Host, porta, nome do modelo,
`max_length` e tudo o resto estão embutidos em `server.py` (ficheiro não legível, ver Blockers).

### 1.3 Portas e exposição

```
LISTEN 0 5 127.0.0.1:8091   (rag-rerank)
LISTEN 0 5 127.0.0.1:8092   (rag-sparse)
```

Só loopback. Backlog 5. Sem TLS, sem autenticação (qualquer POST local é aceite).

### 1.4 Interpretador e stack HTTP

Revelados pelo header de resposta dos próprios serviços:

```
Server: BaseHTTP/0.6 Python/3.12.3
```

- **Python 3.12.3** nos dois serviços (é o mesmo venv, logo o mesmo interpretador).
- Servidor HTTP = **`http.server` da stdlib** (`BaseHTTPRequestHandler`), não FastAPI/uvicorn.
  Confirmado também pelo erro `501 Unsupported method ('PUT')` em HTML gerado pela stdlib.
- Não há routing: **qualquer** caminho GET devolve `200 ok` (testado `/`, `/health`, `/docs`).
  O "health endpoint" é, de facto, qualquer GET.

### 1.5 Modelos: identificados e localizados fora de `/home/erico`

`/tmp/fastembed_cache` é `drwxr-xr-x erico:erico`, criado 2026-10-02 06:46:35 UTC (mesmo minuto do
arranque dos serviços). É a **diretoria de cache por omissão da fastembed**, o que confirma que
nenhuma variável de cache foi configurada.

| Modelo | Revisão (`refs/main`) | Tamanho | Conteúdo |
|---|---|---|---|
| `jinaai/jina-reranker-v2-base-multilingual` | `9cfeff2df7d40d1b78e75e5e9cebec92a99813c9` | 1,06 GiB | `onnx/model.onnx` (1 114 040 223 B), `tokenizer.json` (17 082 734 B), `config.json`, `tokenizer_config.json`, `special_tokens_map.json` |
| `Qdrant/bm25` | `22b8d2af71a76161e18dd432d2cee0eefa66e412` | 112 KiB | `config.json` (`{}`) + 18 listas de stopwords (`english.txt`, `portuguese.txt`, ...) |

`config.json` do reranker (preservado em `contracts/jina-reranker-config.json`):
`XLMRobertaForSequenceClassification`, `num_labels: 1`, `hidden_size: 768`,
`num_hidden_layers: 12`, `vocab_size: 250002`, `max_position_embeddings: 1026`.
Formato servido: **ONNX fp32 único** (`model.onnx`, 1,06 GiB), sem variante quantizada no cache.

Isto fixa, sem ambiguidade: rerank = `fastembed.TextCrossEncoder` com
`jinaai/jina-reranker-v2-base-multilingual`; sparse = `fastembed` BM25 com `Qdrant/bm25`.
O erro `TextInputSequence must be str` devolvido pelo rerank confirma o uso de `tokenizers` (HF).

### 1.6 Contrato do lado Qdrant (o que o sparse tem de satisfazer)

`kb_hybrid` (de `contracts/remote-collections-detail.txt`):

```
"vectors": {"dense": {"size":1024,"distance":"Cosine"}}
"sparse_vectors": {"sparse": {"modifier":"idf"}}
```

O nome do vetor esparso é `sparse` e o **IDF é calculado pelo Qdrant**, não pelo serviço. Por isso
os `values` devolvidos pelo :8092 são todos `1.0` e isso é correto por desenho, não um defeito.
O cliente LUNA usa exatamente estes nomes (`agent/knowledge.py:289`, `using: "sparse"`).

### 1.7 Partilha entre os dois serviços

| Recurso | Partilhado? | Evidência |
|---|---|---|
| venv / interpretador | **Sim**, `/home/erico/rag-rerank/venv` | cmdline dos 2 PIDs |
| código (entrypoint) | Não, diretórios separados | cmdline |
| cache de modelos | **Sim**, `/tmp/fastembed_cache` | única cache presente, mtime = arranque |
| modelo | Não (bm25 vs jina) | subdirs distintos no cache |
| configuração | Não há (hardcoded) | `Environment=` vazio nas 2 unidades |
| estado persistente | Nenhum detetado | só loopback + cache; nada escrito em `/tmp` além do cache |
| porta | Não (8092 / 8091) | `ss -ltnp` |

---

## 2. CONTRATOS HTTP (medidos read-only, exemplos sintéticos)

Todas as chamadas abaixo usaram frases inventadas para o teste. **Nenhum documento do corpus
real foi usado nem incluído neste relatório.** Scripts e saídas em
`contracts/probe-sparse.py`, `contracts/probe-rerank.py` e respetivos `*-output.txt`.

### 2.1 `rag-sparse` — `POST http://127.0.0.1:8092/`

Pedido: `{"query": "<string>"}` · Resposta: `{"indices": [int], "values": [float]}`

| Caso | Resultado medido |
|---|---|
| query válida (7 termos úteis) | `200`, 7 índices, 7 valores, **todos `1.0`** |
| query `""` | `200` `{"indices": [], "values": []}` |
| sem campo `query` | `500`, corpo = `'query'` (KeyError cru, sem JSON) |
| `query` não-string (`123`) | `500`, corpo = `'int' object is not iterable` |
| campo extra (`top_k`) | `200`, ignorado em silêncio |
| `PUT` | `501` HTML da stdlib |
| `GET` em qualquer caminho | `200` `ok` |
| determinismo | idêntico byte a byte entre chamadas |
| `"firewall"` vs `"firewall firewall firewall"` | **mesmo** índice único, valor `1.0` (sem TF) |
| `"firewalls"` vs `"firewall"` | **mesmo** índice → há *stemming* |
| `"the and of a an"` | `{"indices": [], "values": []}` → **stopwords inglesas removidas** |
| `"de a os um para com"` | 5 índices devolvidos → **stopwords portuguesas NÃO removidas** |
| latência | < 1 ms |

Leitura: é `Bm25.query_embed` da fastembed com **`language="english"`** (o valor por omissão),
apesar de o corpus ser maioritariamente português. Os `values` a `1.0` são a forma correta de
alimentar uma coleção com `modifier: idf`.

### 2.2 `rag-rerank` — `POST http://127.0.0.1:8091/`

Pedido: `{"query": "<string>", "documents": ["<string>", ...]}` · Resposta: `{"scores": [float]}`

| Caso | Resultado medido |
|---|---|
| 3 documentos (1 relevante, 1 irrelevante, 1 parcial) | `200`, `[0.7415, -3.5295, -2.1550]`, 44 ms |
| ordem | `scores[i]` corresponde a `documents[i]`; **não** ordena nem devolve índices |
| mesma lista invertida | `[-2.1550, -3.5295, 0.7415]`, ou seja segue a nova ordem |
| semântica do score | **logit** de cross-encoder, não normalizado, negativo permitido, sem limite `[0,1]` |
| `documents: []` | `200` `{"scores": []}` |
| sem `documents` | `500`, corpo = `'documents'` |
| sem `query` | `500`, corpo = `'query'` |
| `query: ""` | `200`, devolve score (`-1.1975`) |
| documento não-string | `500`, corpo = `TextInputSequence must be str` |
| 24 documentos (= `AI_RAG_RERANK_K`) | `200`, 24 scores, 212-220 ms, sem truncagem da lista |
| 1 documento de 36 KB | `200`, 605-696 ms, sem erro (truncagem interna de tokens) |
| determinismo | score idêntico ao 16º decimal entre corridas separadas |
| `GET` com corpo | `200` `ok` (ignora o corpo) |

Não foi encontrado limite superior de `documents` (24 funciona; não foram testados valores
extremos para não carregar o serviço em produção).

Compatibilidade com o cliente LUNA, verificada no código local:
`agent/knowledge.py:249` envia `{"query": text}` e lê `indices`/`values`;
`agent/knowledge.py:258` envia `{"query", "documents"}` e lê `scores`. **Contrato bate exatamente.**
`agent/skill_governance.py:47-58` já documenta que o score é logit e não similaridade, com
`_MATCH_SCORE_THRESHOLD = 0.0`, calibrado contra **este** reranker.

---

## 3. ESTADO HISTÓRICO (não é o runtime atual)

- `/opt/ai-stack/rag-up.sh` descreve a geração anterior: Docker com
  `text-embeddings-inference:cpu-latest`, `tei-embed` (`BAAI/bge-m3`) em `:8080` e `tei-rerank`
  (`BAAI/bge-reranker-v2-m3`) em `:8081`, rede `aistack` MTU 1420. **Nenhum destes contentores
  existe hoje.** Os serviços atuais, em Python puro com fastembed, substituíram-nos.
- `/opt/ai-stack/kb_ingest.py` e `kb_reindex_qdrant.py` operam sobre a coleção `kb` (densa, via
  TEI em `:8080`), não sobre `kb_hybrid`. Nenhum ficheiro legível menciona `kb_hybrid`.
- Logo, o script que construiu os vetores esparsos de `kb_hybrid` (25 703 pontos) **não está em
  nenhuma localização legível**. Presume-se que viva em `/home/erico`.

---

## 4. HIPÓTESE / INFERÊNCIA (não confirmado)

1. `server.py` de ambos usa `fastembed` diretamente (`SparseTextEmbedding` e `TextCrossEncoder`).
   Base: cache por omissão da fastembed, `Description` da unidade, erro do tokenizer. Não lido.
2. Versão da `fastembed` e lista de pacotes do venv: **desconhecidas**. A presença de
   `trees/*.json` e `files_metadata.json` no cache aponta para um `huggingface_hub` recente, mas
   não permite fixar versões. Não inventar.
3. `ThreadingHTTPServer` vs `HTTPServer`: backlog 5 é o valor por omissão de ambos. Indeterminado.
4. O cache de 1,06 GiB ter mtime igual ao segundo de arranque sugere que os blobs já existiam
   noutra forma (xet/link) ou que a diretoria foi recriada nesse arranque. Não resolvido.
5. `max_length` do reranker: o documento de 36 KB não falhou, logo há truncagem; o valor exato
   (provavelmente 1024, por `max_position_embeddings: 1026`) não foi confirmado.
6. Timeouts do servidor: não há evidência. Do lado cliente, `AgentConfig.rag_timeout` controla tudo.

---

## 5. ARTEFACTOS PRESERVADOS

Raiz: `~/backups/um790-rag-server-2026-10-03/` · 1 131 231 786 B · 64 ficheiros + 23 symlinks

| Caminho | Conteúdo | Origem |
|---|---|---|
| `models/` | cópia integral de `/tmp/fastembed_cache` (51 de 53 ficheiros, 23 symlinks, 17 diretórios), estrutura HF `blobs/snapshots/refs/trees/.locks` intacta | UM790 `/tmp` |
| `contracts/units-rag.txt` | as duas unidades systemd | `/etc/systemd/system` |
| `contracts/service-evidence.txt` | `ps`, `/proc/*/cmdline`, `ss -ltnp`, `systemctl show`, mtime do cache | UM790 |
| `contracts/probe-sparse.py` + `-output.txt` | sonda read-only do :8092 e saída real | gerado |
| `contracts/probe-rerank.py` + `-output.txt` | sonda read-only do :8091 e saída real | gerado |
| `contracts/jina-reranker-config.json` | arquitetura do modelo de rerank | cache |
| `contracts/bm25-config.json` | `{}` | cache |
| `contracts/remote-collections-detail.txt` | config de `kb_hybrid` com `sparse.modifier=idf` | auditoria 2026-10-03 |
| `manifests/fastembed-cache-SOURCE.sha256` | 51 checksums calculados **na origem** | UM790 |
| `manifests/fastembed-cache-DEST.sha256` | 51 checksums calculados no destino | laptop |
| `manifests/fastembed-cache-*-symlinks.txt` | 23 symlinks com alvos, origem e destino | ambos |
| `UM790-RAG-SERVER-MANIFEST-2026-10-03.sha256` | manifesto global (sha256 + bytes + caminho relativo, por ficheiro) | gerado |

Nada foi copiado de `/home/erico` (inacessível). Nada foi removido da origem: o
`/tmp/fastembed_cache` do UM790 continua intacto.

### Segredos

- Unidades systemd: `Environment=` vazio e sem `EnvironmentFile` → **nenhum segredo** na
  superfície de configuração legível.
- Cache de modelos: apenas pesos, tokenizer e stopwords → sem segredos.
- `server.py` e o venv não foram lidos, logo a existência de segredos neles é **UNKNOWN**.
  Nenhum valor de token, password ou chave foi copiado ou transcrito para este relatório.

---

## 6. CHECKSUMS E VERIFICAÇÃO INDEPENDENTE

| Verificação | Resultado |
|---|---|
| Ficheiros na origem | 53 regulares, 23 symlinks, 17 diretórios |
| Ficheiros no destino | 51 regulares, 23 symlinks, 17 diretórios (2 ficheiros `0600` ilegíveis, ver Blockers) |
| `diff` origem/destino dos 51 checksums | **sem diferenças** |
| `sha256sum -c` do manifesto de **origem** contra o destino | **51/51 SUCESSO** |
| Listagem de symlinks (caminho → alvo), hash da lista | `4301525b46ebb45f...` idêntico em origem e destino |
| Tamanho origem `du -sb` | 1 131 163 741 B |
| Tamanho destino `du -sb` (sem os 2 ficheiros `0600`) | 1 131 155 963 B |
| Delta | 7 778 B = 4 511 + 3 267, exatamente os dois `trees/*.json` excluídos |
| Blob ONNX do reranker | `0ef3f7978f7bc523...`, 1 114 040 223 B |
| `tokenizer.json` do reranker | `3a56def25aa40fac...`, 17 082 734 B |
| Manifesto global (hash do próprio ficheiro) | `20801123cd6b51dbe9a03bc1c64e48c1ae88477e5270d08924a5ef40291949f4` |
| Agregado dos 64 checksums (ordenados) | `02215b29d897e045bbc777991eeeb2c2b0f04ea208d6a082090c778c1f0b7ab2` |

Verificação funcional em cópia descartável: **não executada**. Não existe cópia do código nem do
venv para importar, e a regra desta fase proíbe iniciar uma segunda instância nos mesmos portos.
A verificação funcional possível foi a caracterização read-only do serviço em produção (secção 2).

---

## 7. MATRIZ DE COMPATIBILIDADE

Documental. **Não conclui que a migração é possível.**

| Componente | Versão / identidade confirmada | Preservado | Depende de | Substituto local existente |
|---|---|---|---|---|
| `rag-sparse` server (código) | `/home/erico/rag-sparse/server.py`, `http.server` stdlib | **NÃO** | conta `erico` | nenhum (nada escuta em `:8092` no laptop) |
| Modelo sparse | `Qdrant/bm25` rev `22b8d2af…`, stopwords **english** | **SIM** | fastembed | `fastembed` local, a instalar |
| `rag-rerank` server (código) | `/home/erico/rag-rerank/server.py`, `http.server` stdlib | **NÃO** | conta `erico` | `reranker.service` em `:8192`, contrato diferente |
| Modelo rerank | `jinaai/jina-reranker-v2-base-multilingual` rev `9cfeff2d…`, ONNX fp32 1,06 GiB | **SIM** | onnxruntime CPU | `bge-reranker-v2-m3-Q8_0.gguf` (llama.cpp), modelo e escala diferentes |
| Python | **3.12.3** (header HTTP) | n/a | — | laptop tem Python do sistema, a confirmar na migração |
| venv (`bin/python`, `pyvenv.cfg`, site-packages) | `/home/erico/rag-rerank/venv` | **NÃO** | conta `erico` | nenhum |
| Versão da `fastembed` | **desconhecida** | **NÃO** | leitura do venv | nenhum |
| Config de host/porta/modelo | hardcoded em `server.py` (unidades sem `Environment`) | **NÃO** | conta `erico` | `AI_SPARSE_URL`, `AI_RERANK_URL` no lado cliente |
| Contrato `{query}` → `{indices,values}` | medido e documentado (secção 2.1) | **SIM** (documental) | — | a reimplementar |
| Contrato `{query,documents}` → `{scores}` | medido e documentado (secção 2.2) | **SIM** (documental) | — | adaptador necessário |
| `kb_hybrid` vetor `sparse` com `modifier: idf` | confirmado | **SIM** (snapshot de 2026-10-03) | Qdrant ≥ 1.10 | snapshot restaurável |
| Script que indexou `kb_hybrid` | **não localizado** em caminho legível | **NÃO** | conta `erico` | nenhum |

Nota de compatibilidade semântica, factual: o reranker local (`bge-reranker-v2-m3`, `/rerank`,
resposta `{"results":[{"index","relevance_score"}]}`) devolve logits noutra escala
(medido: `-0.246` e `-10.95` no mesmo par de teste em que o jina deu `0.74` e `-3.53`). Trocar de
reranker invalida a calibração de `_MATCH_SCORE_THRESHOLD = 0.0` em `agent/skill_governance.py`.

---

## 8. DEPENDÊNCIAS EXTERNAS DOS SERVIÇOS

| Dependência | Estado |
|---|---|
| Rede externa | Só no primeiro arranque, para descarregar os modelos do HF. Com o cache presente, nenhuma. |
| Qdrant | Nenhuma. Os serviços não falam com o Qdrant; é o cliente que compõe a query. |
| TEI (`:8080`/`:8081`) | Nenhuma. A stack TEI já não existe e os serviços funcionam. |
| GPU | Nenhuma. ONNX CPU (24 docs em ~215 ms). |
| Variáveis de ambiente | Nenhuma (`Environment=` vazio). |
| Estado em disco | Só o cache de modelos em `/tmp/fastembed_cache`. |
| Autenticação | Nenhuma. |

Risco operacional confirmado: o cache está em **`/tmp`**. Um reboot do UM790 (ou limpeza de
`/tmp`) força novo download de 1,06 GiB do Hugging Face. Se o repositório mudar ou ficar
indisponível, a revisão exata em uso deixa de ser obtível. A cópia feita hoje elimina esse risco
para o lado dos modelos.

---

## 9. BLOCKERS

| # | Bloqueio | Impacto |
|---|---|---|
| B1 | `/home/erico` é `drwxr-x---+` (0700 + ACL). `luna-media` não lê código nem venv. | `server.py` dos dois serviços, `venv/bin/python`, `pyvenv.cfg`, lista de pacotes e versão da fastembed **não preservados**. |
| B2 | A chave `~/.ssh/id_ed25519` (única aceite por `Host um790`, user `erico`) tem passphrase e não há `ssh-agent` nesta sessão (`SSH_AUTH_SOCK` vazio, `ssh-add -l` falha). | Não é possível autenticar como `erico`. Nenhum contorno de permissões foi tentado, conforme a regra da tarefa. |
| B3 | `models--*/trees/*.json` (4 511 B e 3 267 B) são `-rw-------` de `erico`. | 2 de 53 ficheiros do cache não copiados. São metadados do `huggingface_hub`, regeneráveis, mas o cache preservado não é bit-a-bit completo. |
| B4 | O script de indexação de `kb_hybrid` não existe em caminho legível. | A reindexação do corpus no laptop não tem receita conhecida. Os dados em si estão salvos (snapshot `kb_hybrid`, 224 367 104 B, `1dcf4f25…`). |

---

## 10. PRÓXIMO PASSO RECOMENDADO

Não executado. Requer a conta `erico`, a correr **pelo próprio utilizador**.

Todos os comandos abaixo são read-only sobre o venv e o código (`cp`, `tar`, `cat`, `pip freeze`
e `python -V` não alteram nada, não instalam e não atualizam pacotes).

```bash
# ===== NO UM790, EM SESSÃO DO UTILIZADOR erico =====
set -e
D=/tmp/rag-preserve-2026-10-03
mkdir -p "$D"

# 1. antes de mais, verificar se o código tem segredos embutidos
grep -nEi 'token|passwd|password|secret|api[_-]?key|bearer' \
  /home/erico/rag-sparse/server.py /home/erico/rag-rerank/server.py || echo "sem ocorrencias"

# 2. metadados do venv (sem instalar nada)
/home/erico/rag-rerank/venv/bin/python -V            > "$D/python-version.txt" 2>&1
/home/erico/rag-rerank/venv/bin/python -m pip freeze > "$D/pip-freeze.txt" 2>&1
cp /home/erico/rag-rerank/venv/pyvenv.cfg              "$D/pyvenv.cfg"
ls -la /home/erico/rag-rerank/venv/bin/                > "$D/venv-bin-listing.txt"
/home/erico/rag-rerank/venv/bin/python -c \
  "import fastembed,sys;print('fastembed',fastembed.__version__);print('path',fastembed.__file__)" \
  > "$D/fastembed-version.txt" 2>&1

# 3. codigo dos dois servicos (excluindo o venv)
tar -cf "$D/rag-sparse-code.tar" -C /home/erico --exclude='rag-sparse/venv' rag-sparse
tar -cf "$D/rag-rerank-code.tar" -C /home/erico --exclude='rag-rerank/venv' rag-rerank

# 4. venv intacto, sem limpezas
tar -cf "$D/rag-rerank-venv.tar" -C /home/erico/rag-rerank venv

# 5. os 2 ficheiros 0600 do cache que faltam
tar -cf "$D/fastembed-trees.tar" -C /tmp/fastembed_cache \
  models--jinaai--jina-reranker-v2-base-multilingual/trees \
  models--Qdrant--bm25/trees

# 6. checksums calculados na origem (fonte de verdade)
cd "$D" && sha256sum * > SOURCE.sha256 && cat SOURCE.sha256

# 7. tornar legivel para a transferencia (e remover depois)
chmod 755 "$D" && chmod 644 "$D"/*
```

Depois disso, o lado do laptop fica com uma única operação pendente, que só deve correr com
confirmação explícita:

```bash
cd ~/backups/um790-rag-server-2026-10-03 && mkdir -p privileged
ssh um790-media 'cd /tmp/rag-preserve-2026-10-03 && tar -cf - .' | tar -xf - -C privileged
cd privileged && sha256sum -c SOURCE.sha256     # tem de dar SUCESSO em todas as linhas
```

E, no UM790, depois de a verificação passar: `rm -rf /tmp/rag-preserve-2026-10-03`
(o único `rm` de todo o procedimento, e sobre material temporário criado por ele).

Aviso honesto: o passo 7 expõe o tarball do venv e do código a qualquer conta local do UM790
durante a transferência, incluindo `luna-media`. Se o passo 1 revelar segredos em `server.py`,
não usar o passo 7; nesse caso a alternativa é destrancar a chave no terminal do utilizador
(`ssh-add ~/.ssh/id_ed25519`) e fazer a cópia direta por `ssh um790`, sem passar por `/tmp`.

---

## 11. O QUE NÃO FOI FEITO (e continua proibido nesta fase)

- Não se apagou nada, em nenhuma das duas máquinas.
- Não se parou, reiniciou nem recarregou `rag-sparse`, `rag-rerank` ou qualquer unidade.
- Não se alterou systemd, firewall, SSH, túneis, rede ou ACLs.
- Não se tocou no venv remoto: zero `pip install`, zero `pip install -U`, zero reinstalação de
  Python, zero "limpeza" de `site-packages`.
- Não se iniciou uma segunda instância em `:8091` ou `:8092`.
- Não se executou nenhum script de reindexação.
- Não se tocou em `kb_hybrid`, `kb`, `ai_memory` nem `ai_skills`.
- Não se alterou o LUNA, o `AgentConfig`, os endpoints nem a superfície OSINT.
- Não se substituiu nenhum modelo.
- Não se contornaram as permissões de `/home/erico`.
- Não se copiou nenhum documento do corpus para os exemplos deste relatório.
- Não se criou M7/L7 nem se alterou a arquitetura do LUNA.
- Não se executou o passo seguinte automaticamente.

---

## 12. VEREDICTO

**BLOCKED — PRIVILEGED PRESERVATION REQUIRED**

Preservado e verificado por checksum nesta fase: os **modelos** (jina reranker ONNX fp32 e
`Qdrant/bm25`, com revisões fixadas), as **unidades systemd**, a **evidência de processo e porta**
e os **dois contratos HTTP** caracterizados ao detalhe, incluindo semântica de score, ordenação,
respostas de erro e o comportamento de stopwords. Isto cobre a parte volátil (o cache em `/tmp`)
e a parte que se perde se os serviços forem parados (os contratos observáveis).

Falta o que vive dentro de `/home/erico`: os dois `server.py` e o venv compartilhado, mais a
versão exata da `fastembed`. Sem a conta `erico` não há forma legítima de os obter, e a regra
desta fase é explícita quanto a não contornar permissões. A cadeia termina aqui, à espera da
execução manual da secção 10.
