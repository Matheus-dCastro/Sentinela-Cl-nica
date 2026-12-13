# Proposta de Projeto: Sentinela Clínica — Sistema Multiagente de Triagem Clínica, Segurança do Paciente, Gestão de Farmácia e Apoio ao Atendimento

## 1. Problema Real e Usuários da Solução

Em unidades de urgência (prontos-socorros e UPAs), o processo de acolhimento exige cruzar rapidamente as informações colhidas na triagem, protocolos clínicos de urgência, o histórico prévio do paciente e a disponibilidade de medicamentos na farmácia da unidade. Fazer isso manualmente gera gargalos na fila, risco de desconsiderar alergias ou comorbidades graves, risco de prescrever itens em falta e sobrecarga na priorização de atendimentos.

* **Usuários identificáveis:**
  1. **Enfermeiro(a) de Triagem:** Preenche a triagem (queixa, sinais vitais, doenças pré-existentes, alergias e medicações em uso), que alimenta o histórico do paciente, recebe a classificação de risco e valida a sugestão de ordem da fila. Depois, confirma que o paciente tomou o medicamento, o que dá baixa no estoque.
  2. **Médico(a) Plantonista:** Recebe um resumo estruturado do quadro clínico, alertas de alergias, comorbidades e interações clínicas relevantes, registra no sistema o medicamento prescrito e outras indicações e recebe sugestões de substituição terapêutica quando o medicamento estiver em falta.
  3. **Farmacêutico(a) / Gestor(a) da Unidade:** Acompanha a previsão de cobertura do estoque por faixa etária e aprova as reservas de medicamentos.

* **Escopo de Dados:** Utilizaremos protocolos médicos públicos reais e uma base sintética realista de fichas de triagem, históricos clínicos e estoque de medicamentos (evitando exposição de dados sensíveis reais da LGPD).

---

## 2. Fontes de Dados, Documentos e Sistemas Externos

* **Base Normativa (RAG):**
  * **Protocolo de Manchester (`data/normas/manchester/`):** Regras e fluxogramas de classificação de risco clínico (Emergência, Muito Urgente, Urgente, Pouco Urgente, Não Urgente) em arquivos Markdown estruturados.
  * **Diretrizes Clínicas e Bulário de Referência (`data/normas/bulario_diretrizes/`):** Base para checagem de interações medicamentosas, contraindicações e alertas de segurança clínica frente a alergias e comorbidades.
  * **Estratégia de Indexação:** Chunking estrutural em Markdown (`#`, `##`, `###`) concatenando a hierarquia de títulos ao conteúdo (evitando *chunks* órfãos), fallback para seções longas, pré-filtragem por metadado de origem (`manchester` vs. `bulario_diretrizes`) e vetores de **1024 dimensões** gerados com **`BAAI/bge-m3`** em **PostgreSQL + `pgvector`**.

* **Sistemas Externos via MCP (Model Context Protocol):** Servidor MCP próprio expondo ferramentas determinísticas conectadas ao banco **PostgreSQL** único da unidade (que unifica tabelas relacionais, vetores do RAG e estado do LangGraph):
  * `consultar_historico_paciente`: Busca alergias, comorbidades, medicações em uso e atendimentos prévios.
  * `registrar_no_historico`: Grava no histórico as informações da triagem (enfermeiro) e a prescrição e indicações (médico), após confirmação do profissional.
  * `gerenciar_fila_atendimento`: Lê e atualiza a ordem sugerida da fila de espera (somente na etapa de triagem).
  * `verificar_estoque_e_demanda`: Consulta a contagem atual de medicamentos e projeta a duração do estoque cruzando o consumo histórico com a distribuição por faixa etária.
  * `reservar_medicamento`: Registra a reserva de um medicamento após aprovação humana.
  * `confirmar_administracao`: Após a confirmação do enfermeiro de que o paciente tomou o medicamento, dá baixa no estoque e registra o consumo.

* **Memória:**
  * *Curto Prazo (LangGraph Checkpointer em PostgreSQL):* Mantém o contexto da triagem em andamento e o estado pausado aguardando aprovação humana.
  * *Longo Prazo:* Histórico de atendimentos, padrões de demanda de medicamentos e decisões clínicas validadas anteriormente na unidade.

---

## 3. Arquitetura do Sistema (Multiagente e Separação de Carga)

O núcleo da solução opera com um padrão **Supervisor + Especialistas** em **LangGraph**, utilizando saídas estruturadas (**Pydantic**) entre os nós e separando o processamento leve (local) do processamento pesado em GPU (Google Colab Pro):

