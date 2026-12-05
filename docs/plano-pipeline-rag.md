# Plano de Implementação — Pipeline Completo de RAG Clínico (`src/rag/`)

## 1. Objetivo da Task e Contexto Arquitetural

Esta etapa implementa o **Passo 2 do [PLANO_P2.md](../PLANO_P2.md)**: transformar os 7 arquivos Markdown normalizados em `data/normas/` em um pipeline completo de recuperação semântica (RAG) sob `src/rag/`, validado por testes automatizados em `tests/test_rag_and_vision.py`.

Na arquitetura descrita em [PROPOSTA.md](../PROPOSTA.md) e [DIVISAO.md](../DIVISAO.md), o módulo `src/rag/` atua como a camada de **conhecimento clínico verificável** consumida por dois especialistas (e pelos 3 grafos do LangGraph construídos por P3):

1. **Agente de Triagem & Visão:** consulta exclusivamente a coleção do **Protocolo de Manchester** (`buscar_protocolo_manchester`) para classificar a cor/prioridade (Vermelho, Laranja, Amarelo, Verde, Azul) a partir dos sintomas extraídos da ficha e do laudo/receita.
2. **Agente de Histórico & Segurança Clínica:** consulta exclusivamente a coleção de **Bulário e Diretrizes** (`buscar_diretrizes_bulario`) para cruzar medicações citadas e histórico do paciente (via MCP de P1) contra interações medicamentosas, alergias/reações cruzadas e contraindicações por grupo de risco.

---

## 2. Diagnóstico do Estado Atual (Mapa do Repositório e Referências Consultadas)

### O que já existe no repositório
- **Documentação do projeto:** [README.md](../README.md), [PROPOSTA.md](../PROPOSTA.md), [DIVISAO.md](../DIVISAO.md) e [PLANO_P2.md](../PLANO_P2.md), além de [.gitignore](../.gitignore) (padrão Python) e `docs/` contendo os PDFs-fonte brutos.
- **Base normativa limpa em `data/normas/` (5.031 linhas, ~426,8 KB de texto total):**
  - **Coleção `manchester` (3 arquivos, 2.225 linhas, ~101,5 KB):**
    - `data/normas/manchester/diretrizes.md` (42 linhas, 2.612 chars, linha máxima 296 chars) — regras gerais do método GBCR e tabela oficial de 5 prioridades/tempos.
    - `data/normas/manchester/Classificador_de_cores.md` (1.750 linhas, 79.746 chars, linha máxima 469 chars) — fluxograma geral em 5 passos, 29 fluxogramas `[Adulto]`, 19 fluxogramas `[Pediatria]` e Anexos I–VII em tabelas.
    - `data/normas/manchester/obstetricia.md` (433 linhas, 19.195 chars, linha máxima 310 chars) — tempos-alvo próprios (Laranja 15 min, Amarelo 30 min), perda sanguínea, sinais vitais gestacionais e 12 fluxogramas `[Obstetrícia]`.
  - **Coleção `bulario_diretrizes` (4 arquivos, 2.806 linhas, ~325,2 KB):**
    - `data/normas/bulario_diretrizes/01_interacoes_medicamentosas.md` (437 linhas, 79.447 chars, linha máxima 671 chars) — mecanismos FTN + tabela com 325 pares de interações agrupados por letra inicial.
    - `data/normas/bulario_diretrizes/02_alergias_e_reacoes_cruzadas.md` (117 linhas, 13.433 chars, linha máxima 342 chars) — estratificação de risco em betalactâmicos, matriz de reatividade cruzada (14 fármacos), protocolo HC-UFMG e alertas de AINEs/dipirona/sulfas/anafilaxia.
    - `data/normas/bulario_diretrizes/03_contraindicacoes_grupos_risco.md` (687 linhas, 92.953 chars, linha máxima 939 chars) — cuidados em crianças/idosos + tabelas dos Apêndices A–D (189 Gravidez, 118 Lactação, 164 Hepatopatias, 156 Nefropatias).
    - `data/normas/bulario_diretrizes/04_monografias_e_antimicrobianos_ubs_upa.md` (1.565 linhas, 139.398 chars, linha máxima 692 chars) — 29 antimicrobianos Campinas 2024 + alternativas em alérgicos/gestantes + 33 monografias essenciais FTN 2010.

