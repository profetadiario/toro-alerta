# Arquitetura

## Visão geral

Arquitetura **hexagonal (portas e adaptadores)**. As regras de negócio não sabem
que existe Cemaden, RainViewer, Telegram ou GitHub. Elas recebem dados já
validados e devolvem decisões. Tudo o que é externo entra e sai por **portas**
(interfaces em `portas.py`), implementadas por **adaptadores** trocáveis.

```mermaid
flowchart LR
  subgraph Externo
    CEM[Cemaden<br/>pluviômetros + nível do rio]
    RV[RainViewer<br/>radar]
    TG[Telegram Bot API]
    GEO[ViaCEP + Nominatim<br/>CEP/endereço → ponto]
    OSRM[OSRM<br/>rota pelas ruas]
    OM[Open-Meteo<br/>previsão por hora]
    ARQ[(estado.enc<br/>criptografado)]
  end
  subgraph Adaptadores
    AC[cemaden.py]
    AR[rainviewer.py]
    AT[telegram.py]
    AG[geocodificacao.py]
    AO[osrm.py · openmeteo.py]
    AP[repositorio.py]
  end
  subgraph Aplicação
    COL[coleta.py<br/>Panorama]
    BOT[bot.py<br/>conversa de cadastro]
    MON[monitorar.py<br/>ciclo de alertas]
    TRJ[trajetos.py<br/>vai chover no caminho?]
  end
  subgraph Domínio["Domínio (puro, sem I/O)"]
    REG[regras.py]
    POL[politica.py]
    AGR[agregacao.py]
    MOD[modelos.py · limiares.py]
  end
  CEM --> AC --> COL
  RV --> AR --> COL
  TG <--> AT <--> BOT
  GEO --> AG --> BOT
  OSRM --> AO --> BOT
  OM --> AO --> TRJ --> BOT
  AT <--> MON
  AP <--> ARQ
  COL --> MON & BOT
  MON --> REG & POL
  COL --> AGR
  REG & POL & AGR --> MOD
```

A seta de dependência sempre aponta **para dentro**. O teste
`tests/unit/test_arquitetura.py` falha se alguém quebrar essa regra (por exemplo,
se o domínio importar `urllib` ou se a aplicação importar um adaptador).

## Camadas

| Camada | Pasta | Responsabilidade | Pode depender de |
|---|---|---|---|
| Domínio | `dominio/` | Entidades imutáveis, regras de risco, política de aviso, cálculos | só biblioteca padrão |
| Portas | `portas.py` | Contratos (`Protocol`) das fontes, canais e repositório | domínio |
| Aplicação | `aplicacao/` | Casos de uso: coletar, conversar com o bot, rodar o ciclo | domínio, portas, apresentação |
| Apresentação | `apresentacao/` | Todo texto em pt-BR e o HTML seguro | domínio |
| Adaptadores | `adaptadores/` | HTTP, Cemaden, RainViewer, Telegram, persistência | tudo acima + bibliotecas |
| Composição | `cli.py`, `config.py` | Liga as peças concretas, lê configuração e segredos | tudo |

## Fluxo de uma execução (`toro rodar`)

1. **Configuração** (`config.py`): arquivos em `config/` e segredos do ambiente,
   validados com Pydantic. Se algo estiver errado, para antes de chamar qualquer API.
2. **Bot** (`aplicacao/bot.py`): lê as mensagens novas do Telegram (a partir do
   cursor salvo), roda a máquina de estados da conversa e salva o estado na hora.
3. **Coleta** (`aplicacao/coleta.py`): monta um `Panorama` único do momento
   (25 pluviômetros em paralelo, nível do rio, radar). Falhas parciais viram
   avisos em `Panorama.falhas` e não derrubam a execução.
4. **Avaliação** (`dominio/regras.py`): para cada local, `avaliar()` devolve nível
   e motivos estruturados (`CodigoMotivo` + valores numéricos).
5. **Política** (`dominio/politica.py`): decide se avisa (subiu, continua há 3 h
   ou normalizou), sem spam.
