# Divisão de Tarefas — Sentinela Clínica (4 Pessoas)

Este documento organiza o desenvolvimento do projeto **Sentinela Clínica** (descrito em [PROPOSTA.md](./PROPOSTA.md)) para **4 pessoas (`P1`, `P2`, `P3`, `P4`)**, equilibrando a complexidade técnica, o volume de código e as dependências para que todos consigam trabalhar em paralelo com o mínimo de bloqueios.

---

## 1. Visão Geral e Balanceamento de Dificuldade

| Responsável | Frente Principal | Foco Técnico | Dificuldade Estimada |
| :--- | :--- | :--- | :--- |
| **P1** | **Dados, Servidor MCP & Segurança** | Banco SQLite/PostgreSQL, protocolo MCP, mascaramento PII/PHI e guardrails anti-injection | Média-Alta |
| **P2** | **RAG Clínico, Visão (VLM) & Especialistas** | Indexação de documentos, multimodalidade (foto -> JSON) e lógica dos agentes especialistas | Média-Alta |
| **P3** | **Orquestração LangGraph, HITL & Evals** | 3 arquiteturas em LangGraph, `interrupt()`/Checkpointer, Langfuse/LangSmith e benchmark | Média-Alta |
| **P4** | **API FastAPI, Interface Web, Dataset & Deploy** | Backend FastAPI, UI interativa com aprovação humana (HITL), 30–40 casos de teste e Docker/Cloud | Média-Alta |

> **Por que essa divisão é balanceada?**
> Em vez de concentrar todos os agentes e grafos em uma única pessoa e deixar apenas tela/deploy para outra, a lógica de IA foi dividida entre **P2** (RAG + Visão + nós especialistas) e **P3** (topologias dos 3 grafos + HITL + observabilidade/evals), enquanto **P1** assume a espinha dorsal de dados/MCP/segurança e **P4** assume a camada de produto (FastAPI + UI + curadoria dos 30–40 casos de teste + Docker/Deploy).

---

## 2. Detalhamento das Responsabilidades (`P1` a `P4`)

### `P1` — Dados, Servidor MCP e Camada de Segurança

Responsável pela persistência dos dados da unidade de saúde, pelas ferramentas determinísticas expostas via MCP e pelas travas de privacidade e segurança de entrada.

* **Banco de Dados e Massa Sintética:**
  * Modelar e criar o banco **SQLite/PostgreSQL** com tabelas para pacientes, históricos clínicos (alergias, comorbidades, medicações em uso, atendimentos prévios), agenda médica e fila de atendimento.
  * Criar script de *seed* com dados sintéticos realistas (sem dados reais, respeitando a LGPD).
* **Servidor MCP Próprio:**
  * Implementar e expor as 4 ferramentas determinísticas:
    * `consultar_historico_paciente`
    * `consultar_agenda_medica`
    * `reservar_consulta`
    * `gerenciar_fila_atendimento`
  * Garantir validação de parâmetros e testes unitários das ferramentas.
* **Segurança e Guardrails:**
  * **Anonimização na Entrada (PII/PHI Masking):** Criar camada determinística antes do LLM para mascarar nome completo, CPF e Cartão do SUS com tokens reversíveis (ex.: `[PACIENTE_1]`), fornecendo função de mapeamento/restauração para a interface (`P4`).
  * **Proteção contra Indirect Prompt Injection:** Isolar textos da ficha técnica e do OCR da foto em delimitadores XML e implementar guardrail de entrada para detectar/bloquear tentativas de manipulação (ex.: comandos ocultos na imagem tentando forçar prioridade máxima).

* **Diretórios sugeridos:** `src/database/`, `src/mcp_server/`, `src/security/`, `tests/test_mcp_and_security.py`.
* **Critério de aceite:** Banco populado, servidor MCP respondendo às 4 tools de forma determinística e suíte de testes validando mascaramento reversível e bloqueio de prompt injections.

---

### `P2` — Base Normativa (RAG), Visão (VLM/OCR) e Especialistas Clínicos

Responsável por transformar documentos médicos e imagens de receitas/laudos em contexto estruturado e implementar o raciocínio de cada especialista clínico.

