# F1 Analytics

Pipeline histórico de ingestão da OpenF1 e tratamento de telemetria para o dashboard.

## Requisitos

- Python 3.12+
- PostgreSQL 16+

Instalar dependências:

```bash
python -m pip install -e '.[test]'
```

Subir o PostgreSQL local:

```bash
docker compose up -d postgres
```

A conexão padrão é `postgresql://postgres:postgres@localhost:55432/f1_analytics`. Para alterar, use `DATABASE_URL`. A porta publicada pelo Compose pode ser alterada com `POSTGRES_PORT`.

## Execução

Inicializar e carregar os samples já coletados:

```bash
python -m f1_analytics.cli ingest-samples
python -m f1_analytics.cli treat
```

Ingerir um meeting real da OpenF1:

```bash
python -m f1_analytics.cli ingest-meeting 1219
python -m f1_analytics.cli treat
```

O pipeline grava as respostas completas no schema `raw`, os dados tipados no schema `core` e as métricas no schema `mart`.

## Qualidade de código

Validar com Ruff:

```bash
ruff check src tests
ruff format --check src tests
```

## Testes

Testes unitários:

```bash
pytest -m 'not integration'
```

Teste ponta a ponta, com PostgreSQL disponível:

```bash
DATABASE_URL='postgresql://postgres:postgres@localhost:55432/f1_analytics' pytest -m integration
```