6. **Envio**: o texto é montado em `apresentacao/mensagens.py`, no modo que a
   pessoa escolheu (`ModoAviso`: simples, o padrão, ou detalhado). O "deve parar
   em ~X min" vem de `adaptadores/radar_movimento.py`: compara o quadro do radar de
   ~20 min atrás com o atual, acha o deslocamento da chuva e o extrapola por até
   1 hora (a RainViewer tirou o nowcast do plano grátis). O mesmo movimento corrige
   o atraso do quadro (até 30 min) antes de medir os raios de 5 e 10 km, e diz se
   chuva moderada que está a até 10 km vem na direção do local (motivo
   `radar_moderado_chegando`, com origem e se a célula cresceu entre os quadros).
   Se não der para estimar, a linha simplesmente não aparece. Se o envio falha,
   o estado **não** é atualizado, e o próximo ciclo tenta de novo.
7. **Persistência**: estado criptografado em `estado.enc` (branch `dados`) e resumo
   público sem dados pessoais em `status.json`.

## Conversa do bot (máquina de estados)

```mermaid
stateDiagram-v2
  [*] --> ociosa
  ociosa --> aguardando_local: /start ou /novo (sem parâmetro)
  ociosa --> confirmando_local: /novo CEP·endereço, ou texto solto que parece endereço
  aguardando_local --> confirmando_local: CEP ou endereço encontrado (manda o pino no mapa)
  aguardando_local --> aguardando_local: não achou / fora da área (orienta com exemplos)
  aguardando_local --> aguardando_nome: 📍 dentro da área
  confirmando_local --> aguardando_nome: "✅ É aí"
  confirmando_local --> aguardando_local: "❌ Não é"
  confirmando_local --> confirmando_local: outro endereço
  aguardando_nome --> ociosa: nome válido (salva o local)
  ociosa --> aguardando_nome: 📍 a qualquer momento (atalho)
  ociosa --> escolhendo_remocao: /remover (sem número)
  escolhendo_remocao --> ociosa: número, nome ou botão / Cancelar
```

### Trajetos

```mermaid
stateDiagram-v2
  [*] --> ociosa
  ociosa --> trajeto_origem: /trajeto
  ociosa --> trajeto_confirma_origem: /trajeto A até B (B fica guardado)
  trajeto_origem --> trajeto_confirma_origem: endereço/CEP achado (pino no mapa)
  trajeto_origem --> trajeto_destino: 📍 ou nome de lugar salvo
  trajeto_confirma_origem --> trajeto_destino: "✅ É aí"
  trajeto_destino --> trajeto_confirma_destino: endereço/CEP achado
  trajeto_destino --> trajeto_sentido: 📍 ou lugar salvo
  trajeto_confirma_destino --> trajeto_sentido: "✅ É aí"
  trajeto_sentido --> trajeto_horarios: só ida / ida e volta
  trajeto_horarios --> trajeto_nome: "7:30 e 18h" ou sem horário
  trajeto_nome --> ociosa: traça a rota (OSRM; linha reta se falhar) e salva
  ociosa --> ociosa: /chuva ou "vai chover no X?" (um trajeto ou nome achado)
  ociosa --> escolhendo_trajeto: /chuva com vários trajetos
  escolhendo_trajeto --> ociosa: botão ou número
```

A rota é resumida em até 12 pontos (~1 por 800 m) na hora do cadastro, e só
eles ficam guardados. Na consulta, `dominio/trajetos.py` calcula as janelas da
viagem (horário de ida e de volta, com 15 min de folga, ou "saindo agora") e
pega o pior caso entre todos os pontos e horas da previsão. O OSRM só é chamado
no cadastro; o Open-Meteo, uma vez por pergunta (todos os pontos no mesmo pedido).

Qualquer `/comando` encerra a etapa atual. O bot nunca responde só "não
entendi": diz o que falta e dá exemplos (saudações e agradecimentos também têm
resposta própria). Endereço escrito vira um ponto aproximado da rua, por isso
sempre há confirmação no mapa.

