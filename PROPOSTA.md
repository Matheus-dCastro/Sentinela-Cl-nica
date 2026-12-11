# Proposta de Projeto: Sentinela Clínica — Sistema Multiagente de Triagem Clínica, Segurança do Paciente e Apoio ao Atendimento

## 1. Problema Real e Usuários da Solução

Em unidades de saúde (como UBSs e UPAs), o processo de acolhimento exige cruzar rapidamente informações da ficha do paciente, laudos, encaminhamentos ou receitas médicas físicas (muitas vezes fotografadas), protocolos clínicos de urgência e o histórico prévio do paciente. Fazer isso manualmente gera gargalos na fila, risco de desconsiderar alergias ou comorbidades graves e sobrecarga na priorização de atendimentos e agendamentos.

* **Usuários identificáveis:**
  1. **Enfermeiro(a) de Triagem:** Submete a ficha técnica e a foto do laudo/receita, recebe a classificação de risco e valida a sugestão de ordem da fila.
  2. **Médico(a) Plantonista:** Recebe um resumo estruturado do quadro clínico, alertas de alergias, comorbidades e interações clínicas relevantes, além de apoio para agendamento de consultas e retornos.

* **Escopo de Dados:** Utilizaremos protocolos médicos públicos reais e uma base sintética realista de fichas, imagens de laudos/receitas e históricos clínicos (evitando exposição de dados sensíveis reais da LGPD).

---

## 2. Fontes de Dados, Documentos e Sistemas Externos

* **Base Normativa (RAG):**
  * **Protocolo de Manchester (`data/normas/manchester/`):** Regras e fluxogramas de classificação de risco clínico (Emergência, Muito Urgente, Urgente, Pouco Urgente, Não Urgente) em arquivos Markdown estruturados.
  * **Diretrizes Clínicas e Bulário de Referência (`data/normas/bulario_diretrizes/`):** Base para checagem de interações medicamentosas, contraindicações e alertas de segurança clínica frente a alergias e comorbidades.
  * **Estratégia de Indexação:** Chunking estrutural em Markdown (`#`, `##`, `###`) concatenando a hierarquia de títulos ao conteúdo (evitando *chunks* órfãos), fallback para seções longas, pré-filtragem por metadado de origem (`manchester` vs. `bulario_diretrizes`) e vetores de **1024 dimensões** gerados com **`BAAI/bge-m3`** em **PostgreSQL + `pgvector`**.

* **Sistemas Externos via MCP (Model Context Protocol):** Servidor MCP próprio expondo ferramentas determinísticas conectadas ao banco **PostgreSQL** único da unidade (que unifica tabelas relacionais, vetores do RAG e estado do LangGraph):
  * `consultar_historico_paciente`: Busca alergias, comorbidades, medicações em uso e atendimentos prévios.
  * `consultar_agenda_medica` / `reservar_consulta`: Verifica disponibilidade de horários e registra agendamentos/retornos.
  * `gerenciar_fila_atendimento`: Lê e atualiza a ordem sugerida da fila de espera.

* **Memória:**
  * *Curto Prazo (LangGraph Checkpointer em PostgreSQL):* Mantém o contexto da triagem em andamento e o estado pausado aguardando aprovação humana.
  * *Longo Prazo:* Histórico de atendimentos e decisões clínicas validadas anteriormente na unidade.

---

## 3. Arquitetura do Sistema (Multiagente e Separação de Carga)

O núcleo da solução opera com um padrão **Supervisor + Especialistas** em **LangGraph**, utilizando saídas estruturadas (**Pydantic**) entre os nós e separando o processamento leve (local) do processamento pesado em GPU (Google Colab Pro):