| Agente | Papel e Responsabilidade | Ferramentas e Recursos |
| --- | --- | --- |
| **1. Agente Supervisor** | Orquestra o fluxo, analisa o estado do caso e aciona apenas os especialistas necessários (evitando chamadas redundantes em casos simples). | Roteamento dinâmico e gestão de estado (LangGraph) |
| **2. Agente de Triagem & Fila** | Lê a triagem preenchida pelo enfermeiro (queixa, sinais vitais, doenças pré-existentes, alergias e medicações em uso), extrai sintomas e medicações citadas em JSON estruturado, classifica o risco clínico e propõe a **posição na fila**. | LLM (API externa) + RAG (`pgvector` / Protocolo de Manchester) + MCP (`registrar_no_historico`, `gerenciar_fila_atendimento`) + **HITL** |
| **3. Agente de Medicamentos** | Registra no histórico o medicamento prescrito e outras indicações informadas pelo médico, verifica o estoque, projeta sua duração por faixa etária, sugere substituto quando houver falta e propõe a reserva. | MCP (`registrar_no_historico`, `verificar_estoque_e_demanda`, `reservar_medicamento`) + RAG (`pgvector` / Diretrizes e Bulário) + **HITL** |
| **4. Agente de Segurança & Parecer** | Consulta o histórico do paciente, cruza sintomas, medicações (em uso, prescritas e substitutas) com alergias, comorbidades e diretrizes e redige o parecer ao médico com alertas e recomendações. Não altera a classificação de risco nem a fila. | MCP (`consultar_historico_paciente`) + RAG (`pgvector` / Diretrizes e Bulário) |

### Topologia de Execução (Leve Local + GPU Remota)

* **Aplicação Local (Docker Compose):** Executa o Frontend, a API FastAPI de orquestração (LangGraph), o Servidor MCP e o cliente RAG leve (apenas consultas e chamadas HTTP).
* **Persistência (`PostgreSQL + pgvector`):** Banco único persistente (via volume Docker local ou instância gerenciada online, como Neon/Supabase), eliminando a necessidade de reindexar o RAG a cada execução.
* **Worker Pesado Stateless (Google Colab Pro):** Responsável pela **ingestão única** dos documentos Markdown (`BAAI/bge-m3`, 1024d) e, em tempo de execução, por todo processamento pesado que exija GPU/memória (vetorização de consultas via `POST /embed` ou normalizações locais). Exposto via túnel HTTPS seguro (ngrok com domínio estático ou Cloudflare Tunnel) protegido por `X-API-Key` e rota `GET /health`.
* **Modelos Cognitivos (LLM):** Executados preferencialmente via APIs externas (Google Gemini, Groq, OpenAI, etc.) com dados já anonimizados, mantendo modelos locais no Colab apenas quando necessário.

---

## 4. Segurança, Guardrails e Human-in-the-Loop (HITL)

Como o sistema lida com saúde e dados pessoais, a arquitetura incorpora travas rígidas:

* **Anonimização na Entrada (PII/PHI Masking):** Camada determinística antes do LLM que mascara nome completo e CPF por tokens reversíveis (`[PACIENTE_1]`), restaurando os dados apenas na interface local do profissional.
* **Proteção contra Indirect Prompt Injection:** Textos livres da triagem e das indicações médicas são isolados em delimitadores XML e validados por um guardrail de entrada para impedir comandos maliciosos (ex.: observação tentando forçar prioridade máxima na fila).
* **Human-in-the-Loop (HITL) Obrigatório:** O sistema **nunca** altera a fila oficial, reserva ou libera medicamentos de forma autônoma. Usando `interrupt()` do LangGraph, o fluxo pausa e exige a aprovação explícita do enfermeiro, médico ou farmacêutico na interface antes de efetivar qualquer escrita via MCP.

---

## 5. Comparação das 3 Arquiteturas e Avaliação (Evals)

Para atender aos critérios da disciplina, implementaremos exatamente as mesmas ferramentas MCP, bases RAG e casos de teste em três arquiteturas:

1. **Workflow de Fluxo Fixo:** Execução linear obrigatória (`Triagem -> RAG Manchester -> Fila -> Histórico/Segurança/Parecer -> Prescrição médica -> Estoque -> Checagem de segurança da prescrição`), sem desvios.
2. **Agente Único (ReAct + Reflexão):** Um único modelo com acesso a todas as ferramentas e prompts simultaneamente, realizando autoavaliação antes de responder.
3. **Sistema Multiagente (Supervisor + 3 Especialistas):** Arquitetura proposta acima com contexto fatiado por especialidade.

