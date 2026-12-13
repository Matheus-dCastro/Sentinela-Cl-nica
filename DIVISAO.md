# Divisão de Tarefas — Sentinela Clínica (4 Pessoas)

Este documento organiza o desenvolvimento do projeto **Sentinela Clínica** (descrito em [PROPOSTA.md](./PROPOSTA.md)) para **4 pessoas (`P1`, `P2`, `P3`, `P4`)**, equilibrando a complexidade técnica, o volume de código e as dependências para que todos consigam trabalhar em paralelo com o mínimo de bloqueios.

---

## 1. Visão Geral e Balanceamento de Dificuldade

| Responsável | Frente Principal | Foco Técnico | Dificuldade Estimada |
| :--- | :--- | :--- | :--- |
| **P1** | **Dados, Servidor MCP & Segurança** | Banco PostgreSQL, protocolo MCP, mascaramento PII/PHI e guardrails anti-injection | Média-Alta |
| **P2** | **RAG (`pgvector`/Colab) & Especialistas** | Chunking Markdown, worker Colab (`BAAI/bge-m3`/GPU) e lógica dos agentes especialistas | Média-Alta |
| **P3** | **Orquestração LangGraph, HITL & Evals** | 3 arquiteturas em LangGraph, `interrupt()`/Checkpointer PostgreSQL, Langfuse/LangSmith e benchmark | Média-Alta |
| **P4** | **API Local, Interface Web, Dataset & Docker/Túnel** | Backend FastAPI local, UI interativa (HITL), 30–40 casos de teste, Docker Compose/túnel e README de replicação | Média-Alta |

> **Por que essa divisão é balanceada?**
> Em vez de concentrar todos os agentes e grafos em uma única pessoa e deixar apenas tela/infra para outra, a lógica de IA foi dividida entre **P2** (RAG `pgvector` + Worker Colab + nós especialistas) e **P3** (topologias dos 3 grafos + HITL + observabilidade/evals), enquanto **P1** assume a espinha dorsal de dados/MCP/segurança e **P4** assume a camada de produto local (FastAPI + UI + curadoria dos 30–40 casos de teste + Docker Compose, túnel de demonstração e guia de replicação).

---

## 2. Detalhamento das Responsabilidades (`P1` a `P4`)

### `P1` — Dados, Servidor MCP e Camada de Segurança

Responsável pela persistência dos dados da unidade de saúde, pelas ferramentas determinísticas expostas via MCP e pelas travas de privacidade e segurança de entrada.

* **Banco de Dados e Massa Sintética:**
  * Modelar e criar as tabelas relacionais no banco **PostgreSQL** único da unidade (compatível com container Docker `pgvector` local ou instância online compartilhada como Neon/Supabase) para pacientes, históricos clínicos (alergias, comorbidades, medicações em uso, atendimentos prévios), fila de atendimento, estoque de medicamentos, consumo por faixa etária e reservas de medicamentos.
  * Criar script SQL/Python de *seed* com dados sintéticos realistas (sem dados reais, respeitando a LGPD).
* **Servidor MCP Próprio:**
  * Implementar e expor as 6 ferramentas determinísticas (rodando localmente na camada leve):
    * `consultar_historico_paciente`
    * `registrar_no_historico`
    * `gerenciar_fila_atendimento`
    * `verificar_estoque_e_demanda`
    * `reservar_medicamento`
    * `confirmar_administracao`
  * Garantir validação de parâmetros e testes unitários das ferramentas.
* **Segurança e Guardrails:**
  * **Anonimização na Entrada (PII/PHI Masking):** Criar camada determinística antes de qualquer envio ao LLM ou ao túnel do Colab para mascarar nome completo e CPF com tokens reversíveis (ex.: `[PACIENTE_1]`), fornecendo função de mapeamento/restauração para a interface (`P4`).
  * **Proteção contra Indirect Prompt Injection:** Isolar os textos livres da triagem e das indicações médicas em delimitadores XML e implementar guardrail de entrada para detectar/bloquear tentativas de manipulação (ex.: observação tentando forçar prioridade máxima).

* **Diretórios sugeridos:** `src/database/`, `src/mcp_server/`, `src/security/`, `tests/test_mcp_and_security.py`.
* **Critério de aceite:** Banco populado, servidor MCP respondendo às 6 tools de forma determinística e suíte de testes validando mascaramento reversível e bloqueio de prompt injections.

