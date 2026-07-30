# Relatório de Estudo de Projeção de Crescimento do Banco de Dados

## Integrantes
- Diogo Leal
- José Roberto
- Tiago Campos

## 1. Descrição do Problema
Avaliar o crescimento das bases de dados institucionais do Ministério Público do Estado de Goiás (MP-GO), compreendendo a tendência temporal de ocupação de armazenamento e projetando a necessidade de capacidade para os próximos anos.

---

## 2. Caracterização da Base de Dados
O processo de coleta de métricas de armazenamento era realizado via scripts *cron* até março de 2026, sem nível de detalhamento por tabelas e contemplando apenas o ambiente Postgres. A partir de então, o processo foi remodelado e integrado via pipelines do Apache Airflow, permitindo granularidade no nível de tabela, schemas, índices e arquivos TOAST, além da inclusão do ambiente Oracle.

A série histórica acumulada possui registros contínuos desde **16/06/2009** para os dados do Postgres.

---

## 3. Processo de Preparação dos Dados (Análise Exploratória)
O foco principal foi estruturar os dados históricos, identificar inconsistências temporais e tratar hiatos de coleta.

### 3.1. Carga dos Dados Históricos
Foi realizada a migração e carga da série histórica para a nova estrutura consolidada. O processo de ETL foi desenvolvido no Apache Hop, processando mais de 23 milhões de registros:

![ETL Hop Carga Histórica](etl_hop_carga_historica.png)

Após o carregamento inicial, foi montado um painel no QlikSense para análise exploratória visual da série histórica:

![Série Histórica Inicial](serie_historica_antes.png)

Durante a análise exploratória, observou-se a presença de hiatos temporais e datas duplicadas/incompletas na série histórica do Postgres.

### 3.2. Limpeza e Tratamento dos Dados
Os hiatos temporais foram preenchidos utilizando a média ponderada dos pontos de dados válidos adjacentes. Como a granularidade da base é por tabela, o tratamento precisou ser aplicado tabela a tabela para manter a integridade dos agregados.

**Exemplo de Correção de Duplicidades e Lacunas Pontuais:**
O dia 15/12/2016 estava ausente na base, enquanto o dia 14/12/2016 constava duplicado. A duplicidade foi removida e os dados do dia 15/12/2016 foram reconstruídos através da média dos dias 14/12/2016 e 16/12/2016:

```sql
BEGIN;

-- 1. Unificação e limpeza do dia duplicado (14/12/2016)
CREATE TEMP TABLE tmp_estatisticas AS
SELECT
    nm_sgdb, nm_host, nm_banco, nm_schema, nm_tabela,
    ROUND(AVG(tamanho_total_bytes))::bigint AS tamanho_total_bytes,
    ROUND(AVG(tamanho_tabela_bytes))::bigint AS tamanho_tabela_bytes,
    ROUND(AVG(tamanho_indice_bytes))::bigint AS tamanho_indice_bytes,
    ROUND(AVG(tamanho_toast_bytes))::bigint AS tamanho_toast_bytes,
    ROUND(AVG(qtde_linhas))::bigint AS qtde_linhas,
    dt_coleta
FROM sch_dba.tb_fat_tabela_estatisticas
WHERE dt_coleta = '2016-12-14'
GROUP BY nm_sgdb, nm_host, nm_banco, nm_schema, nm_tabela, dt_coleta;

DELETE FROM sch_dba.tb_fat_tabela_estatisticas WHERE dt_coleta = '2016-12-14';
INSERT INTO sch_dba.tb_fat_tabela_estatisticas SELECT * FROM tmp_estatisticas;

COMMIT;

-- 2. Interpolação para geração do dia faltante (15/12/2016)
INSERT INTO sch_dba.tb_fat_tabela_estatisticas (
    nm_sgdb, nm_host, nm_banco, nm_schema, nm_tabela,
    tamanho_total_bytes, tamanho_tabela_bytes, tamanho_indice_bytes,
    tamanho_toast_bytes, qtde_linhas, dt_coleta
)
SELECT
    nm_sgdb, nm_host, nm_banco, nm_schema, nm_tabela,
    ROUND(AVG(tamanho_total_bytes))::bigint,
    ROUND(AVG(tamanho_tabela_bytes))::bigint,
    ROUND(AVG(tamanho_indice_bytes))::bigint,
    ROUND(AVG(tamanho_toast_bytes))::bigint,
    ROUND(AVG(qtde_linhas))::bigint,
    DATE '2016-12-15' AS dt_coleta
FROM sch_dba.tb_fat_tabela_estatisticas
WHERE dt_coleta IN ('2016-12-14', '2016-12-16')
GROUP BY nm_sgdb, nm_host, nm_banco, nm_schema, nm_tabela;
```

Após a aplicação do procedimento, o painel do QlikSense confirmou o preenchimento do ponto:

![Série Histórica Tratada - Ponto Interpolado](serie_historica_depois_1.png)

**Tratamento de Lacunas Longas (Início de 2022):**
No período entre 10/05/2022 e 24/08/2022 (~100 dias sem dados), aplicou-se uma rotina iterativa de cálculo do ponto médio entre as extremidades conhecidas até que todas as lacunas diárias fossem integralmente preenchidas.

Resultado final da série histórica tratada e saneada:

![Série Histórica Final Tratada](serie_historica_depois_2.png)

---

## 4. Modelos Avaliados
Para prever a taxa de crescimento futuro do banco de dados a partir da série histórica limpa, foram avaliadas três abordagens de modelagem regressiva:

