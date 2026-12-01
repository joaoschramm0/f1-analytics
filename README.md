# F1 Analytics

Pipeline histórico de ingestão da OpenF1 e tratamento de telemetria para o dashboard.

## Monitor de corrida

Com o GP da Austrália 2026 já tratado no PostgreSQL, execute na raiz do projeto:

```bash
./scripts/monitor
```

Abra [o monitor local](http://127.0.0.1:8765). O comando requer Go 1.23+ e inicia o PostgreSQL do Docker Compose. Para usar outro banco já carregado, defina `DATABASE_URL`. A aplicação serve a interface e a API na mesma porta. Use `LISTEN_ADDR` para mudar o endereço e Ctrl+C para encerrar o servidor em primeiro plano.

Selecione o piloto, a volta e a referência. Clique em **Reproduzir** para iniciar o replay ou em uma curva para avançar até ela. Os deltas comparam a passagem à mesma distância. Trechos sem cobertura aparecem em cinza no mapa. O menu inclui voltas com tempo, três setores e telemetria utilizável.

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