### Dataset de Teste e Métricas

* **Base de Avaliação (30 a 40 casos sintéticos rotulados):**
  * *40% Casos de Rotina:* Ficha completa, medicamento disponível e paciente sem alergias ou comorbidades conflitantes (onde o Workflow Fixo tende a ser mais rápido e barato).
  * *40% Casos Complexos / Edge Cases:* Ficha incompleta ou ambígua, paciente com alergia grave ou comorbidade que altera o risco clínico, medicamento em falta exigindo substituto, ou conflito de prioridade na fila (onde o Multiagente evita poluição de contexto e supera as outras arquiteturas).
  * *20% Testes Adversariais:* Fichas com dados sensíveis expostos e tentativas de *prompt injection* embutidas nos campos de texto livre.

* **Métricas Registradas (via Langfuse ou LangSmith):**
  * Taxa de acerto na classificação de risco, na detecção de alergias/alertas clínicos, na checagem de estoque/substituição e na ordenação correta da fila;
  * Taxa de bloqueio de ataques de segurança e vazamento de dados;
  * Consumo médio de tokens (input/output), latência por atendimento e custo estimado por 1.000 triagens.

* **Critério de Deploy:** A arquitetura vencedora na matriz de custo-benefício e segurança será a escolhida e justificada para o deploy final.

---

## 6. Ambiente de Execução, Interface de Uso e Demonstração

* **Backend e Orquestração (Local):** API em **FastAPI** executando os grafos em **LangGraph**, servidor **MCP** e cliente de integração com o banco e com o worker do Colab, containerizados localmente com **Docker Compose** (mantendo apenas processamento leve na máquina local).
* **Banco de Dados (`PostgreSQL + pgvector`):** Container Docker próprio com `pgvector` e script SQL de inicialização (ou instância gerenciada online compatível, como Neon/Supabase), armazenando dados relacionais, vetores de 1024 dimensões e checkpoints.
* **Worker de GPU (Google Colab Pro):** Notebook stateless conectado via túnel HTTPS (`ngrok` / `Cloudflare Tunnel`) com `X-API-Key` e `GET /health` para vetorização (`BAAI/bge-m3`) e processamentos pesados sob demanda.
* **Interface Web Local (Streamlit ou React):**
  * Tela de triagem para o enfermeiro preencher ou selecionar a ficha técnica;
  * Tela para o enfermeiro confirmar a administração do medicamento;
  * Tela para o médico registrar o medicamento prescrito e outras indicações;
  * Painel de observabilidade para o médico/enfermeiro visualizar o parecer clínico, classificação de risco, alertas de alergia/comorbidades, situação do estoque e previsão de demanda por faixa etária;
  * **Fila Interativa com Aprovação Humana (HITL):** Botões para aprovar, reordenar manualmente ou rejeitar a sugestão dos agentes antes de gravar no sistema.
* **Apresentação e Replicabilidade:** A demonstração será **presencial** (com o ambiente local e o worker do Colab ativos, podendo utilizar um túnel simples caso seja necessário expor acesso temporário). O `README.md` trará o passo a passo completo (Dockerfile/Docker Compose, SQL, `.env` e notebook do Colab) para replicação do experimento.

---

## 7. Divisão Sugerida de Tarefas para o Grupo

1. **Dados, PostgreSQL, Servidor MCP e Segurança:** Modelar o banco PostgreSQL (pacientes, históricos, fila, estoque, reservas), estruturar as 6 ferramentas MCP e implementar anonimização PII/PHI + guardrails contra prompt injection.
2. **RAG (`pgvector` + Colab) e Especialistas:** Preparar o chunking estrutural em Markdown de `data/normas/`, executar a ingestão e o worker de embedding (`BAAI/bge-m3`, 1024d) e processamento pesado no Google Colab Pro, implementar o retriever com pré-filtragem e a lógica dos 3 especialistas.
3. **Arquiteturas LangGraph (Workflow, Agente Único e Multiagente) e Evals:** Implementar os três grafos compartilhando as mesmas ferramentas, schemas Pydantic, Checkpointer PostgreSQL e nós de HITL, além dos benchmarks com Langfuse/LangSmith.
4. **API FastAPI, Interface Web Local, Dataset e Documentação de Ambiente:** Desenvolver a API local e a tela de triagem/aprovação humana, montar os 30–40 casos de teste, empacotar no Docker Compose (incluindo túnel opcional para demo) e documentar no `README.md` como replicar o experimento.