---

### `P2` — Base Normativa (RAG `pgvector` + Worker Colab) e Especialistas Clínicos

Responsável por estruturar a base de conhecimento clínico no PostgreSQL (`pgvector`), operar o worker de processamento pesado no Google Colab Pro, transformar os dados da triagem em contexto estruturado e implementar o raciocínio de cada especialista clínico.

* **Base Normativa e Pipeline de RAG (Ingestão Única + Pré-filtragem):**
  * Utilizar os documentos Markdown já organizados em `data/normas/` (`manchester/` e `bulario_diretrizes/`).
  * Implementar **chunking estrutural em Markdown** (`#`, `##`, `###`) concatenando a hierarquia dos títulos ao texto (para evitar *chunks* órfãos), com *splitter* de fallback para seções muito longas.
  * Armazenar os *chunks*, metadados de origem (coluna/JSONB para pré-filtragem SQL entre `manchester` e `bulario_diretrizes`) e vetores de **1024 dimensões (`BAAI/bge-m3`)** no **PostgreSQL + `pgvector`** persistente.
  * Implementar na aplicação local o cliente de busca (`retriever`) leve que consulta o endpoint de embedding e aplica a pré-filtragem no `pgvector`.
* **Worker de Inferência Pesada (Google Colab Pro — Stateless):**
  * Notebook mantido 100% stateless (sem banco nem estado de agentes), servindo a **ingestão única** em GPU e rotas HTTP simples protegidas por `X-API-Key` + `GET /health` via túnel HTTPS (`ngrok` com domínio estático ou `Cloudflare Tunnel`):
    * `POST /embed` com `BAAI/bge-m3` para vetorizar consultas em tempo real (em CPU/FP16 quando necessário preservar VRAM);
    * Processamentos pesados determinísticos ou normalizações locais que exijam GPU/memória.
* **Lógica dos Agentes Especialistas:**
  * **Agente de Triagem & Fila:**
    * Implementar a leitura da triagem preenchida pelo enfermeiro (queixa, sinais vitais, doenças pré-existentes, alergias e medicações em uso), via LLM por API (Gemini/Groq/OpenAI), e gravar no histórico com `registrar_no_historico`.
    * Garantir saída estruturada em **Pydantic** (sintomas, medicações citadas) e classificação de risco via RAG do Protocolo de Manchester.
    * Calcular a posição na fila por regra determinística a partir da classificação de risco e propor a ordem via `gerenciar_fila_atendimento`, sujeita a aprovação humana. A posição na fila só é definida ou alterada na triagem.
  * **Agente de Medicamentos:**
    * Registrar no histórico (`registrar_no_historico`) o medicamento prescrito e outras indicações informadas pelo médico, com confirmação dele.
    * Verificar o estoque dos medicamentos prescritos e projetar sua duração por faixa etária (`verificar_estoque_e_demanda`).
    * Sugerir substituto quando houver falta e propor reserva (`reservar_medicamento`), sujeita a aprovação humana.
    * A baixa no estoque só acontece quando o enfermeiro confirma que o paciente tomou o medicamento (`confirmar_administracao`).
  * **Agente de Segurança & Parecer:**
    * Cruzar os dados extraídos com `consultar_historico_paciente` (MCP de `P1`) e o RAG de Diretrizes/Bulário, inclusive para o medicamento prescrito e o substituto sugerido.
    * Redigir o parecer ao médico com alertas e recomendações. 

* **Diretórios sugeridos:** `src/rag/`, `src/agents/specialists/`, `colab/`, `data/normas/`, `tests/test_rag_and_vision.py`.
* **Critério de aceite:** Base pré-indexada persistente no `pgvector` com pré-filtragem funcionando, worker do Colab respondendo `/health` e `/embed` com `X-API-Key`, LLM extraindo JSON válido de fichas de teste e funções dos 3 especialistas prontas para serem plugadas nos grafos de `P3`.

---

### `P3` — Orquestração LangGraph (3 Arquiteturas), HITL e Evals

Responsável pelos contratos centrais de estado, pela construção das 3 arquiteturas comparativas em LangGraph, pelo mecanismo de aprovação humana e pela medição científica dos resultados.

* **Contratos Compartilhados (com apoio de `P1`, `P2`, `P4`):**
  * Definir os schemas **Pydantic** de saída estruturada e o `TriagemState` compartilhado entre todos os nós.