1. **Regressão Linear Simples (Histórico Completo 2009–2026):**
   - Treinada considerando toda a extensão da série histórica (2009 a 2026). Assume uma taxa de crescimento linear única e constante ao longo de todo o tempo.
2. **Regressão Linear Filtrada (Janela Recente Pós-2020):**
   - Treinada apenas com os registros coletados a partir de **01/01/2020**, ignorando o período pré-2020 para focar exclusivamente na nova inclinação de consumo do banco de dados.
3. **Regressão Linear Segmentada / *Piecewise Regression* com Quebra em 2020 (Modelo Recomendado):**
   - Preserva todo o histórico continuadamente (2009 a 2026), porém adiciona uma função de mudança de inclinação (*changepoint*) a partir do ano de **2020**. Modela com alta fidelidade a fase inicial de crescimento moderado (~20 GB/ano) e a aceleração observada pós-2020 (~133 GB/ano).

---

## 5. Métricas Obtidas
Os modelos foram validados em relação aos dados históricos saneados utilizando o Coeficiente de Determinação ($R^2$) e o Erro Médio Absoluto (*MAE - Mean Absolute Error*) em GB:

| Modelo | $R^2$ | MAE (Erro Médio Absoluto) | Diagnóstico de Desempenho |
| :--- | :---: | :---: | :--- |
| **1. Regressão Linear Simples** | $0,8209$ | $113,38\text{ GB}$ | **Insuficiente:** Acarreta viés negativo e subestima severamente o consumo atual. |
| **2. Regressão Linear Filtrada (Pós-2020)** | $0,9789$ | $30,25\text{ GB}$ | **Bom:** Adequado à tendência recente, porém ignora a série histórica passada. |
| **3. Regressão Linear Segmentada (*Piecewise*)** | **$0,9911$** | **$22,65\text{ GB}$** | **Excelente (Recomendado):** Maior precisão global e explicação estatística. |

---

## 6. Comparação dos Resultados

### 6.1. Análise Comparativa dos Modelos
A comparação gráfica dos três modelos em relação ao histórico real (pontos azuis) e às projeções futuras demonstra claramente a necessidade do modelo segmentado:

![Comparação dos Modelos de Regressão](grafico_comparacao_modelos.png)

- A **Regressão Linear Simples** projeta apenas **830,91 GB** para 2027, o que é incoerente, dado que o banco já atingiu **1.114,21 GB em julho de 2026**. Isso ocorre porque o longo período de crescimento brando (2009–2019) puxa a reta para baixo.
- A **Regressão Linear Segmentada (*Piecewise*)** ajusta-se perfeitamente à inflexão observada em 2020, estimando uma taxa de crescimento atual de aproximadamente **~374,36 MB/dia (~133,53 GB/ano)**.

### 6.2. Projeção de Crescimento para 5 Anos
Com base no modelo **Regressão Linear Segmentada (*Piecewise*)**, obteve-se o seguinte quadro comparativo de projeção para o tamanho total do banco de dados nos próximos anos:

| Data Alvo | Horizonte | Regressão Linear Simples | Regressão Linear Pós-2020 | Piecewise (Modelo Recomendado) |
| :---: | :---: | :---: | :---: | :---: |
| **28/07/2026** | **Atual** | 761,90 GB *(0,74 TB)* | 1.063,17 GB *(1,04 TB)* | **1.114,21 GB *(1,09 TB)*** |
| **28/07/2027** | **+1 Ano** | 830,91 GB *(0,81 TB)* | 1.201,13 GB *(1,17 TB)* | **1.187,25 GB *(1,16 TB)*** |
| **28/07/2028** | **+2 Anos** | 888,78 GB *(0,87 TB)* | 1.339,30 GB *(1,31 TB)* | **1.321,05 GB *(1,29 TB)*** |
| **28/07/2029** | **+3 Anos** | 946,50 GB *(0,92 TB)* | 1.477,09 GB *(1,44 TB)* | **1.454,49 GB *(1,42 TB)*** |
| **28/07/2031** | **+5 Anos** | 1.061,94 GB *(1,04 TB)* | 1.752,67 GB *(1,71 TB)* | **1.721,37 GB *(1,68 TB)*** |

### 6.3. Recursos e Scripts da Solução
- Script de Execução e Modelagem: [`projecao_tamanho_banco.py`](projecao_tamanho_banco.py)
- Base com Projeção Diária de 5 Anos em CSV: [`projecao_tamanho_banco_5_anos.csv`](projecao_tamanho_banco_5_anos.csv)
- Gráfico de Comparação de Desempenho: [`grafico_comparacao_modelos.png`](grafico_comparacao_modelos.png)


### 6.4 Interface MLFlow

O MLFlow foi utilizado para gerenciamento, registro e visualização dos experimentos realizados. A interface permite acompanhar:

- Execuções realizadas
- Métricas obtidas (R², MAE, etc.)

![Interface MLFlow](mlflow_interface.png)

Métricas do melhor modelo (Piecewise_Segmentada):

R2: 0.9911
MAE: 22.65 GB
Taxa de crescimento MB/dia: 374.36
Taxa de crescimento GB/ano: 133.53
Projeção 1 ano: 1187.25 GB
Projeção 2 anos: 1321.05 GB
Projeção 3 anos: 1454.49 GB
Projeção 5 anos: 1721.37 GB

![Métricas MLFlow](mlflow_metricas.png)

Projeções MLFlow: