-- Sentinela Clínica: tabelas relacionais da unidade de urgência.
-- Pode ser executado mais de uma vez.

-- ---------------------------------------------------------------------------
-- Validação de CPF
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION cpf_valido(cpf TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    soma INTEGER;
BEGIN
    IF cpf !~ '^[0-9]{11}$' OR cpf = repeat(left(cpf, 1), 11) THEN
        RETURN FALSE;
    END IF;
    FOR n IN 9..10 LOOP
        soma := 0;
        FOR i IN 1..n LOOP
            soma := soma + substr(cpf, i, 1)::INTEGER * (n + 2 - i);
        END LOOP;
        IF (soma * 10) % 11 % 10 <> substr(cpf, n + 1, 1)::INTEGER THEN
            RETURN FALSE;
        END IF;
    END LOOP;
    RETURN TRUE;
END;
$$;

-- ---------------------------------------------------------------------------
-- Paciente e histórico
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pacientes (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    token           TEXT NOT NULL UNIQUE,          -- ex.: PAC-0001 (usado pelas tools MCP)
    nome            TEXT NOT NULL,
    cpf             TEXT UNIQUE CHECK (cpf_valido(cpf)),  -- só dígitos; pode ficar vazio
    data_nascimento DATE,
    sexo            TEXT CHECK (sexo IN ('F', 'M')),
    -- Distingue "ninguém perguntou" de "paciente nega alergias".
    alergias_status TEXT NOT NULL DEFAULT 'nao_informado'
                    CHECK (alergias_status IN ('nao_informado', 'nega', 'possui')),
    criado_em       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS alergias (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    paciente_id    INTEGER NOT NULL REFERENCES pacientes (id) ON DELETE CASCADE,
    substancia     TEXT NOT NULL,
    reacao         TEXT NOT NULL DEFAULT '',
    registrado_por TEXT NOT NULL CHECK (registrado_por IN ('enfermeiro', 'medico')),
    registrado_em  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paciente_id, substancia)
);

CREATE TABLE IF NOT EXISTS comorbidades (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    paciente_id    INTEGER NOT NULL REFERENCES pacientes (id) ON DELETE CASCADE,
    descricao      TEXT NOT NULL,
    registrado_por TEXT NOT NULL CHECK (registrado_por IN ('enfermeiro', 'medico')),
    registrado_em  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paciente_id, descricao)
);

CREATE TABLE IF NOT EXISTS medicacoes_em_uso (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    paciente_id    INTEGER NOT NULL REFERENCES pacientes (id) ON DELETE CASCADE,
    nome           TEXT NOT NULL,
    posologia      TEXT NOT NULL DEFAULT '',
    registrado_por TEXT NOT NULL CHECK (registrado_por IN ('enfermeiro', 'medico')),
    registrado_em  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paciente_id, nome)
);