* **Base Normativa (RAG):**
  * Coletar, limpar e estruturar os documentos públicos de referência: **Protocolo de Manchester** (fluxogramas e regras de classificação de risco) e **Diretrizes Clínicas / Bulário de Referência** (interações medicamentosas, alergias e contraindicações).
  * Implementar o pipeline de ingestão, *chunking*, geração de *embeddings* e *retriever* vetorial (ex.: Chroma, FAISS ou pgvector).
* **Agente de Triagem & Visão (Multimodal):**
  * Implementar a leitura da ficha técnica + foto do laudo/receita (via VLM/OCR).
  * Garantir saída estruturada em **Pydantic** (sintomas, CID, medicações citadas, nível de legibilidade) e classificação de risco preliminar via RAG do Protocolo de Manchester.
* **Lógica dos Demais Especialistas:**
  * **Agente de Histórico & Segurança Clínica:** Cruzar dados extraídos com `consultar_historico_paciente` (MCP de `P1`) e o RAG de Diretrizes/Bulário para emitir alertas críticos de alergias e comorbidades.
  * **Agente de Apoio Clínico, Agenda & Fila:** Consolidar o parecer para o médico, sugerir a ordenação da fila e preparar propostas de agendamento/retorno usando as tools MCP de `P1`.

* **Diretórios sugeridos:** `src/rag/`, `src/agents/specialists/`, `data/normas/`, `tests/test_rag_and_vision.py`.
* **Critério de aceite:** Pipeline RAG retornando trechos precisos de Manchester/Bulário, VLM extraindo JSON válido de imagens de teste e funções dos 3 especialistas prontas para serem plugadas nos grafos de `P3`.

---

### `P3` — Orquestração LangGraph (3 Arquiteturas), HITL e Evals

Responsável pelos contratos centrais de estado, pela construção das 3 arquiteturas comparativas em LangGraph, pelo mecanismo de aprovação humana e pela medição científica dos resultados.

* **Contratos Compartilhados (com apoio de `P1`, `P2`, `P4`):**
  * Definir os schemas **Pydantic** de saída estruturada e o `TriagemState` compartilhado entre todos os nós.
* **Implementação das 3 Arquiteturas (usando as mesmas tools de `P1` e especialistas de `P2`):**
  1. **Workflow de Fluxo Fixo:** Execução linear obrigatória (`Visão/Extração -> RAG Clínico -> MCP Histórico -> Agenda -> Fila`).
  2. **Agente Único (ReAct + Reflexão):** Um único modelo com todas as ferramentas e etapa de autoavaliação antes da resposta final.
  3. **Sistema Multiagente (Supervisor + 3 Especialistas):** Agente Supervisor fazendo roteamento dinâmico e fatiamento de contexto.
* **Memória e Human-in-the-Loop (HITL):**
  * Configurar **LangGraph Checkpointer** (memória de curto prazo) e pausa obrigatória com `interrupt()` antes de qualquer escrita via MCP (`reservar_consulta`, `gerenciar_fila_atendimento`), permitindo retomada após aprovação humana.
* **Observabilidade e Avaliação (Evals):**
  * Integrar **Langfuse** ou **LangSmith** para rastrear latência, tokens (input/output) e custo estimado por 1.000 triagens.
  * Criar script automatizado de benchmark que executa o dataset de `P4` nas 3 arquiteturas e gera as tabelas comparativas (acerto de risco, detecção de alergias, ordenação da fila, bloqueio de ataques e custo-benefício) para justificar a arquitetura do deploy.

* **Diretórios sugeridos:** `src/graphs/` (`workflow_fixo.py`, `agente_unico.py`, `multiagente.py`, `state.py`), `src/evals/`, `tests/test_graphs_hitl.py`.
* **Critério de aceite:** As 3 arquiteturas executando de ponta a ponta com `interrupt()` funcionando, traces visíveis no Langfuse/LangSmith e relatório comparativo gerado.

---

### `P4` — API FastAPI, Interface Web (HITL), Dataset de Testes e Deploy

Responsável pela experiência dos usuários finais (enfermeiro e médico), pela criação do conjunto de casos de teste que valida o sistema e pela entrega em produção.

* **Dataset de Avaliação (30 a 40 casos sintéticos rotulados):**
  * Montar a base de testes com gabarito esperado (risco, alertas de alergia, posição sugerida na fila, bloqueio esperado):
    * **40% Casos de Rotina:** Ficha completa, foto legível, sem conflitos.
    * **40% Casos Complexos / Edge Cases:** Foto parcial/ambígua, alergia grave, comorbidade que altera o risco, conflito de fila/agenda.
    * **20% Testes Adversariais:** Fichas com PII exposto e tentativas de *prompt injection* embutidas em imagens de laudos ou observações.