`perto_do_rio` é **calculado**, não perguntado: se o ponto está a até 500 m da
linha do Paraibuna (`config/rio_paraibuna.json`, do OpenStreetMap), os sinais de
cheia do rio passam a valer para aquele local.

## Validação de dados externos

Cada resposta de API passa por um esquema Pydantic **antes** de virar objeto de
domínio, e os objetos de domínio se validam de novo ao nascer (`__post_init__`).

| Fonte | O que é validado |
|---|---|
| Cemaden, lista de estações | JSONP íntegro, ids positivos, lat/lon no intervalo, filtro por código IBGE |
| Cemaden, chuva horária | rótulos de hora 0–23, datas reais, formas das matrizes iguais, chuva entre 0 e 300 mm/h |
| Cemaden, nível do rio | leitura 0 = sem dado; nível fora de −1..30 m é descartado em vez de disparar alarme |
| RainViewer | host é URL válida, caminho do quadro com padrão estrito (sem `..`), tile 256×256 |
| ViaCEP | CEP no formato `00000-000`, UF com 2 letras; `{"erro": true}` = não existe; CEP de outra cidade é recusado |
| Nominatim | lat/lon no intervalo, nome não vazio; busca limitada a uma caixa em volta da cidade; 1 pedido/s |
| Telegram | cada update validado isoladamente; inválido é ignorado mas o cursor avança; só chats privados de humanos |
| Estado em disco | criptografado (Fernet), esquema com `extra="forbid"` e versão |

Princípio: **dado duvidoso não dispara alerta e não derruba o sistema**. Ele é
descartado, registrado no log e aparece em `falhas`.

## Webhook (Cloudflare Worker)

```mermaid
sequenceDiagram
  participant P as Pessoa
  participant T as Telegram
  participant W as Worker (Cloudflare)
  participant D as D1 (fila)
  participant G as GitHub Actions (monitor)
  P->>T: mensagem
  T->>W: POST /telegram/webhook (secret_token)
  W->>D: INSERT OR IGNORE
  W-->>T: sendChatAction "digitando…"
  W->>G: workflow_dispatch (monitor.yml)
  G->>W: GET /getUpdates?offset=N (Bearer derivado)
  W->>D: DELETE < N · SELECT
  G->>T: sendMessage (resposta)
```

- O worker **não tem regra de negócio**: guarda, avisa e acorda. O cérebro segue
  sendo um só (Python), com os mesmos testes.
- A fila fala o **mesmo formato do `getUpdates`** do Telegram; o adaptador só
  troca a URL. O `monitor` descobre o modo sozinho via `getWebhookInfo`.
- Os segredos do webhook e da fila são **derivados do token do bot** (HMAC) nos
  dois lados — nada novo para cadastrar. Vetores de teste iguais em
  `tests/unit/test_webhook.py` e `worker/test/webhook.test.js` garantem que batem.
- Se o worker cair, as mensagens ficam no Telegram (ele reenvia) ou no D1; se o
  dispatch falhar, o `monitor` agendado drena a fila no próximo ciclo.

## Áreas de risco (base geológica e hidrológica)

Base separada por frente em `config/areas_risco/`, uma feição GeoJSON por linha
(diffs legíveis quando a Defesa Civil atualizar o mapa):

| Arquivo | Frente | Fonte |
|---|---|---|
| `geologico.geojson` | deslizamento, escorregamento, queda de blocos | camadas geológicas do My Maps abaixo (jan/2026); reserva: SISURB da PJF, camada `SISURB_dcivil/Risco_Geológico_2025_08` (ago/2025) |
| `hidrologico.geojson` | inundação, alagamento | My Maps da Defesa Civil "Mapeamento de Áreas de Risco Geológico e Hidrológico - Juiz de Fora/MG" (KML) |