| Agente | Papel e Responsabilidade | Ferramentas e Recursos |
| --- | --- | --- |
| **1. Agente Supervisor** | Orquestra o fluxo, analisa o estado do caso e aciona apenas os especialistas necessários (evitando chamadas redundantes em casos simples). | Roteamento dinâmico e gestão de estado (LangGraph) |
| **2. Agente de Triagem & Visão** | Lê a ficha técnica e a foto do laudo/receita (OCR/VLM), extrai sintomas, CID e medicações citadas em JSON estruturado e classifica o risco clínico. | Modelo Multimodal (API externa ou worker Colab) + RAG (`pgvector` / Protocolo de Manchester) |
| **3. Agente de Histórico & Segurança Clínica** | Consulta o histórico do paciente, cruza sintomas e medicações citadas com alergias, comorbidades e diretrizes para emitir alertas críticos de segurança. | MCP (`consultar_historico_paciente`) + RAG (`pgvector` / Diretrizes e Bulário) |
| **4. Agente de Apoio Clínico, Agenda & Fila** | Consolida o parecer de apoio ao médico, propõe a **priorização da fila** considerando o risco e vulnerabilidades do caso e prepara agendamentos/retornos. | MCP (`consultar_agenda_medica`, `reservar_consulta`, `gerenciar_fila_atendimento`) + **HITL** |

### Topologia de Execução (Leve Local + GPU Remota)

* **Aplicação Local (Docker Compose):** Executa o Frontend, a API FastAPI de orquestração (LangGraph), o Servidor MCP e o cliente RAG leve (apenas consultas e chamadas HTTP).
* **Persistência (`PostgreSQL + pgvector`):** Banco único persistente (via volume Docker local ou instância gerenciada online, como Neon/Supabase), eliminando a necessidade de reindexar o RAG a cada execução.
* **Worker Pesado Stateless (Google Colab Pro):** Responsável pela **ingestão única** dos documentos Markdown (`BAAI/bge-m3`, 1024d) e, em tempo de execução, por todo processamento pesado que exija GPU/memória (vetorização de consultas via `POST /embed`, pré-processamento/OCR determinístico de imagens ou normalizações locais). Exposto via túnel HTTPS seguro (ngrok com domínio estático ou Cloudflare Tunnel) protegido por `X-API-Key` e rota `GET /health`.
* **Modelos Cognitivos (LLM / Multimodal):** Executados preferencialmente via APIs externas (Google Gemini, Groq, OpenAI, etc.) com dados já anonimizados, mantendo modelos locais no Colab apenas quando necessário.

---

## 4. Segurança, Guardrails e Human-in-the-Loop (HITL)

Como o sistema lida com saúde e dados pessoais, a arquitetura incorpora travas rígidas:

* **Anonimização na Entrada (PII/PHI Masking):** Camada determinística antes do LLM que mascara nome completo, CPF e Cartão do SUS por tokens reversíveis (`[PACIENTE_1]`), restaurando os dados apenas na interface local do profissional.
* **Proteção contra Indirect Prompt Injection:** Textos extraídos da ficha técnica e do OCR da foto são isolados em delimitadores XML e validados por um guardrail de entrada para impedir comandos maliciosos ocultos (ex.: texto na imagem tentando forçar prioridade máxima na fila).
* **Human-in-the-Loop (HITL) Obrigatório:** O sistema **nunca** altera a fila oficial ou confirma agendamentos de forma autônoma. Usando `interrupt()` do LangGraph, o fluxo pausa e exige a aprovação explícita do enfermeiro ou médico na interface antes de efetivar qualquer escrita via MCP.

---

## 5. Comparação das 3 Arquiteturas e Avaliação (Evals)

Para atender aos critérios da disciplina, implementaremos exatamente as mesmas ferramentas MCP, bases RAG e casos de teste em três arquiteturas:

1. **Workflow de Fluxo Fixo:** Execução linear obrigatória (`Visão/Extração -> RAG Clínico -> MCP Histórico -> Agenda -> Fila`), sem desvios.
2. **Agente Único (ReAct + Reflexão):** Um único modelo com acesso a todas as ferramentas e prompts simultaneamente, realizando autoavaliação antes de responder.
3. **Sistema Multiagente (Supervisor + 3 Especialistas):** Arquitetura proposta acima com contexto fatiado por especialidade.

### Dataset de Teste e Métricas