### Lacunas e Riscos Identificados
1. **Ausência de estrutura de código e manifesto de dependências:** ainda não existem `pyproject.toml` (ou `requirements.txt`), `.env.example`, `src/` ou `tests/`.
2. **Versão do Python local (risco de build):** o `pyenv` local está apontando para **Python 3.14.5** (com **Python 3.13.13** também disponível). Bibliotecas nativas usadas por vector stores (`chromadb`, `onnxruntime`, `faiss-cpu`, `pydantic-core`) frequentemente ainda não publicam *wheels* pré-compilados estáveis para Python 3.14. Recomenda-se fixar **Python 3.12 ou 3.13** em `.python-version` / `pyproject.toml` com `.venv` isolada antes de instalar as dependências.
3. **Tabelas extensas vs. limite de tokens de embedding:** na documentação oficial consultada (`gemini-api-docs`), o modelo **`gemini-embedding-001`** possui **limite de entrada de 2.048 tokens** e suporta dimensões de saída flexíveis (128 a 3072; recomendadas 768, 1536 ou 3072). Seções como a tabela de Gravidez (189 linhas seguidas) ou Interações da Varfarina ultrapassam facilmente 2.048 tokens se não houver um divisor secundário após o divisor de cabeçalhos Markdown.
4. **Risco de perda de cabeçalho de tabela e contexto de escopo:** se uma tabela longa for quebrada em múltiplos chunks, os chunks do meio perdem o cabeçalho das colunas (`| Fármaco | Conduta |` ou `| Medicamento | Interage com | ...`) e o título da seção (`### [Adulto] DOR TORÁCICA` vs. `### [Pediatria] ...`). O pipeline precisa injetar prefixo contextual e cabeçalho de tabela em cada sub-chunk gerado.
5. **Incompatibilidade entre modelos de embedding:** conforme documentação do Gemini API, os espaços vetoriais de `gemini-embedding-001` e `gemini-embedding-2` são incompatíveis; além disso, `gemini-embedding-001` requer normalização manual caso `output_dimensionality` seja reduzida abaixo de 3072 (portanto, manter padrão 3072 ou normalizar explicitamente).

### Bibliotecas e Contratos Verificados (via `context7` e `gemini-api-docs`)
- **Splitting Markdown:** `MarkdownHeaderTextSplitter` seguido de `RecursiveCharacterTextSplitter` do pacote `langchain-text-splitters`.
- **Embeddings Gemini:** `GoogleGenerativeAIEmbeddings` do pacote `langchain-google-genai`, utilizando `model="models/gemini-embedding-001"` e variável de ambiente `GOOGLE_API_KEY` (com suporte a `task_type` para `RETRIEVAL_DOCUMENT` e `RETRIEVAL_QUERY` no modelo `gemini-embedding-001`).
- **Vector Store local:** `Chroma` do pacote `langchain-chroma`, com `collection_name`, `embedding_function`, `persist_directory` opcional e filtro por dicionário de metadados em `similarity_search(..., k=..., filter=...)`.

---

## 3. Decisões de Design, Contratos e Fronteiras

### 3.1 Escolha do Vector Store e Isolamento de Coleções
- **Escolha recomendada:** **Chroma (`langchain-chroma`)** persistido localmente em `data/vectorstore/` (diretório que deve ser adicionado ao `.gitignore`).
  - *Por quê:* é embutido (zero infraestrutura externa na Fase 1, diferente de `pgvector`), suporta nativamente múltiplas coleções isoladas no mesmo diretório persistido e aceita filtros exatos por metadados no método `similarity_search`.
- **Duas coleções separadas obrigatórias:**
  - `sentinela_manchester`: indexa exclusivamente os `.md` de `data/normas/manchester/`.
  - `sentinela_bulario_diretrizes`: indexa exclusivamente os `.md` de `data/normas/bulario_diretrizes/`.
  - *Invariante:* uma consulta de triagem Manchester nunca deve retornar bulas de medicamentos, e uma checagem de interação medicamentosa nunca deve retornar fluxogramas de Manchester.