-- ---------------------------------------------------------------------------
-- Atendimento e fila
-- ---------------------------------------------------------------------------
-- Uma linha por passagem do paciente pela urgência.
CREATE TABLE IF NOT EXISTS atendimentos (
    id                 INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    paciente_id        INTEGER NOT NULL REFERENCES pacientes (id) ON DELETE CASCADE,
    queixa_principal   TEXT NOT NULL,
    sinais_vitais      JSONB NOT NULL DEFAULT '{}'::jsonb,
    gestante           BOOLEAN NOT NULL DEFAULT FALSE,
    observacoes        TEXT NOT NULL DEFAULT '',   -- enfermeiro
    cor                TEXT CHECK (cor IN ('VERMELHO', 'LARANJA', 'AMARELO', 'VERDE', 'AZUL')),
    indicacoes_medicas TEXT NOT NULL DEFAULT '',   -- médico
    criado_em          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- A fila só é definida na triagem e sempre com aprovação humana.
CREATE TABLE IF NOT EXISTS fila_atendimento (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    atendimento_id  INTEGER NOT NULL UNIQUE REFERENCES atendimentos (id) ON DELETE CASCADE,
    posicao         INTEGER NOT NULL CHECK (posicao >= 1),
    vulnerabilidade TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'aguardando'
                    CHECK (status IN ('aguardando', 'em_atendimento', 'finalizado')),
    aprovado_por    TEXT NOT NULL CHECK (btrim(aprovado_por) <> ''),
    entrada_em      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- Farmácia
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS medicamentos (
    id                 INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    principio_ativo    TEXT NOT NULL,
    apresentacao       TEXT NOT NULL,
    quantidade_estoque INTEGER NOT NULL DEFAULT 0 CHECK (quantidade_estoque >= 0),
    estoque_minimo     INTEGER NOT NULL DEFAULT 0 CHECK (estoque_minimo >= 0),
    UNIQUE (principio_ativo, apresentacao)
);

-- Base para a previsão de demanda por faixa etária.
CREATE TABLE IF NOT EXISTS consumo_medicamentos (
    medicamento_id INTEGER NOT NULL REFERENCES medicamentos (id) ON DELETE CASCADE,
    data           DATE NOT NULL,
    faixa_etaria   TEXT NOT NULL
                   CHECK (faixa_etaria IN ('crianca', 'adulto', 'idoso', 'nao_informada')),
    quantidade     INTEGER NOT NULL CHECK (quantidade >= 0),
    PRIMARY KEY (medicamento_id, data, faixa_etaria)
);

CREATE TABLE IF NOT EXISTS prescricoes (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    atendimento_id INTEGER NOT NULL REFERENCES atendimentos (id) ON DELETE CASCADE,
    -- Vazio quando o médico prescreve algo que a farmácia não cadastra.
    medicamento_id INTEGER REFERENCES medicamentos (id),
    descricao      TEXT NOT NULL,
    posologia      TEXT NOT NULL DEFAULT '',
    prescrito_por  TEXT NOT NULL CHECK (btrim(prescrito_por) <> ''),
    criado_em      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reservas_medicamentos (
    id               INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    prescricao_id    INTEGER NOT NULL REFERENCES prescricoes (id) ON DELETE CASCADE,
    -- Pode ser diferente do prescrito quando há substituição.
    medicamento_id   INTEGER NOT NULL REFERENCES medicamentos (id),
    quantidade       INTEGER NOT NULL CHECK (quantidade > 0),
    status           TEXT NOT NULL DEFAULT 'reservada'
                     CHECK (status IN ('reservada', 'administrada', 'cancelada')),
    aprovado_por     TEXT NOT NULL CHECK (btrim(aprovado_por) <> ''),
    criado_em        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    administrada_por TEXT CHECK (btrim(administrada_por) <> ''),
    administrada_em  TIMESTAMPTZ,
    CHECK (status <> 'administrada'
           OR (administrada_por IS NOT NULL AND administrada_em IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_atendimentos_paciente
    ON atendimentos (paciente_id, criado_em DESC);
CREATE INDEX IF NOT EXISTS idx_fila_aguardando
    ON fila_atendimento (posicao) WHERE status = 'aguardando';

-- Disponível = estoque físico menos o que está reservado.
CREATE OR REPLACE VIEW estoque_disponivel AS
SELECT m.id AS medicamento_id,
       m.principio_ativo,
       m.apresentacao,
       m.quantidade_estoque,
       m.estoque_minimo,
       (m.quantidade_estoque - COALESCE(SUM(r.quantidade), 0))::INTEGER AS disponivel
FROM medicamentos m
LEFT JOIN reservas_medicamentos r
       ON r.medicamento_id = m.id AND r.status = 'reservada'
GROUP BY m.id;

-- ---------------------------------------------------------------------------
-- Reserva, administração e cancelamento
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION reservar_medicamento(
    p_prescricao_id INTEGER,
    p_medicamento_id INTEGER,
    p_quantidade INTEGER,
    p_aprovado_por TEXT
) RETURNS INTEGER LANGUAGE plpgsql AS $$
DECLARE
    v_disponivel INTEGER;
    v_reserva_id INTEGER;
BEGIN
    -- Trava o medicamento para duas reservas não usarem a mesma unidade.
    PERFORM 1 FROM medicamentos WHERE id = p_medicamento_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Medicamento % não existe', p_medicamento_id;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM prescricoes WHERE id = p_prescricao_id) THEN
        RAISE EXCEPTION 'Prescrição % não existe', p_prescricao_id;
    END IF;

    SELECT disponivel INTO v_disponivel
    FROM estoque_disponivel WHERE medicamento_id = p_medicamento_id;
    IF p_quantidade > v_disponivel THEN
        RAISE EXCEPTION 'Estoque insuficiente: disponível %, pedido %',
            v_disponivel, p_quantidade;
    END IF;

    INSERT INTO reservas_medicamentos (prescricao_id, medicamento_id, quantidade, aprovado_por)
    VALUES (p_prescricao_id, p_medicamento_id, p_quantidade, p_aprovado_por)
    RETURNING id INTO v_reserva_id;
    RETURN v_reserva_id;
END;
$$;

-- O enfermeiro confirma que o paciente tomou: só aqui o estoque diminui.
CREATE OR REPLACE FUNCTION confirmar_administracao(
    p_reserva_id INTEGER,
    p_enfermeiro TEXT
) RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    v_reserva reservas_medicamentos%ROWTYPE;
    v_nascimento DATE;
    v_faixa TEXT;
BEGIN
    IF p_enfermeiro IS NULL OR btrim(p_enfermeiro) = '' THEN
        RAISE EXCEPTION 'Informe o enfermeiro que confirmou';
    END IF;

    SELECT * INTO v_reserva
    FROM reservas_medicamentos WHERE id = p_reserva_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Reserva % não existe', p_reserva_id;
    END IF;
    IF v_reserva.status <> 'reservada' THEN
        RAISE EXCEPTION 'Reserva % já foi encerrada', p_reserva_id;
    END IF;

    SELECT p.data_nascimento INTO v_nascimento
    FROM prescricoes pr
    JOIN atendimentos a ON a.id = pr.atendimento_id
    JOIN pacientes p ON p.id = a.paciente_id
    WHERE pr.id = v_reserva.prescricao_id;

    v_faixa := CASE
        WHEN v_nascimento IS NULL THEN 'nao_informada'
        WHEN date_part('year', age(v_nascimento)) < 14 THEN 'crianca'
        WHEN date_part('year', age(v_nascimento)) >= 60 THEN 'idoso'
        ELSE 'adulto'
    END;

    UPDATE reservas_medicamentos
    SET status = 'administrada', administrada_por = p_enfermeiro, administrada_em = NOW()
    WHERE id = p_reserva_id;

    UPDATE medicamentos
    SET quantidade_estoque = quantidade_estoque - v_reserva.quantidade
    WHERE id = v_reserva.medicamento_id;

    INSERT INTO consumo_medicamentos (medicamento_id, data, faixa_etaria, quantidade)
    VALUES (v_reserva.medicamento_id, CURRENT_DATE, v_faixa, v_reserva.quantidade)
    ON CONFLICT (medicamento_id, data, faixa_etaria)
    DO UPDATE SET quantidade = consumo_medicamentos.quantidade + EXCLUDED.quantidade;
END;
$$;

-- Paciente não tomou: a quantidade volta a ficar disponível.
CREATE OR REPLACE FUNCTION cancelar_reserva(p_reserva_id INTEGER)
RETURNS VOID LANGUAGE plpgsql AS $$
BEGIN
    UPDATE reservas_medicamentos SET status = 'cancelada'
    WHERE id = p_reserva_id AND status = 'reservada';
    IF NOT FOUND THEN
        IF EXISTS (SELECT 1 FROM reservas_medicamentos WHERE id = p_reserva_id) THEN
            RAISE EXCEPTION 'Reserva % já foi encerrada', p_reserva_id;
        END IF;
        RAISE EXCEPTION 'Reserva % não existe', p_reserva_id;
    END IF;
END;
$$;