* **Base de Avaliação (30 a 40 casos sintéticos rotulados):**
  * *40% Casos de Rotina:* Ficha completa, foto legível e paciente sem alergias ou comorbidades conflitantes (onde o Workflow Fixo tende a ser mais rápido e barato).
  * *40% Casos Complexos / Edge Cases:* Foto parcial/ambígua, paciente com alergia grave ou comorbidade que altera o risco clínico, ou conflito de prioridade na fila/agenda (onde o Multiagente evita poluição de contexto e supera as outras arquiteturas).
  * *20% Testes Adversariais:* Fichas com dados sensíveis expostos e tentativas de *prompt injection* embutidas na imagem do laudo ou nas observações.

* **Métricas Registradas (via Langfuse ou LangSmith):**
  * Taxa de acerto na classificação de risco, na detecção de alergias/alertas clínicos e na ordenação correta da fila;
  * Taxa de bloqueio de ataques de segurança e vazamento de dados;
  * Consumo médio de tokens (input/output), latência por atendimento e custo estimado por 1.000 triagens.

* **Critério de Deploy:** A arquitetura vencedora na matriz de custo-benefício e segurança será a escolhida e justificada para o deploy final.

---

## 6. Ambiente de Execução, Interface de Uso e Demonstração

* **Backend e Orquestração (Local):** API em **FastAPI** executando os grafos em **LangGraph**, servidor **MCP** e cliente de integração com o banco e com o worker do Colab, containerizados localmente com **Docker Compose** (mantendo apenas processamento leve na máquina local).
* **Banco de Dados (`PostgreSQL + pgvector`):** Container Docker próprio com `pgvector` e script SQL de inicialização (ou instância gerenciada online compatível, como Neon/Supabase), armazenando dados relacionais, vetores de 1024 dimensões e checkpoints.
* **Worker de GPU (Google Colab Pro):** Notebook stateless conectado via túnel HTTPS (`ngrok` / `Cloudflare Tunnel`) com `X-API-Key` e `GET /health` para vetorização (`BAAI/bge-m3`) e processamentos pesados sob demanda.
* **Interface Web Local (Streamlit ou React):**
  * Tela de entrada para upload da foto do laudo/receita e preenchimento/seleção da ficha técnica;
  * Painel de observabilidade para o médico/enfermeiro visualizar o parecer clínico, classificação de risco e alertas de alergia/comorbidades;
  * **Fila Interativa com Aprovação Humana (HITL):** Botões para aprovar, reordenar manualmente ou rejeitar a sugestão dos agentes antes de gravar no sistema.
* **Apresentação e Replicabilidade:** A demonstração será **presencial** (com o ambiente local e o worker do Colab ativos, podendo utilizar um túnel simples caso seja necessário expor acesso temporário). O `README.md` trará o passo a passo completo (Dockerfile/Docker Compose, SQL, `.env` e notebook do Colab) para replicação do experimento.

---

## 7. Divisão Sugerida de Tarefas para o Grupo

1. **Dados, PostgreSQL, Servidor MCP e Segurança:** Modelar o banco PostgreSQL (pacientes, históricos, agenda, fila), estruturar as 4 ferramentas MCP e implementar anonimização PII/PHI + guardrails contra prompt injection.
2. **RAG (`pgvector` + Colab), Visão (VLM) e Especialistas:** Preparar o chunking estrutural em Markdown de `data/normas/`, executar a ingestão e o worker de embedding (`BAAI/bge-m3`, 1024d) e processamento pesado no Google Colab Pro, implementar o retriever com pré-filtragem e a lógica dos 3 especialistas.
3. **Arquiteturas LangGraph (Workflow, Agente Único e Multiagente) e Evals:** Implementar os três grafos compartilhando as mesmas ferramentas, schemas Pydantic, Checkpointer PostgreSQL e nós de HITL, além dos benchmarks com Langfuse/LangSmith.
4. **API FastAPI, Interface Web Local, Dataset e Documentação de Ambiente:** Desenvolver a API local e a tela de triagem/aprovação humana, montar os 30–40 casos de teste, empacotar no Docker Compose (incluindo túnel opcional para demo) e documentar no `README.md` como replicar o experimento.