### 3.2 Estratégia de Chunking em 2 Estágios com Enriquecimento de Contexto
1. **Estágio 1 — Split semântico por hierarquia Markdown (`MarkdownHeaderTextSplitter`):**
   - Capturar os níveis `#` (`h1`), `##` (`h2`), `###` (`h3`) e `####` (`h4`) com `strip_headers=False` (ou reinjetando-os como prefixo no conteúdo), garantindo que cada queixa (`### [Adulto] DOR TORÁCICA` + `#### LARANJA`) e cada fármaco/seção (`### Dipirona sódica` + `#### Contraindicações`) nasça com sua árvore hierárquica nos metadados.
2. **Estágio 2 — Divisão consciente de tamanho e tabelas (`RecursiveCharacterTextSplitter`):**
   - Aplicado sobre os documentos vindos do Estágio 1 para respeitar o teto de 2.048 tokens do `gemini-embedding-001`.
   - Parâmetros recomendados: **`chunk_size` entre 1.200 e 1.400 caracteres** e **`chunk_overlap` entre 150 e 200 caracteres**, priorizando quebra por quebra dupla de linha e quebra de linha simples (`\n`) antes de espaços, para **nunca partir uma linha de tabela Markdown ao meio** (lembrando que a maior linha da base atual tem 939 caracteres).
   - **Regra especial para tabelas quebradas:** se um documento contém uma tabela Markdown (`| ... |`) e gera mais de um sub-chunk, cada sub-chunk subsequente deve receber automaticamente a linha de cabeçalho da tabela (`| col1 | col2 |` + separador `| :--- | :--- |`) no topo, evitando que linhas soltas percam o significado das colunas.
3. **Prefixo Contextual Obrigatório no Texto Indexado:**
   - Antes de gerar o embedding, o texto do chunk deve iniciar com uma linha compacta de contexto derivada dos metadados (ex.: coleção, escopo/tema e caminho `h1 > h2 > h3 > h4`). Isso melhora drasticamente a similaridade vetorial quando a consulta traz termos como *"gestante dor abdominal"* ou *"alergia amoxicilina cefalexina"*.

### 3.3 Taxonomia de Metadados por Chunk
Todo chunk armazenado deve carregar, no mínimo, os seguintes metadados planos (strings/inteiros simples aceitos pelo Chroma):
- `colecao`: `"manchester"` ou `"bulario_diretrizes"`
- `arquivo`: nome do arquivo `.md` (ex.: `"obstetricia.md"`, `"01_interacoes_medicamentosas.md"`)
- `escopo` *(para coleção `manchester`)*: inferido do arquivo e dos cabeçalhos `h2`/`h3` — valores possíveis: `"adulto"`, `"pediatria"`, `"obstetricia"`, `"geral"`.
- `tema` *(para coleção `bulario_diretrizes`)*: inferido do arquivo — valores possíveis: `"interacoes"`, `"alergias_reacoes_cruzadas"`, `"contraindicacoes_grupos_risco"`, `"monografias_antimicrobianos"`.
- `h1`, `h2`, `h3`, `h4`: strings (usar string vazia `""` quando ausente para manter consistência de filtro).
- `chunk_index`: índice inteiro sequencial do chunk dentro do arquivo.

### 3.4 Contratos Públicos de Consulta e Invariantes
- **Modelo de Retorno Estruturado (`TrechoNormativo` em Pydantic):**
  - Campos mínimos: `conteudo` (`str`), `colecao` (`str`), `arquivo` (`str`), `escopo_ou_tema` (`str`), `secao` (`str` — caminho dos headers), `score` (`float | None`).