Cada área tem `id`, `frente`, `grau` (R1 baixo a R4 muito alto), `processo`,
`bairro`, `regiao`, `setor`, `populacao`, `fonte` e um `MultiPolygon` em WGS84.

- **Carga**: workflow `areas-risco` (manual, ou ao mudar a ferramenta) roda
  `ferramentas/baixar_areas_risco.py`. Fora do `main`, faz commit da base no
  próprio branch; no `main`, só publica o artefato (a atualização entra por PR).
- **Conversão**: `adaptadores/areas_risco.py` (SISURB GeoJSON e KML → feição normalizada).
- **Leitura**: `Configuracao.areas_risco` carrega sob demanda e valida; a regra
  pura `dominio/areas_risco.areas_no_ponto()` diz em quais áreas um local cai,
  da mais grave para a menos grave.
- **Nos alertas**: a coleta marca em `CondicoesLocais.areas_risco` as áreas que
  contêm cada local. `regras._regras_deslizamento` avisa quando o local está em
  área geológica de grau >= `deslizamento_grau_minimo` (R3): 72 h/24 h dizem se
  a encosta está encharcada (atenção/alerta) e o PERIGO exige também chuva agora
  em 1 h e 3 h (limiares `deslizamento_*` de `config/limiares.json`, a calibrar). Área de inundação entra só como contexto no aviso de
  alerta/perigo. No cadastro, o bot diz se o lugar fica em área de deslizamento.
  Se a base estiver com problema, o `cli.py` registra e segue sem esses avisos.

## Decisões e trocas

- **Polling como base, webhook opcional**: o Telegram é lido a cada ciclo do GitHub Actions
  (~5 min). Não precisa de servidor, mas a resposta do bot demora alguns minutos.
  Para resposta instantânea, basta um adaptador de webhook (por exemplo, num
  Cloudflare Worker) chamando o mesmo `ProcessadorBot`.
- **Estado num arquivo criptografado no branch `dados`**: grátis e versionado.
  Ao crescer, troca-se `RepositorioCriptografado` por um adaptador de banco
  (SQLite, Postgres, Supabase) implementando a mesma porta `Repositorio`.
- **"Pior caso" entre pluviômetros vizinhos** (`combinar_pior`): para alerta, é
  melhor um falso alarme do que perder um temporal localizado.
- **Motivos estruturados**: o domínio não gera texto. Assim dá para traduzir,
  testar cada regra pelo código do motivo e reaproveitar os motivos num painel.

## Como estender

- **WhatsApp**: criar `adaptadores/whatsapp.py` implementando `CanalMensagens`
  (`receber` e `enviar`) com a Cloud API da Meta. O bot e o monitor não mudam.
  O WhatsApp exige webhook (servidor sempre ligado) e mensagens de modelo aprovadas.
- **Radar REDEMET**: criar `adaptadores/redemet.py` implementando `FonteRadar`
  e trocar a fábrica em `cli._panorama`.
- **Outra cidade**: ajustar `config/cidade.json` (código IBGE, centro, raio) e os
  pontos de alagamento. Os limiares estão em `config/limiares.json`.

## Testes

| Tipo | Onde | O que garante |
|---|---|---|
| Unitários do domínio | `tests/unit/test_regras.py`, `test_dominio_basico.py` | cada limiar, política de aviso, agregação, validações |
| Backtest | `test_regras.py::test_backtest_...` | os alagamentos reais de 2022–2026 (inclui novembro/2026) dariam "perigo" |
| Contrato | `tests/contrato/` | parsing dos payloads **reais** gravados do Cemaden, RainViewer, ViaCEP, Nominatim e Telegram; rejeição de payloads inválidos |
| Aplicação | `test_aplicacao.py` | conversa completa do bot, ciclo de monitoramento, falhas parciais |
| Arquitetura | `test_arquitetura.py` | direção das dependências entre camadas |
| Ponta a ponta | `test_infra.py::test_cli_rodar_simulado_ponta_a_ponta` | todas as peças reais ligadas, com a rede substituída por dados gravados |
