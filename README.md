# Sentinela Clínica

Sistema multiagente (**LangGraph + MCP + RAG**) para triagem clínica, segurança do paciente, gestão de farmácia e apoio ao atendimento em urgência (pronto-socorro e UPA). Analisa a triagem preenchida pelo enfermeiro, registra a prescrição do médico, aplica o Protocolo de Manchester e Bulário/Diretrizes via RAG (`PostgreSQL + pgvector` + `BAAI/bge-m3` no Colab), alerta alergias do histórico do paciente, verifica o estoque de medicamentos e sugere priorização de fila com **Human-in-the-Loop (HITL)** e proteção de dados (LGPD).

## Documentação

* [Proposta do Projeto](./PROPOSTA.md)
* [Divisão de Tarefas (`P1`–`P4`)](./DIVISAO.md)

---

## Arquivos online:
para o notebook ja com as key do groq (link a baixo) é preciso solicitar o acesso para o documento:


   Notebook: https://colab.research.google.com/drive/1Ti3Qanh_hlwVm5bwpI9Kwfzm9JLJf3aS?usp=sharing 
   
   langfuse: https://us.cloud.langfuse.com/project/cmxmin2r900d1ad0jjlm9pc52/dashboards/cmxmmgibm071fad0e3km7qe18

## Arquitetura do Sistema (Hexagonal — Ports & Adapters)

O projeto adota **Arquitetura Hexagonal (Ports & Adapters)** para isolar as regras clínicas e fluxos de triagem da infraestrutura externa (FastAPI, PostgreSQL/`pgvector`, Worker Colab via HTTP, APIs de LLM, LangGraph e MCP).

### Estrutura de Pastas

```text
Sentinela-Cl-nica/
├── colab/                               # Worker stateless (GPU Colab Pro: ingestão única, /health, /embed)
├── data/
│   └── normas/                          # Base normativa em Markdown (manchester/ e bulario_diretrizes/)
├── docker/                              # Dockerfiles, docker-compose e scripts SQL de inicialização
├── docs/                                # Documentação de referência e fontes originais
├── src/
│   └── sentinela/
│       ├── domain/                      # Núcleo puro (zero dependências externas)
│       │   ├── entities/                # Entidades (Paciente, Triagem, Parecer, Alerta, Fila)
│       │   ├── value_objects/           # Classificação de Risco (Manchester), Status HITL, Tokens PII
│       │   └── exceptions.py            # Exceções de domínio
│       ├── application/                 # Casos de uso + Contratos (Portas)
│       │   ├── ports/                   # Protocols/Interfaces (RAG, Embedding, MCP, Segurança, Orquestrador)
│       │   └── services/                # Casos de uso (IniciarTriagem, ConsultarTriagem, AplicarDecisaoHITL)
│       ├── infrastructure/              # Adaptadores de saída (Driven Adapters)
│       │   ├── db/                      # Conexão PostgreSQL, tabelas relacionais e seeds (P1)
│       │   ├── mcp/                     # Servidor e cliente MCP com as 6 tools determinísticas (P1)
│       │   ├── security/                # Mascaramento PII/PHI reversível + guardrail XML/injection (P1)
│       │   ├── rag/                     # Chunker Markdown, PgVectorRepository, HttpColabEmbeddingAdapter (P2)
│       │   ├── llm/                     # Adaptadores LLM e lógica dos 3 especialistas clínicos (P2)
│       │   ├── orchestration/           # 3 arquiteturas LangGraph + Checkpointer Postgres + interrupt() (P3)
│       │   └── observability/           # Adaptador Langfuse / LangSmith (P3)
│       ├── controllers/                 # Adaptadores de entrada (Driving Adapters)
│       │   ├── http/                    # FastAPI: rotas, schemas HTTP e dependências (P4)
│       │   ├── ui/                      # Interface Web local (Streamlit) com fila HITL (P4)
│       │   └── evals/                   # Runner de benchmark comparativo das 3 arquiteturas (P3)
│       └── main/                        # Composition Root (configuração .env e injeção de dependências)
└── tests/
    ├── unit/                            # Testes unitários isolados (com fakes/mocks das Ports)
    ├── integration/                     # Testes de integração (Postgres/pgvector, MCP, Colab/API)
    └── e2e/                             # Testes ponta a ponta (API + Worker/Grafo + HITL)
```

