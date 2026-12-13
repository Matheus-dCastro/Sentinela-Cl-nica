# Sentinela Clínica

Sistema multiagente (**LangGraph + MCP + RAG**) para triagem clínica, segurança do paciente, gestão de farmácia e apoio ao atendimento em urgência (pronto-socorro e UPA). Analisa a triagem preenchida pelo enfermeiro, registra a prescrição do médico, aplica o Protocolo de Manchester e Bulário/Diretrizes via RAG (`PostgreSQL + pgvector` + `BAAI/bge-m3` no Colab), alerta alergias do histórico do paciente, verifica o estoque de medicamentos e sugere priorização de fila com **Human-in-the-Loop (HITL)** e proteção de dados (LGPD).

## Documentação

* [Proposta do Projeto](./PROPOSTA.md)
* [Divisão de Tarefas (`P1`–`P4`)](./DIVISAO.md)

---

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

## Setup Local Rápido

1. Copie `.env.example` para `.env` e preencha as variáveis necessárias.
2. Sincronize o ambiente Python (`3.13`) com `uv`:
   ```bash
   uv sync
   ```
