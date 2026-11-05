# ADR 0002 — Monólito modular, Control Plane autoritário e Model Gateway

**Estado:** aceite para orientação LUNA 2.0; implementação incremental.
**Data:** 2026-11-05.

## Contexto

O código atual é um monólito Python modular com 60+ módulos, stores locais, `runtime.py`,
`team.py`, `policy.py`, `authorization.py`, `missions.py`, `llm.py`, `jobs.py` e
`runtime_exec.py`. Já existem contratos e testes extensos. Uma reescrita em microserviços
aumentaria superfície, latência, falhas parciais e custo operacional sem evidência de
benefício.

## Decisão

1. Manter um **monólito modular**; extrair interfaces apenas quando houver dependência
   circular, risco de segurança ou necessidade mensurável.
2. A autoridade fica no Control Plane: Policy → Scope → Mission → executor. Nenhum
   componente de conhecimento, ferramenta, memória ou modelo decide autorização.
3. A fronteira de execução é `RuntimeExecutor`; não criar caminhos directos para
   `subprocess`/filesystem.
4. A fronteira de modelo é `LLM`; o catálogo/broker/placement/governor escolhem o modelo.
   Um Model Gateway explícito será uma fachada, não um segundo runtime.
5. Verificação e estados terminais são parte do Control Plane, não do sintetizador.
6. Observabilidade é EventLog + stores; métricas agregadas serão aditivas.

## Alternativas rejeitadas

- **Microserviços:** complexidade, rede local, consistência e debugging pioram sem
  requisito de escala.
- **Novo runtime paralelo:** duplicaria policy/scope/leases e criaria duas autoridades.
- **Model provider acoplado ao runtime:** impede troca de modelo e testabilidade.
- **Auto-modificação livre:** viola authority; evolução continua atrás de gates.

## Consequências

- As fases implementam interfaces e testes, não uma reescrita.
- Qualquer novo componente deve declarar contrato, owner, autoridade e evidência.
- O Model Gateway pode ser extraído depois, mantendo `LLM` como implementação local.
- O sucesso é medido por benchmarks e gates, não pelo número de módulos.

## Critérios de reversão

Se uma extração aumentar regressões, latência ou superfície sem ganho medido, volta-se à
fronteira anterior por commit; nunca por reset destrutivo.