* **Implementação das 3 Arquiteturas (usando as mesmas tools de `P1` e especialistas de `P2`):**
  1. **Workflow de Fluxo Fixo:** Execução linear obrigatória (`Triagem -> RAG Manchester -> Fila -> Histórico/Segurança/Parecer -> Prescrição médica -> Estoque -> Checagem de segurança da prescrição`).
  2. **Agente Único (ReAct + Reflexão):** Um único modelo com todas as ferramentas e etapa de autoavaliação antes da resposta final.
  3. **Sistema Multiagente (Supervisor + 3 Especialistas):** Agente Supervisor fazendo roteamento dinâmico e fatiamento de contexto.
* **Memória e Human-in-the-Loop (HITL):**
  * Configurar **LangGraph Checkpointer em PostgreSQL** (memória de curto prazo compartilhada no banco único) e pausa obrigatória com `interrupt()` antes de qualquer escrita via MCP (`registrar_no_historico`, `gerenciar_fila_atendimento`, `reservar_medicamento`, `confirmar_administracao`), permitindo retomada após aprovação humana.
* **Observabilidade e Avaliação (Evals):**
  * Integrar **Langfuse** ou **LangSmith** para rastrear latência, tokens (input/output) e custo estimado por 1.000 triagens (considerando execução local leve + chamadas de API/worker Colab).
  * Criar script automatizado de benchmark que executa o dataset de `P4` nas 3 arquiteturas e gera as tabelas comparativas (acerto de risco, detecção de alergias, checagem de estoque/substituição, ordenação da fila, bloqueio de ataques e custo-benefício) para justificar a arquitetura da entrega final.

* **Diretórios sugeridos:** `src/graphs/` (`workflow_fixo.py`, `agente_unico.py`, `multiagente.py`, `state.py`), `src/evals/`, `tests/test_graphs_hitl.py`.
* **Critério de aceite:** As 3 arquiteturas executando localmente de ponta a ponta com `interrupt()` funcionando, traces visíveis no Langfuse/LangSmith e relatório comparativo gerado.

---

### `P4` — API FastAPI Local, Interface Web (HITL), Dataset de Testes e Ambiente/Replicação

Responsável pela experiência dos usuários finais (enfermeiro, médico e farmacêutico/gestor), pela criação do conjunto de casos de teste que valida o sistema, pela orquestração local via Docker e pela documentação para replicação do experimento.

* **Dataset de Avaliação (30 a 40 casos sintéticos rotulados):**
  * Montar a base de testes com gabarito esperado (risco, alertas de alergia, posição sugerida na fila, bloqueio esperado):
    * **40% Casos de Rotina:** Ficha completa, sem conflitos.
    * **40% Casos Complexos / Edge Cases:** Ficha incompleta ou ambígua, alergia grave, comorbidade que altera o risco, medicamento em falta no estoque, conflito de fila.
    * **20% Testes Adversariais:** Fichas com PII exposto e tentativas de *prompt injection* embutidas nos campos de texto livre.
* **Backend API (FastAPI Local — Leve):**
  * Expor endpoints locais (com fluxo assíncrono / `thread_id` para evitar timeouts em análises do LLM) para submissão da ficha de triagem e do registro médico, acompanhamento do status da triagem, listagem de fila, estoque e reservas, e endpoint de aprovação/rejeição/reordenação humana (que retoma o grafo pausado no `interrupt()` de `P3` e restaura os dados PII com a função de `P1`).
* **Interface Web Local (Streamlit ou React):**
  * Tela de triagem para o enfermeiro preencher ou selecionar a ficha técnica (com doenças pré-existentes, alergias e medicações em uso).
  * Tela para o médico registrar o medicamento prescrito e outras indicações.
  * Painel clínico para o médico/enfermeiro visualizar classificação de risco, parecer estruturado e alertas críticos.
  * Painel de farmácia com estoque, previsão de demanda por faixa etária e aprovação de reservas.
  * Tela para o enfermeiro confirmar a administração do medicamento (baixa no estoque).
  * **Fila Interativa com HITL:** Botões para aprovar, reordenar manualmente ou rejeitar a sugestão antes de efetivar a gravação no banco.