- **Contrato 1 — `buscar_protocolo_manchester`:**
  - *Entradas:* `consulta` (`str`, obrigatória e não vazia após `strip()`), `escopo` (`Literal["adulto", "pediatria", "obstetricia", "geral"] | None = None`), `k` (`int = 5`, validado `>= 1`), `incluir_geral` (`bool = True` — quando `escopo` for `"adulto"`, `"pediatria"` ou `"obstetricia"`, permitir ou combinar regras gerais se necessário, ou filtrar exatamente conforme parâmetro).
  - *Saída:* lista de `TrechoNormativo` ordenada por relevância, além de função auxiliar de formatação (`formatar_contexto_rag(trechos)`) que serializa os trechos com citação de fonte/seção para o prompt do LLM.
- **Contrato 2 — `buscar_diretrizes_bulario`:**
  - *Entradas:* `consulta` (`str`, obrigatória e não vazia após `strip()`), `tema` (`Literal["interacoes", "alergias_reacoes_cruzadas", "contraindicacoes_grupos_risco", "monografias_antimicrobianos"] | None = None`), `k` (`int = 5`, validado `>= 1`).
  - *Saída:* lista de `TrechoNormativo` ordenada por relevância.
- **Injeção de Dependência e Ciclo de Vida:**
  - Nenhuma função pública deve instanciar o cliente Gemini no momento da importação do módulo (*import-time side effects* proibidos).
  - As classes/funções devem aceitar um provedor de embeddings (`Embeddings` do `langchain_core`) e um diretório de persistência (ou cliente em memória) por parâmetro ou fábrica de configuração, garantindo testes 100% determinísticos e offline.
- **Idempotência na Ingestão:**
  - Cada chunk deve receber um `id` determinístico baseado em hash SHA-256 de `(colecao, arquivo, secao, chunk_index, conteudo[:64])` (ou usar limpeza explícita de coleção quando `recriar=True`). Reexecutar o script de ingestão sem alterar os `.md` não pode duplicar documentos no Chroma.

### 3.5 Política de Erros, Timeouts e Limites
- **Entrada inválida:** se `consulta` vier vazia/somente espaços ou `k <= 0`, lançar `ValueError` imediatamente antes de chamar embeddings ou vector store.
- **Diretório ou arquivos ausentes:** se `data/normas/manchester/` ou `data/normas/bulario_diretrizes/` não existir ou não tiver `.md`, lançar `FileNotFoundError` com caminho explícito.
- **Coleção ainda não indexada:** se a busca for chamada em uma coleção vazia (`count() == 0`), lançar exceção explícita de domínio (ex.: `IndiceRagNaoInicializadoError`) orientando a executar a ingestão, em vez de retornar lista vazia silenciosa que enganaria o agente clínico.
- **Falha de API / Rate Limit de Embeddings (`GOOGLE_API_KEY` ausente ou `429`/`5xx`):** validar presença da chave na inicialização do provedor real (lançando `EnvironmentError` clara), aplicar *batching* controlado na ingestão (ex.: lotes de 50–100 chunks com pequena pausa ou *retry* com *backoff* exponencial em erros transitórios) para não estourar cota de embeddings em uma única chamada com ~400+ chunks.

### 3.6 Fronteiras com Outras Camadas (`P1`, `P2`, `P3`)
- `src/rag/` **não** conhece prompts de agentes, regras de MCP (`P1`), schemas de estado do LangGraph (`P3`) nem lógica de VLM/OCR.
- `src/rag/` expõe apenas carregamento/indexação e os retrievers tipados que serão importados posteriormente pelos especialistas em `src/agents/specialists/` e pelos testes.

---

## 4. Roteiro Detalhado de Implementação (Checklist Passo a Passo)

### Passo 1 — Configurar Ambiente Python e Dependências do Projeto
- **Arquivos a criar/atualizar:**
  - `.python-version` (opcional, fixando `3.13.13` para compatibilidade de wheels nativos);
  - `pyproject.toml` (na raiz do repositório) e `.env.example` (contendo `GOOGLE_API_KEY=` e caminhos padrão opcionais);
  - `.gitignore` (adicionar `.env`, `.venv/`, `data/vectorstore/` e bancos locais `*.sqlite*` se ainda não cobertos).