### Regra da Dependência

1. **`domain/`** não importa nenhuma outra camada nem frameworks externos.
2. **`application/`** importa apenas **`domain/`** e define as **`ports/`** (interfaces).
3. **`infrastructure/`** e **`controllers/`** importam **`application/`** e **`domain/`** (nunca `controllers/` acessando `infrastructure/` diretamente fora do Composition Root).
4. **`main/`** conecta as implementações concretas (`infrastructure/`) às portas (`application/ports/`) e entrega aos `controllers/`.

---

## Execução via Notebook (Google Colab — Recomendado)

A forma principal e centralizada de executar toda a aplicação é através do notebook [`colab/aplicação_do_sentinela.ipynb`](./colab/aplicação_do_sentinela.ipynb), que sobe toda a stack (banco online, Worker GPU de embeddings, API FastAPI e Frontend Streamlit) em um único ambiente e gera uma URL pública HTTPS para acesso pelo navegador.

> [!IMPORTANT]
> **Deve ser executado no kernel do Google Colab (com GPU ativa):**
> Para funcionar corretamente e com o melhor desempenho, o notebook **precisa rodar diretamente no kernel do Google Colab** (e **não** em kernel Jupyter local/Windows):
> 1. **Aceleração por GPU (`T4` / CUDA):** o notebook carrega o modelo de embeddings `BAAI/bge-m3` (1024 dimensões) em `cuda` com `torch.float16`. Sem a GPU do Colab, a geração de embeddings e as consultas RAG caem para CPU e ficam lentas. No Colab, selecione **Ambiente de execução → Alterar tipo de ambiente de execução → Python 3 + GPU (T4)**.
> 2. **Secrets nativos do Colab (`google.colab.userdata`):** a leitura de credenciais (`GROQ_API_KEY`, `DATABASE_URL`, etc.) integra-se diretamente ao gerenciador de Secrets do Google Colab.
> 3. **Ambiente Linux e túneis de rede:** o notebook clona o projeto em `/content/Sentinela-Cl-nica`, gerencia processos Unix (`pkill`, logs em `/tmp/sentinela_api.log` e `/tmp/sentinela_ui.log`) e baixa o binário `cloudflared-linux-amd64` (com fallback para `ssh`/`localhost.run` ou suporte a `ngrok`) para criar o túnel HTTPS público.

### Pré-requisitos no Colab

1. Abra [`colab/aplicação_do_sentinela.ipynb`](./colab/aplicação_do_sentinela.ipynb) no **Google Colab** (preferencialmente Colab Pro com GPU **T4**).
2. Configure os **Secrets** no painel lateral esquerdo do Colab (ícone de chave):
   * `GROQ_API_KEY` (ou `GROQ_API_KEYS` separadas por vírgula para rotação/fallback automático) — obrigatória para subir a API real.
   * `DATABASE_URL` — string de conexão do PostgreSQL + `pgvector` online (Neon / Supabase). *(O notebook traz uma URL padrão configurada caso não seja sobrescrita nos Secrets).*
   * **Opcionais:** `MOTOR` (`multiagente` | `workflow_fixo` | `agente_unico`), `GROQ_MODEL`, `GROQ_FALLBACK_MODELS`, `GROQ_GUARDRAIL_MODEL`, `COLAB_API_KEY`, `COLAB_TUNNEL_PROVIDER` (`cloudflared` ou `ngrok`), `NGROK_AUTHTOKEN` e `NGROK_DOMAIN`.