* **Empacotamento, Túnel de Demonstração e Documentação:**
  * Configurar **Dockerfile** (API/UI e PostgreSQL + `pgvector` com SQL de init) e **Docker Compose** integrando UI, API local, servidor MCP e banco persistente (com opção de apontar para banco online como Neon/Supabase via `.env`).
  * Configurar **túnel simples** (`ngrok` / `Cloudflare Tunnel`) caso seja necessário expor a demonstração presencial, e detalhar no **`README.md`** o passo a passo completo para replicar o experimento (ambiente local, banco, `.env` e Colab).

* **Diretórios sugeridos:** `src/api/`, `src/ui/`, `data/eval_dataset/`, `docker/`, `Dockerfile`, `docker-compose.yml`, `README.md`.
* **Critério de aceite:** Fluxo completo funcionando localmente via navegador (preenchimento -> processamento -> pausa HITL -> aprovação -> gravação no banco), dataset pronto para `P3` rodar os evals, ambiente dockerizado e `README.md` validado para replicação.

---

## 3. Contratos de Integração (Combinar no Dia 1)

Para que **`P1`**, **`P2`**, **`P3`** e **`P4`** trabalhem em paralelo sem esperar uns pelos outros, o grupo deve fechar no início do projeto um arquivo de contratos compartilhados (`src/schemas/`):

1. **Assinatura das Tools MCP (`P1` -> `P2`, `P3`):** Nomes exatos, parâmetros de entrada e JSON de retorno das 6 ferramentas.
2. **Schema `TriagemState` e Saídas Pydantic (`P3` <-> `P2`, `P4`):** Estrutura exata do objeto de entrada (ficha + `thread_id`), do parecer clínico, dos alertas de segurança, da situação de estoque/substituto e do payload de pausa/retomada do HITL.
3. **Interface de Anonimização (`P1` -> `P3`, `P4`):** Função `mascarar_entrada(texto)` retornando `(texto_mascarado, mapa_tokens)` e `restaurar_dados(texto, mapa_tokens)`.
4. **Formato do Dataset de Evals (`P4` -> `P3`):** JSON/CSV padrão contendo `id`, `categoria` (`rotina`/`complexo`/`adversarial`), `ficha` e `gabarito_esperado`.
5. **Contrato de Ambiente, Banco e Worker Colab (`P1`, `P2`, `P4`):** Variáveis `.env` compartilhadas (`DATABASE_URL` do PostgreSQL/`pgvector`, `COLAB_WORKER_URL`, `COLAB_API_KEY`, chaves de APIs de LLM) e schema SQL unificado (tabelas relacionais + tabela vetorial 1024d).

---

## 4. Cronograma Sugerido em Fases

| Fase | `P1` (Dados/MCP/Segurança) | `P2` (RAG/Colab/Especialistas) | `P3` (LangGraph/HITL/Evals) | `P4` (API Local/UI/Dataset/Ambiente) |
| :--- | :--- | :--- | :--- | :--- |
| **Fase 0: Preparação de Ambientes** | SQL do banco relacional + variáveis `.env` | Setup PostgreSQL/`pgvector` + `.env` + ambiente Colab (`bge-m3`/túnel) | Configuração de ambiente Python + Langfuse/LangSmith | Dockerfile Postgres/`pgvector` + Docker Compose base + `.env.example` |
| **Fase 1: Fundações** | Seeds + esqueleto MCP | Chunking Markdown + ingestão única no `pgvector` + API Colab (`/health`, `/embed`) | Schemas Pydantic + `TriagemState` + esqueleto dos grafos | Esqueleto FastAPI + protótipo da UI + início do dataset (15 casos) |
| **Fase 2: Núcleo** | 6 tools MCP + PII masking + guardrail XML/injection | Retriever com pré-filtro + extração via LLM + lógica dos 3 especialistas | Implementação das 3 arquiteturas + Checkpointer PostgreSQL + `interrupt()` HITL | Endpoints completos + tela de fila HITL + fechamento do dataset (30–40 casos) |
| **Fase 3: Integração & Evals** | Testes de segurança e integração MCP | Ajuste fino de prompts, chunking e pré-processamentos no Colab | Execução do benchmark comparativo nas 3 arquiteturas | Integração UI <-> FastAPI <-> Grafo vencedor + Docker Compose completo |
| **Fase 4: Demo & Replicação** | Validação final dos dados e logs de segurança | Revisão da qualidade clínica das respostas e checklist do Colab | Análise da matriz custo-benefício e escolha da arquitetura | Setup do túnel de demo presencial + testes ponta a ponta + `README.md` completo |