* **Backend API (FastAPI):**
  * Expor endpoints para submissão de ficha + imagem, acompanhamento do status da triagem, listagem de fila/agenda e endpoint de aprovação/rejeição/reordenação humana (que retoma o grafo pausado no `interrupt()` de `P3` e restaura os dados PII com a função de `P1`).
* **Interface Web (Streamlit ou React):**
  * Tela de entrada para upload da foto do laudo/receita e preenchimento/seleção da ficha técnica.
  * Painel clínico para o médico/enfermeiro visualizar classificação de risco, parecer estruturado e alertas críticos.
  * **Fila Interativa com HITL:** Botões para aprovar, reordenar manualmente ou rejeitar a sugestão antes de efetivar a gravação no banco.
* **Empacotamento e Deploy:**
  * Configurar **Dockerfile** e **Docker Compose** integrando API, UI, servidor MCP e banco.
  * Publicar em nuvem (**Render, Railway ou VPS**) com link público funcional para demonstração.

* **Diretórios sugeridos:** `src/api/`, `src/ui/`, `data/eval_dataset/`, `Dockerfile`, `docker-compose.yml`.
* **Critério de aceite:** Fluxo completo funcionando via navegador (upload -> processamento -> pausa HITL -> aprovação -> gravação no banco), dataset pronto para `P3` rodar os evals e aplicação publicada com URL pública.

---

## 3. Contratos de Integração (Combinar no Dia 1)

Para que **`P1`**, **`P2`**, **`P3`** e **`P4`** trabalhem em paralelo sem esperar uns pelos outros, o grupo deve fechar no início do projeto um arquivo de contratos compartilhados (`src/schemas/`):

1. **Assinatura das Tools MCP (`P1` -> `P2`, `P3`):** Nomes exatos, parâmetros de entrada e JSON de retorno das 4 ferramentas.
2. **Schema `TriagemState` e Saídas Pydantic (`P3` <-> `P2`, `P4`):** Estrutura exata do objeto de entrada (ficha + imagem + `thread_id`), do parecer clínico, dos alertas de segurança e do payload de pausa/retomada do HITL.
3. **Interface de Anonimização (`P1` -> `P3`, `P4`):** Função `mascarar_entrada(texto)` retornando `(texto_mascarado, mapa_tokens)` e `restaurar_dados(texto, mapa_tokens)`.
4. **Formato do Dataset de Evals (`P4` -> `P3`):** JSON/CSV padrão contendo `id`, `categoria` (`rotina`/`complexo`/`adversarial`), `ficha`, `caminho_imagem` e `gabarito_esperado`.

---

## 4. Cronograma Sugerido em Fases

| Fase | `P1` (Dados/MCP/Segurança) | `P2` (RAG/Visão/Especialistas) | `P3` (LangGraph/HITL/Evals) | `P4` (API/UI/Dataset/Deploy) |
| :--- | :--- | :--- | :--- | :--- |
| **Fase 1: Fundações** | Schema do banco + seeds + esqueleto MCP | Coleta das normas + pipeline RAG | Schemas Pydantic + `TriagemState` + esqueleto dos grafos | Esqueleto FastAPI + protótipo da UI + início do dataset (15 casos) |
| **Fase 2: Núcleo** | 4 tools MCP + PII masking + guardrail XML/injection | VLM/OCR + lógica dos 3 especialistas | Implementação das 3 arquiteturas + `interrupt()` HITL | Endpoints completos + tela de fila HITL + fechamento do dataset (30–40 casos) |
| **Fase 3: Integração & Evals** | Testes de segurança e integração MCP | Ajuste fino de prompts e retrieval | Integração Langfuse/LangSmith + execução do benchmark | Integração UI <-> FastAPI <-> Grafo vencedor + Docker Compose |
| **Fase 4: Deploy & Entrega** | Validação final dos dados e logs de segurança | Revisão da qualidade clínica das respostas | Análise da matriz custo-benefício e escolha da arquitetura | Deploy em nuvem (link público) + testes ponta a ponta para demo |