- **O que configurar:**
  - Declarar dependências principais: `langchain-core`, `langchain-text-splitters`, `langchain-chroma`, `langchain-google-genai`, `pydantic`, `pydantic-settings` (ou `python-dotenv`);
  - Declarar dependências de desenvolvimento/teste: `pytest` (e opcionalmente `ruff` para lint).
  - Criar a `.venv` com Python 3.13 e instalar em modo editável.
- **Por que:** garante reprodutibilidade entre `P1`, `P2`, `P3` e `P4` e evita conflitos de compilação de C++ no Python 3.14.

### Passo 2 — Definir Contratos de Dados e Configurações do RAG
- **Arquivos a criar:**
  - `src/rag/__init__.py`
  - `src/rag/config.py`
  - `src/rag/schemas.py`
- **Alterações esperadas:**
  - Em `src/rag/config.py`: criar classe de configuração (ex.: `RagSettings` baseada em `BaseSettings` ou `dataclass`) definindo caminhos de `data/normas/manchester`, `data/normas/bulario_diretrizes`, diretório padrão de persistência `data/vectorstore`, nomes das coleções (`sentinela_manchester` e `sentinela_bulario_diretrizes`), modelo de embedding (`models/gemini-embedding-001`), `chunk_size` (ex.: `1300`) e `chunk_overlap` (ex.: `180`).
  - Em `src/rag/schemas.py`: definir o modelo Pydantic `TrechoNormativo`, tipos literais `ColecaoRag`, `EscopoManchester` e `TemaBulario`, além da exceção explícita `IndiceRagNaoInicializadoError`.
- **Casos de borda:** caminhos relativos devem ser resolvidos a partir da raiz do projeto (`Path(__file__).resolve()...`) para funcionar tanto rodando `pytest` na raiz quanto via FastAPI/Docker depois.

### Passo 3 — Implementar Carregamento, Split Hierárquico e Enriquecimento de Tabelas
- **Arquivo a criar:** `src/rag/chunking.py`
- **Alterações esperadas:**
  - Implementar função de descoberta e leitura dos `.md` (`carregar_documentos_normativos(diretorio, colecao)`), validando existência da pasta e presença de arquivos `.md`.
  - Implementar função de inferência de metadados (`escopo` para Manchester a partir do nome do arquivo e do prefixo `[Adulto]`/`[Pediatria]`/`[Obstetrícia]` no `h3`; `tema` para Bulário a partir do arquivo).
  - Implementar o pipeline de 2 estágios (`MarkdownHeaderTextSplitter` para `#`, `##`, `###`, `####` -> `RecursiveCharacterTextSplitter` com separadores preservando linhas `\n`).
  - Implementar helper dedicado de **preservação de cabeçalho de tabela Markdown** quando uma seção tabular for fatiada em múltiplos chunks, além de injetar o prefixo contextual de escopo/seção e gerar o `id` determinístico (SHA-256) de cada chunk.
- **Casos de borda:**
  - Seções muito pequenas (ex.: `diretrizes.md` ou cabeçalhos vazios sem corpo) não devem gerar chunks vazios;
  - Linhas de tabela extensas (até ~940 chars em `03_contraindicacoes_grupos_risco.md`) não devem ser quebradas no meio da linha;
  - Normalizar quebras `\r\n` -> `\n` na leitura.

### Passo 4 — Implementar Fábrica de Embeddings e Gerenciador de Vector Store
- **Arquivo a criar:** `src/rag/vectorstore.py`
- **Alterações esperadas:**
  - Criar fábrica de embeddings `criar_modelo_embeddings(settings)` retornando `GoogleGenerativeAIEmbeddings(model=...)`, validando `GOOGLE_API_KEY` apenas quando chamada (nunca no import).
  - Criar função ou classe gerenciadora (ex.: `obter_vectorstore(colecao, embedding_function, persist_directory=...)`) retornando instância `Chroma` configurada.
  - Implementar `indexar_colecao(...)` com suporte a `recriar: bool = False`, envio em lotes (*batching*) com tratamento/retentativa para limites de taxa, e geração de IDs determinísticos para evitar duplicidade.
- **Por que:** centralizar o acesso ao Chroma e ao provedor de embeddings permite trocar para testes com embeddings falsos (`FakeEmbeddings` / mock determinístico) ou outro backend (ex.: `pgvector` no futuro) sem alterar o código de ingestão nem os retrievers.

