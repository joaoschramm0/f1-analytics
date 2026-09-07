# F1 Analytics

Este contexto define a linguagem do domínio de análise de dados de Fórmula 1 usada para comparar pilotos, sessões e performance na pista.

## Evento e atividade de pista

**Meeting**:
Um evento de Fórmula 1 que reúne um circuito, uma temporada e as atividades de um fim de semana de competição.
_Avoid_: weekend, race weekend

**Session**:
Um período delimitado de atividade de pista dentro de um meeting, como treino, classificação ou corrida.
_Avoid_: event, run

**Lap**:
Uma passagem completa de um piloto pelo circuito durante uma session.
_Avoid_: round

**Stint**:
Um intervalo contínuo de voltas realizado por um piloto com o mesmo composto de pneu.
_Avoid_: tire run

**Driver entry**:
A participação de um piloto identificado por seu número em uma session específica.
_Avoid_: driver, driver record

## Pista e telemetria

**Car telemetry sample**:
Uma observação temporal dos dados disponíveis do carro, incluindo velocidade, throttle, freio, RPM, marcha e DRS.
_Avoid_: sensor packet

**Location sample**:
Uma observação temporal da posição aproximada do carro em coordenadas cartesianas da pista.
_Avoid_: GPS point

**Track reference**:
A representação versionada da linha de referência de um circuito, incluindo coordenadas, progressão ao longo da pista e curvas.
_Avoid_: track map data

**Track position**:
A posição normalizada ou medida do carro ao longo da linha de referência do circuito.
_Avoid_: GPS position, lap percentage

**Corner**:
Uma região identificada do circuito usada para comparar entrada, frenagem, velocidade mínima e saída dos pilotos.
_Avoid_: turn, curve

**Telemetry comparison**:
A comparação sincronizada de amostras de telemetria de dois ou mais pilotos na mesma session e região da pista.
_Avoid_: live comparison

## Dados e análise

**Raw response**:
A resposta original recebida de uma fonte de dados, preservada sem alteração para auditoria e reprocessamento.
_Avoid_: cleaned response

**Source record**:
Um objeto individual contido em uma raw response, identificado por uma chave lógica da fonte.
_Avoid_: row, event row

**Dashboard metric**:
Um valor derivado e persistido para consumo do painel, como delta por setor, velocidade de saída ou degradação do stint.
_Avoid_: raw field