### Como funciona a execução passo a passo no Notebook

Execute as células em sequência do início ao fim:

1. **Instalação, Repositório e Secrets (Células iniciais):**
   * Instala as dependências (`fastapi`, `uvicorn`, `langgraph`, `streamlit`, `sentence-transformers`, `torch`, `psycopg[binary]`, `pgvector`, `pyngrok`, etc.).
   * Clona (ou atualiza via `git pull --ff-only`) o repositório em `/content/Sentinela-Cl-nica` e configura o `PYTHONPATH` para o kernel e subprocessos.
   * Carrega os Secrets do Colab e exporta as variáveis de ambiente (`COLAB_WORKER_URL=http://127.0.0.1:8010`, `SENTINELA_API_URL=http://127.0.0.1:8000`, chaves Groq, `DATABASE_URL`, etc.).
2. **Seção 1 — Setup do Banco Relacional Online:**
   * Executa `preparar_banco()` para criar as tabelas relacionais e inserir os dados fictícios iniciais (12 pacientes e 13 medicamentos). É **idempotente**: se o banco já estiver populado, apenas confirma e não duplica registros.
3. **Seção 2 — Worker GPU de Embeddings (`:8010`):**
   * Carrega `BAAI/bge-m3` na GPU do Colab e inicia em background um servidor FastAPI interno em `http://127.0.0.1:8010` (`GET /health` e `POST /embed`), validando a resposta via `HttpColabEmbeddingAdapter`.
4. **Seção 3 — Indexação e Validação do RAG (`pgvector`):**
   * Garante a extensão `vector`, a tabela `rag_normative_chunks` e os índices HNSW/GIN no PostgreSQL online.
   * Se os chunks de `manchester` e `bulario_diretrizes` já estiverem gravados e `FORCAR_REINDEXACAO = False`, pula a reindexação automaticamente (ideal para apresentações); caso contrário, indexa `data/normas/` usando a GPU. Em seguida valida buscas reais no banco vetorial.
5. **Seção 4 — Backend API (`:8000`) e Frontend Streamlit (`:8501`):**
   * Inicia o backend real (`uvicorn sentinela.main.api_factory:criar_app_real --factory`) com guardrail anti-injection, mascaramento PII/PHI e os 3 motores LangGraph trocáveis em runtime (`PUT /motor`).
   * Inicia o frontend Streamlit (`src/sentinela/controllers/ui/app.py`) conectado localmente à API (`127.0.0.1:8000`).
6. **Seção 5 — Túnel HTTPS Público:**
   * Expõe o Streamlit (`:8501`) via `cloudflared` (com fallback para `localhost.run`) ou `ngrok` e imprime a URL pública HTTPS (ex.: `https://...trycloudflare.com`) para abrir em qualquer navegador. *(Defina `EXPOR_SWAGGER_API = True` na célula de configuração se quiser expor também o `/docs` da API via `cloudflared`).*
   * **Importante:** mantenha a aba do Google Colab aberta enquanto estiver utilizando o sistema pelo link público.
7. **Seção 6 — Utilitários (Logs e Encerramento):**
   * Permite visualizar as últimas 40 linhas de `/tmp/sentinela_api.log` e `/tmp/sentinela_ui.log` para diagnóstico e encerrar túneis e serviços alterando `ENCERRAR_SERVICOS = True`.

> [!NOTE]
> O diretório `colab/` também contém o notebook [`colab/interface_service_model.ipynb`](./colab/interface_service_model.ipynb), voltado especificamente para subir o Worker de Embeddings (`:8010`) exposto via túnel para uso por uma API rodando localmente e validar os 3 especialistas da frente `P2`.

---

## Setup Local Rápido

1. Copie `.env.example` para `.env` e preencha as variáveis necessárias.
2. Sincronize o ambiente Python (`3.12`–`3.13`) com `uv`:
   ```bash
   uv sync
   ```