### Passo 5 — Implementar Pipeline CLI de Ingestão (`ingest.py`) e Consultas (`retriever.py`)
- **Arquivos a criar:**
  - `src/rag/ingest.py`
  - `src/rag/retriever.py`
- **Alterações esperadas:**
  - Em `src/rag/ingest.py`: orquestrar a ingestão das duas coleções (`manchester` e `bulario_diretrizes`), retornando estatísticas auditáveis (arquivos lidos, total de chunks por coleção/escopo) e permitindo execução direta via módulo de linha de comando (`python -m src.rag.ingest --recriar`).
  - Em `src/rag/retriever.py`: implementar:
    - `buscar_protocolo_manchester(consulta, escopo=None, k=5, incluir_geral=True, vectorstore=None)` — aplica filtro de metadados quando `escopo` é especificado (cuidando da sintaxe `$in` ou filtro composto do Chroma quando `incluir_geral=True`, ex.: buscar `escopo` em `[escopo, "geral"]`), valida coleção não vazia, converte resultados para `list[TrechoNormativo]`.
    - `buscar_diretrizes_bulario(consulta, tema=None, k=5, vectorstore=None)` — aplica filtro opcional por `tema`, valida coleção não vazia e converte resultados para `list[TrechoNormativo]`.
    - `formatar_contexto_rag(trechos)` — formata os trechos em texto limpo com numeração, fonte e seção para ser injetado diretamente nos prompts dos especialistas clínicos.
- **Casos de borda:**
  - Quando `consulta` contém nomes exatos de fármacos (ex.: `"Varfarina"`, `"Dipirona"`) ou queixas curtas, garantir que o filtro e o `k` tragam a seção relevante sem retornar chunks duplicados.
  - Validar comportamento de `similarity_search_with_relevance_scores` vs. `similarity_search_with_score` no Chroma (lembrando que distância L2/cosseno no Chroma varia conforme métrica e embeddings falsos em teste podem gerar scores fora de `[0, 1]`).
- **Exportação:** atualizar `src/rag/__init__.py` expondo a API pública (`buscar_protocolo_manchester`, `buscar_diretrizes_bulario`, `formatar_contexto_rag`, `TrechoNormativo`, `executar_ingestao`).

---

## 5. Estratégia de Testes e Critérios de Pronto

### Arquitetura de Testes (`tests/test_rag_and_vision.py`)
Para seguir boas práticas de isolamento e velocidade, a suíte deve ser dividida em **dois níveis** no mesmo arquivo (com *marker* opcional para integração):

1. **Testes Unitários Determinísticos (Offline, sem `GOOGLE_API_KEY`, obrigatórios no CI):**
   - Utilizar uma função/classe de *embedding* determinística baseada em contagem/hashing de termos (estilo BoW/hashing n-gram em memória) ou `FakeEmbeddings` compatível com a interface `Embeddings` do `langchain_core`, aliada a um `Chroma` persistido em diretório temporário (`tmp_path` do `pytest`).
   - **Por que hashing lexical determinístico nos testes unitários?** Diferente de vetores aleatórios puros, um embedder fake determinístico baseado em tokens/n-gramas testa de verdade se o *chunking*, os metadados e os filtros do Chroma estão preservando os termos clínicos e recuperando os arquivos reais corretos — sem depender de internet nem gastar cota da API!

2. **Testes de Integração Opcionais (Online com Gemini API real):**
   - Marcados com `@pytest.mark.integration` (pulados automaticamente se `GOOGLE_API_KEY` não estiver configurada no ambiente), validando ponta a ponta com `gemini-embedding-001` sobre os 7 arquivos reais.

