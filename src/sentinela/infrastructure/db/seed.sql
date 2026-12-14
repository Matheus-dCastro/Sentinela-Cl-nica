-- Dados fictícios. Executar apenas em banco vazio.
-- Os CPFs são inventados, com dígitos verificadores corretos.

INSERT INTO pacientes (token, nome, cpf, data_nascimento, sexo, alergias_status) VALUES
    -- casos comuns
    ('PAC-0001', 'Ana Exemplo',       '10000791989', '1995-04-12', 'F', 'nega'),
    ('PAC-0002', 'Bruno Teste',       '10001583816', '1988-08-25', 'M', 'nega'),
    ('PAC-0003', 'Carla Modelo',      '10002375753', '2001-01-07', 'F', 'nega'),
    ('PAC-0004', 'Diego Amostra',     '10003167690', '1979-10-30', 'M', 'nega'),
    ('PAC-0005', 'Elisa Simulada',    '10003959520', '1969-06-15', 'F', 'nega'),
    ('PAC-0006', 'Fábio Demo',        '10004751400', '2014-03-02', 'M', 'nega'),
    -- casos complexos
    ('PAC-0007', 'Gabriela Fictícia', '10005543339', '1992-03-14', 'F', 'possui'),
    ('PAC-0008', 'Heitor Ensaio',     '10006335276', '1951-07-02', 'M', 'nega'),
    ('PAC-0009', 'Iara Protótipo',    '10007127103', '1998-11-23', 'F', 'nega'),
    ('PAC-0010', 'João Cenário',      '10007919042', '2020-05-09', 'M', 'possui'),
    ('PAC-0011', 'Kátia Genérica',    '10008710961', '1980-01-30', 'F', 'nao_informado'),
    ('PAC-0012', 'Lucas Simulado',    '10009502807', '1967-09-18', 'M', 'possui'),
    -- gestante com alergia e medicação que interage com anti-inflamatórios
    ('PAC-0013', 'Marina Exemplo',    '10010294619', '1996-02-20', 'F', 'possui');

INSERT INTO alergias (paciente_id, substancia, reacao, registrado_por)
SELECT p.id, v.substancia, v.reacao, 'enfermeiro'
FROM (VALUES
    ('PAC-0007', 'penicilina', 'urticária e falta de ar'),
    ('PAC-0010', 'dipirona', 'manchas na pele'),
    ('PAC-0012', 'anti-inflamatórios não esteroidais', 'broncoespasmo'),
    ('PAC-0013', 'penicilina', 'urticária')
) AS v (token, substancia, reacao)
JOIN pacientes p USING (token);

INSERT INTO comorbidades (paciente_id, descricao, registrado_por)
SELECT p.id, v.descricao, 'enfermeiro'
FROM (VALUES
    ('PAC-0005', 'hipotireoidismo'),
    ('PAC-0008', 'hipertensão arterial'),
    ('PAC-0008', 'diabetes tipo 2'),
    ('PAC-0008', 'insuficiência renal crônica'),
    ('PAC-0012', 'asma'),
    ('PAC-0013', 'trombose venosa profunda')
) AS v (token, descricao)
JOIN pacientes p USING (token);

INSERT INTO medicacoes_em_uso (paciente_id, nome, posologia, registrado_por)
SELECT p.id, v.nome, v.posologia, 'enfermeiro'
FROM (VALUES
    ('PAC-0005', 'levotiroxina', '50 mcg 1x/dia'),
    ('PAC-0008', 'losartana', '50 mg 12/12h'),
    ('PAC-0008', 'metformina', '850 mg 12/12h'),
    ('PAC-0008', 'varfarina', '5 mg 1x/dia'),
    ('PAC-0012', 'salbutamol', 'quando necessário'),
    ('PAC-0013', 'heparina', '5.000 UI 12/12h')
) AS v (token, nome, posologia)
JOIN pacientes p USING (token);

-- Atendimentos anteriores. PAC-0011 não tem histórico, de propósito.
INSERT INTO atendimentos (paciente_id, queixa_principal, gestante, cor, indicacoes_medicas, criado_em)
SELECT p.id, v.queixa, v.gestante, v.cor, v.indicacoes, v.criado_em::timestamptz
FROM (VALUES
    ('PAC-0001', 'resfriado',            FALSE, 'AZUL',    'repouso e hidratação',           '2026-06-02 10:00-03'),
    ('PAC-0002', 'entorse de tornozelo', FALSE, 'VERDE',   'gelo e imobilização',            '2026-07-19 16:40-03'),
    ('PAC-0003', 'dor de cabeça',        FALSE, 'VERDE',   'analgésico e retorno se piorar', '2026-09-08 11:15-03'),
    ('PAC-0004', 'corte pequeno na mão', FALSE, 'VERDE',   'limpeza e curativo',             '2026-10-01 08:30-03'),
    ('PAC-0008', 'pico hipertensivo',    FALSE, 'AMARELO', 'ajuste de medicação',            '2026-08-10 09:00-03'),
    ('PAC-0009', 'náusea e tontura',     TRUE,  'VERDE',   'hidratação; seguir pré-natal',   '2026-11-20 14:30-03'),
    ('PAC-0012', 'crise de asma',        FALSE, 'LARANJA', 'broncodilatador e observação',   '2026-05-04 22:15-03'),
    ('PAC-0013', 'consulta de pré-natal', TRUE, 'VERDE',   'seguir pré-natal',               '2026-12-01 09:00-03')
) AS v (token, queixa, gestante, cor, indicacoes, criado_em)
JOIN pacientes p USING (token);

-- Amoxicilina zerada e ceftriaxona abaixo do mínimo, para testar falta e substituição.
INSERT INTO medicamentos (principio_ativo, apresentacao, quantidade_estoque, estoque_minimo) VALUES
    ('dipirona',         'ampola 500 mg/mL',   120, 40),
    ('paracetamol',      'comprimido 500 mg',  300, 100),
    ('ibuprofeno',       'comprimido 600 mg',  150, 50),
    ('azitromicina',     'comprimido 500 mg',   80, 30),
    ('cefalexina',       'cápsula 500 mg',     140, 60),
    ('salbutamol',       'spray 100 mcg/dose',  25, 10),
    ('ondansetrona',     'ampola 2 mg/mL',      60, 20),
    ('omeprazol',        'cápsula 20 mg',      200, 50),
    ('loratadina',       'comprimido 10 mg',    90, 30),
    ('cloreto de sódio', 'bolsa 0,9% 500 mL',  180, 60),
    ('amoxicilina',      'cápsula 500 mg',       0, 60),
    ('ceftriaxona',      'frasco-ampola 1 g',   12, 30),
    ('ácido acetilsalicílico', 'comprimido 100 mg', 100, 40);

-- 30 dias de consumo, sempre com os mesmos valores.
INSERT INTO consumo_medicamentos (medicamento_id, data, faixa_etaria, quantidade)
SELECT m.id,
       CURRENT_DATE - d,
       f.faixa,
       (m.id + d + f.peso) % 4 + CASE f.faixa WHEN 'adulto' THEN 2 ELSE 0 END
FROM medicamentos m
CROSS JOIN generate_series(1, 30) AS d
CROSS JOIN (VALUES ('crianca', 0), ('adulto', 1), ('idoso', 2)) AS f (faixa, peso);
