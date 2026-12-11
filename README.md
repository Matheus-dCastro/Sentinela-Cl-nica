# Sentinela Clínica

Sistema multiagente (LangGraph + MCP) para triagem clínica e apoio ao atendimento em saúde. Analisa fichas e fotos de laudos com VLM, aplica o Protocolo de Manchester via RAG, alerta alergias do histórico do paciente e sugere priorização de fila e agenda com Human-in-the-Loop (HITL) e proteção de dados.

## Documentação

- [Proposta de Implementação](./PROPOSTA.md)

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
  * **Protocolo de Manchester:** Regras e fluxogramas de classificação de risco clínico (Emergência, Muito Urgente, Urgente, Pouco Urgente, Não Urgente).
  * **Diretrizes Clínicas e Bulário de Referência:** Base para checagem de interações medicamentosas, contraindicações e alertas de segurança clínica frente a alergias e comorbidades.

* **Sistemas Externos via MCP (Model Context Protocol):** Servidor MCP próprio expondo ferramentas determinísticas conectadas a um banco **SQLite/PostgreSQL** da unidade:
  * `consultar_historico_paciente`: Busca alergias, comorbidades, medicações em uso e atendimentos prévios.
  * `consultar_agenda_medica` / `reservar_consulta`: Verifica disponibilidade de horários e registra agendamentos/retornos.
  * `gerenciar_fila_atendimento`: Lê e atualiza a ordem sugerida da fila de espera.

* **Memória:**
  * *Curto Prazo (LangGraph Checkpointer):* Mantém o contexto da triagem em andamento e o estado pausado aguardando aprovação humana.
  * *Longo Prazo:* Histórico de atendimentos e decisões clínicas validadas anteriormente na unidade.

---

## 3. Arquitetura do Sistema (Multiagente)

O núcleo da solução opera com um padrão **Supervisor + Especialistas** em **LangGraph**, utilizando saídas estruturadas (**Pydantic**) entre os nós:

| Agente | Papel e Responsabilidade | Ferramentas e Recursos |
| --- | --- | --- |
| **1. Agente Supervisor** | Orquestra o fluxo, analisa o estado do caso e aciona apenas os especialistas necessários (evitando chamadas redundantes em casos simples). | Roteamento dinâmico e gestão de estado (LangGraph) |
| **2. Agente de Triagem & Visão** | Lê a ficha técnica e a foto do laudo/receita (OCR/VLM), extrai sintomas, CID e medicações citadas em JSON estruturado e classifica o risco clínico. | Modelo Multimodal + RAG (Protocolo de Manchester) |
| **3. Agente de Histórico & Segurança Clínica** | Consulta o histórico do paciente, cruza sintomas e medicações citadas com alergias, comorbidades e diretrizes para emitir alertas críticos de segurança. | MCP (`consultar_historico_paciente`) + RAG (Diretrizes/Bulário) |
| **4. Agente de Apoio Clínico, Agenda & Fila** | Consolida o parecer de apoio ao médico, propõe a **priorização da fila** considerando o risco e vulnerabilidades do caso e prepara agendamentos/retornos. | MCP (`consultar_agenda_medica`, `reservar_consulta`, `gerenciar_fila_atendimento`) + **HITL** |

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

## 6. Deploy e Interface de Uso

* **Backend:** API em **FastAPI** executando os grafos em **LangGraph**, servidor **MCP** e banco **SQLite/PostgreSQL**, containerizados com **Docker**.
* **Interface Web (Streamlit ou React):**
  * Tela de entrada para upload da foto do laudo/receita e preenchimento/seleção da ficha técnica;
  * Painel de observabilidade para o médico/enfermeiro visualizar o parecer clínico, classificação de risco e alertas de alergia/comorbidades;
  * **Fila Interativa com Aprovação Humana (HITL):** Botões para aprovar, reordenar manualmente ou rejeitar a sugestão dos agentes antes de gravar no sistema.
* **Hospedagem:** Deploy em nuvem (Render, Railway ou VPS) com link público ativo para demonstração.

---

## 7. Divisão Sugerida de Tarefas para o Grupo

1. **Dados, RAG e Servidor MCP:** Montar o banco SQLite (pacientes, históricos, agenda, fila), estruturar as ferramentas MCP e indexar os documentos (Protocolo de Manchester + Diretrizes/Bulário).
2. **Arquiteturas LangGraph (Workflow, Agente Único e Multiagente):** Implementar os três grafos compartilhando as mesmas ferramentas, schemas Pydantic e nós de HITL.
3. **Segurança, Guardrails e Evals:** Construir o mascaramento de PII, filtros contra prompt injection, dataset de testes e integração com Langfuse/LangSmith para gerar as tabelas comparativas.
4. **Interface Web e Deploy:** Desenvolver a tela de triagem/aprovação humana, empacotar tudo no Docker Compose e publicar na nuvem.