### Lista Exaustiva de Cenários a Cobrir em `tests/test_rag_and_vision.py`
- **Carregamento e Chunking (`chunking.py`):**
  1. Todos os 7 arquivos em `data/normas/` são carregados sem erro e com texto não vazio.
  2. Nenhum chunk gerado ultrapassa o tamanho máximo configurado + margem de prefixo contextual (garantindo segurança abaixo de 2.048 tokens).
  3. Chunks de `Classificador_de_cores.md` carregam corretamente `escopo="adulto"`, `escopo="pediatria"` ou `escopo="geral"` conforme a seção.
  4. Chunks de `obstetricia.md` carregam `escopo="obstetricia"`.
  5. Sub-chunks de tabelas divididas em `01_interacoes_medicamentosas.md` e `03_contraindicacoes_grupos_risco.md` preservam o cabeçalho de colunas Markdown (`| ... |`) e não partem nenhuma linha de tabela no meio.
  6. IDs gerados para os chunks são determinísticos (duas execuções geram os mesmos IDs).
- **Ingestão e Idempotência (`ingest.py` / `vectorstore.py`):**
  7. Rodar a ingestão duas vezes seguidas no mesmo diretório temporário **não** duplica a quantidade de documentos nas coleções.
  8. Diretório inexistente ou vazio lança `FileNotFoundError`.
- **Recuperação e Filtros (`retriever.py`):**
  9. `buscar_protocolo_manchester("dor precordial em aperto irradiando para braço esquerdo", escopo="adulto")` retorna trecho de `Classificador_de_cores.md` contendo `[Adulto] DOR TORÁCICA` e critérios `LARANJA`/`VERMELHO`.
  10. `buscar_protocolo_manchester("gestante PA 160/110 dor de cabeça alterações visuais", escopo="obstetricia")` retorna apenas trechos obstétricos (e gerais se `incluir_geral=True`), trazendo `obstetricia.md` com prioridade Laranja e tempo-alvo de 15 minutos.
  11. `buscar_protocolo_manchester("criança febre >= 39 convulsão", escopo="pediatria")` retorna trechos pediátricos sem misturar `bulario_diretrizes`.
  12. `buscar_diretrizes_bulario("paciente alérgico à amoxicilina pode tomar cefalexina", tema="alergias_reacoes_cruzadas")` recupera a matriz de reatividade cruzada em `02_alergias_e_reacoes_cruzadas.md` indicando risco cruzado entre amoxicilina e cefalexina.
  13. `buscar_diretrizes_bulario("uso concomitante de dipirona e losartana risco renal", tema="interacoes")` recupera a linha da tabela correspondente em `01_interacoes_medicamentosas.md`.
  14. `buscar_diretrizes_bulario("varfarina gestante contraindicação", tema="contraindicacoes_grupos_risco")` recupera o alerta de contraindicação em gravidez (`03_contraindicacoes_grupos_risco.md`).
  15. Isolamento entre coleções: consulta sobre medicamento em `buscar_protocolo_manchester` não retorna chunks de `bulario_diretrizes` e vice-versa.
- **Erros e Bordas:**
  16. Consulta vazia (`""` ou `"   "`) ou `k <= 0` levanta `ValueError`.
  17. Consultar coleção vazia sem ingestão prévia levanta `IndiceRagNaoInicializadoError`.

### Comandos de Verificação (Terminal)
Após implementar os arquivos previstos no roteiro, execute no terminal (com a `.venv` ativada):
- **Rodar ingestão real (com `GOOGLE_API_KEY` no `.env`):** `python -m src.rag.ingest --recriar`
- **Rodar suíte unitária offline:** `pytest tests/test_rag_and_vision.py -v -m "not integration"`
- **Rodar suíte completa incluindo integração real (quando houver chave):** `pytest tests/test_rag_and_vision.py -v`
- **Checar estilo/lint (se `ruff` instalado):** `ruff check src/rag tests/test_rag_and_vision.py`

### Critérios de Pronto
- Todos os módulos em `src/rag/` criados conforme os contratos da Seção 3, sem código de agente ou segredos *hardcoded*.
- Ingestão completa dos 7 arquivos `.md` de `data/normas/` executando de forma idempotente em `data/vectorstore/`.
- Todos os testes unitários em `tests/test_rag_and_vision.py` passando de forma determinística (e ao menos uma rodada de validação real com `gemini-embedding-001` confirmando recuperação precisa nas duas coleções).
