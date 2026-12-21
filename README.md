# Toró Alerta

Bot do Telegram que avisa quando a chuva pode causar alagamento nos lugares que
cada pessoa cadastra em Juiz de Fora. Usa os **pluviômetros do Cemaden** (25 na
cidade), o **nível do Rio Paraibuna** e o **radar** (RainViewer). Roda de graça no
GitHub Actions, sem servidor.

> Uso pessoal/familiar. Os endpoints do Cemaden usados são os do mapa interativo
> (não há API oficial documentada) e o radar da RainViewer é liberado só para uso
> pessoal ou educacional. Para distribuir publicamente, veja "Como estender" em
> `docs/ARQUITETURA.md`.

## Como a pessoa usa

1. Abre o bot no Telegram e manda `/start`.
2. Manda o lugar de um destes jeitos:
   - **📍 localização** (botão, ou clipe → Localização → ponto no mapa);
   - **CEP**: `36015-000`;
   - **endereço**: `Rua Halfeld, 500, Centro`.

   Para CEP e endereço o bot mostra o pino no mapa e pergunta "É aí?".
   Também dá para mandar junto com o comando: `/novo 36015-000`.
3. Dá um nome (ou toca numa sugestão: 🏠 Casa, 💼 Trabalho, 🏫 Escola).
4. Recebe avisos 🟡 atenção, 🟠 alerta e 🔴 perigo, com o porquê:

```
🟠 Trabalho: ALERTA
• Paraibuna em 2,20 m, acima da cota de atenção (1,66 m)
• já choveram 31 mm em 3 dias; 25 mm em 1 hora ou mais 28 mm nas próximas 3 horas já costumam alagar
• pontos que já alagaram perto: R. Sen. Feliciano Pena × Av. Brasil, Mergulhão
```

Comandos: `/novo [CEP ou endereço]` `/locais` `/status [detalhado]` `/modo [simples|detalhado]` `/remover [número]` `/parar` `/voltar` `/ajuda`.

Cada pessoa escolhe como recebe os avisos com `/modo`: **simples** (padrão: uma frase curta, sem números,
dizendo o que fazer) ou **detalhado** (chuva agora, última hora, quanto falta para alagar, quando a chuva
deve parar pelo radar e o histórico de 3 h, 12 h, 1 dia e 3 dias).
Sem parâmetro, o bot explica o que falta e oferece botões.

### Trajetos: "vai chover no meu caminho?"

1. `/trajeto` (ou tudo de uma vez: `/trajeto Rio Branco 2000 até Rua Halfeld 500`).
   Saída e chegada aceitam endereço, CEP, 📍 ou o nome de um lugar já cadastrado ("casa").
2. Só ida ou ida e volta; horários opcionais (`7:30 e 18h`) ou "Sem horário fixo".
3. Dá um nome. A rota pelas ruas vem do OSRM (OpenStreetMap) e é guardada já
   resumida (até 12 pontos).
4. Pergunta quando quiser: `/chuva`, ou em texto livre — *"Toró, vai chover no trabalho?"*

```
🛣️ Trabalho · 4,2 km, ~12 min · ida e volta · sai 07:30, volta 18:00

🌤️ Ida, amanhã 07:30: sem chuva prevista (chance 10%)
⛈️ Volta, hoje 18:00: chuva forte — até 12 mm/h por volta das 18h, perto da chegada (chance 85%)

⚠️ Costuma alagar no caminho em chuva forte: R. Sen. Feliciano Pena × Av. Brasil
```

A previsão é a do Open-Meteo, por hora, consultada em todos os pontos da rota
(um pedido só); o bot também junta a situação de agora (pluviômetros, radar e
rio, as mesmas regras dos alertas). Comandos: `/trajeto` `/chuva [nome]`
`/trajetos` `/remover_trajeto [número]`. Por enquanto o bot **só responde quando
perguntado**: não manda aviso sozinho antes do horário do trajeto.

## Regras de risco (resumo)

| Sinal | Atenção 🟡 | Alerta 🟠 | Perigo 🔴 |
|---|---|---|---|
| Chuva em 1 h (pluviômetro) | | ≥ 15 mm | ≥ 25 mm (ou ≥ 15 mm com solo encharcado) |
| Chuva em 3 h | | | ≥ 35 mm |
| Solo (72 h) | ≥ 70 mm | | |
| Radar | moderada (≥ 35 dBZ) a ≤ 5 km, ou a ≤ 10 km vindo na direção do local; forte a ≤ 5 km com pluviômetro < 2 mm/h | núcleo forte (≥ 45 dBZ) a ≤ 10 km; forte a ≤ 5 km com chuva começando no pluviômetro (ou sem pluviômetro) | forte a ≤ 5 km **e** pluviômetro ≥ 25 mm/h (15 com solo encharcado) |
| Deslizamento, só para locais em área de risco R3/R4 da Defesa Civil | 3 dias ≥ 50 mm | 3 dias ≥ 80 mm ou 24 h ≥ 60 mm | 3 dias ≥ 120 mm ou 24 h ≥ 90 mm |
| Rio, só para locais a ≤ 500 m dele | 7 dias ≥ 100 mm · nível ≥ cota de alerta (parado) · nível ≥ cota de atenção subindo ≥ 10 cm/h | 7 dias ≥ 150 mm · nível ≥ cota de alerta subindo ≥ 10 cm/h, ou na metade de cima até a de transbordamento | 7 dias ≥ 190 mm · nível ≥ cota de transbordamento |

O nível do Paraibuna vem do Cemaden (cotas de atenção 1,66 m, alerta 2,22 m e
transbordamento 2,77 m). Em dez/2026 o rio passou dias entre 2,0 e 2,4 m sem
chuva e sem alagar, então nível alto sozinho é só atenção: o que pesa é o rio
**subindo** (comparado com a leitura de ~1 h antes, guardada no `status.json`).

Os limiares de deslizamento são valores iniciais, no padrão de chuva acumulada dos
planos de contingência, e ainda precisam ser calibrados com as ocorrências de JF.
As áreas de risco vêm do mapa da Defesa Civil (`config/areas_risco/`). Os demais
limiares vêm de 9 temporais com alagamento (2022–2026) e de 19 anos da estação
A518 do INMET. Estão em `config/limiares.json` e podem ser ajustados.

O radar (RainViewer, ~1,1 km por pixel em JF) chega com 10 a 20 min de atraso; antes
de medir as distâncias, o bot "adianta" a chuva até agora pelo movimento dos
últimos 20 min. Se a RainViewer cair ou o quadro passar de 45 min, o bot usa o
radar da Aeronáutica em Pico do Couto pela API da REDEMET (~2 km por pixel, um
quadro a cada 20 min), com a escala de cores calibrada contra a RainViewer
(`config/redemet_cores.csv`). Com as duas no ar, a REDEMET **confere** os avisos
de radar: quando ela vê a mesma chuva, o aviso ganha a linha "📡 Confirmado por:
radar RainViewer e radar da Aeronáutica (REDEMET)"; quando não vê, o aviso sai
igual e o painel do admin mostra onde os radares discordam. A conferência nunca
segura nem muda o nível. Precisa do secret opcional `REDEMET_API_KEY` (chave
grátis em api-redemet.decea.mil.br/cadastro-api/); sem ele, só RainViewer. O aviso de chuva chegando diz de onde ela vem, em quantos minutos
e se a célula está ganhando força. Para chuva de verão (convectiva) a estimativa
é boa para uns 15 a 30 min: células novas que nascem no caminho escapam.

Para medir o acerto com dados reais: `toro radar-reavaliar` (ou o workflow
`radar-reavaliar`, que roda sozinho em PRs que mexem no radar) pega as últimas
~2 h de radar, finge que é cada um daqueles momentos, decide quem seria avisado
numa grade de pontos sobre JF e confere se a chuva moderada chegou em até 30 min.
O placar compara a regra atual com a antiga (moderada a 25 km). `--gravar PASTA`
guarda os quadros; `--de PASTA` repete a mesma chuva sem rede. O teste de
backtest garante que os 9 eventos reais dariam "perigo".

## Instalação (uns 5 minutos)

1. **Crie o bot**: no Telegram, fale com o **@BotFather**, mande `/newbot`, escolha
   um nome e um usuário terminado em `bot`, e copie o token.
2. **Cadastre o token** no repositório: *Settings → Secrets and variables → Actions
   → New repository secret*, com nome `TELEGRAM_TOKEN` e o token como valor.
3. **Rode uma vez à mão**: aba *Actions → monitor → Run workflow*. Daí em diante
   quem acorda o monitor é o worker do Cloudflare (veja "Webhook" e "Ritmo"
   abaixo); sem o worker, ele roda só 1x por dia.
4. **Menu de comandos**: aba *Actions → configurar-bot → Run workflow*. Ele
   registra o menu "/" e a descrição do bot no Telegram (também roda sozinho
   quando os textos em `apresentacao/mensagens.py` mudam).
5. Mande `/start` para o bot. A resposta chega no próximo ciclo (até ~5–10 min).

Bot oficial: [@AlertaToro_bot](https://t.me/AlertaToro_bot).

### Resposta rápida (opcional): webhook no Cloudflare

Sem webhook, o bot lê as mensagens a cada ciclo (até ~5–10 min). Com o webhook,
a mensagem chega na hora a um Cloudflare Worker grátis (`worker/`), que mostra
"digitando…" e acorda o workflow `monitor`: a resposta sai em ~30–60 s.

1. Crie uma conta grátis no Cloudflare e abra **Workers & Pages** uma vez.
2. Gere um token em *My Profile → API Tokens → Create Token → "Edit Cloudflare
   Workers"*. O banco D1 da fila (`toro-alerta`) já foi criado; o id está em
   `worker/wrangler.toml`. Numa conta nova, crie-o com `schema.sql`.
3. Gere um token do GitHub em *Settings → Developer settings → Fine-grained
   tokens*: só o repositório `toro-alerta`, permissão **Actions: Read and write**.
4. Cadastre os segredos `CLOUDFLARE_API_TOKEN` e `GH_DISPATCH_TOKEN`
   (`CLOUDFLARE_ACCOUNT_ID` só se tiver mais de uma conta) e rode
   *Actions → webhook → Run workflow*.

O workflow publica o worker, cadastra os segredos dele e
registra o webhook no Telegram. O `monitor` percebe sozinho que o webhook está
ativo e passa a ler a fila do worker; para voltar ao modo antigo:
`toro remover-webhook`.

Opcional: `DADOS_CHAVE` (gere com `toro gerar-chave`). Sem ela, a chave que
cifra os cadastros é derivada do token do bot; se um dia você trocar o token, os
cadastros antigos ficam ilegíveis e as pessoas precisam se cadastrar de novo.

### Ritmo do monitoramento (o "vigia")

Rodar o monitor a cada 5 min o tempo todo gastaria ~8,6 mil min/mês de Actions,
quase tudo à toa no tempo seco. Por isso o worker tem um cron
de 5 min (grátis no Cloudflare) que consulta só os pluviômetros da cidade e o
último resumo enviado pelo Python, e acorda o monitor no ritmo que o tempo pede:

| situação | ritmo |
|---|---|
| chuva ≥ 5 mm/h num pluviômetro, radar forte perto, rio em atenção ou alguém em ALERTA/PERIGO | 5 min |
| chuva fraca, radar moderado perto ou alguém em ATENÇÃO | 15 min |
| fontes sem resposta (modo seguro) | 30 min |
| tempo seco | 3 h |

Mensagens ao bot continuam acordando o monitor na hora. O repositório é
público, então o Actions não tem limite de minutos. Se um dia ele voltar a ser
privado (2 mil min/mês grátis), ponha `REPO_PRIVADO = "sim"` em
`worker/wrangler.toml`: aí, passando de 1.500 disparos no mês, o ritmo mínimo
vira 15 min, e de 1.800, 30 min (números em `worker/src/vigia.js`). Em dezembro
de 2026, ainda privado, a cota acabou no dia 14 e o bot ficou parado.

## Quando uma fonte de dados cai

Cemaden, rio e radar caem de vez em quando (em 16/12/2026 o Cemaden recusou
conexão no meio de um temporal). O que o bot faz (`src/toro/aplicacao/fontes.py`):

- **último dado bom**: o `status.json` da rodada anterior guarda os acumulados de
  cada pluviômetro e o nível do rio; se a fonte falha, a rodada usa esse dado
  enquanto ele for recente (pluviômetro até 90 min, rio até 1h30);
- **nível não baixa** por até 3 h enquanto pluviômetros ou radar (ou o rio, para
  quem mora perto dele) estão fora: nada de "normalizou" falso;
- **vigia não relaxa**: fonte caída nunca vira "tempo seco" (no máximo 15 a 30 min
  entre rodadas);
- **transparência**: avisos e `/status` ganham uma linha dizendo qual fonte está
  fora; o admin (`TELEGRAM_ADMIN_ID`) recebe "fonte fora do ar" depois de 30 min e
  "de volta" quando ela volta;
- ViaCEP fora do ar: o CEP é procurado direto no OpenStreetMap; OSRM fora: rota em
  linha reta; Open-Meteo fora: o bot diz que a previsão não respondeu.

## Privacidade (LGPD)

Detalhes em [PRIVACIDADE.md](PRIVACIDADE.md). Em resumo: os cadastros ficam
cifrados no branch `dados`; o nome da pessoa não é gravado; os logs (públicos)
passam por um filtro que apaga CEP, chat_id, coordenadas e endereços
(`src/toro/privacidade.py`); e no bot qualquer pessoa pode ver
(`/meus_dados`) e apagar (`/apagar_meus_dados`) tudo que está guardado sobre ela.

## Desenvolvimento

```bash
pip install -e ".[dev]"
pytest --cov                 # testes + cobertura (mínimo 85%)
ruff check src tests && ruff format --check src tests
mypy src                     # tipagem estrita

# avaliar um ponto agora, com dados reais, sem bot:
toro situacao --lat -21.7449 --lon -43.3560 --rio --nome "Av. Brasil"

# rodar um ciclo sem enviar nada (imprime os avisos):
cp .env.exemplo .env   # e preencha DADOS_CHAVE
toro rodar --simular
```

Arquitetura, decisões e como estender: [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md).

## Limitações conhecidas

- **Respostas com atraso**: sem o webhook, o bot só responde no próximo ciclo.
  Com o webhook, leva uns 30 a 60 s (o tempo de subir o Actions).
- **Tempo seco**: no ritmo de 3 h, um temporal que chega de fora só é notado
  quando começa a chover num pluviômetro da cidade (aí o ritmo cai para 5 min
  em até 5 min).
- **Nível do rio**: calculado como `offset − leitura do sensor`. É a convenção que
  fica coerente com as cotas em todas as estações do Cemaden, mas ainda não foi
  confirmada oficialmente.
- **Radar**: no zoom 7, cada pixel cobre por volta de 1 km. Serve para ver o
  temporal chegando, não para acertar a rua.
- **Previsão dos trajetos**: o Open-Meteo tem grade de alguns km e passo de 1 hora;
  pancada de verão localizada pode escapar. Por isso a resposta também traz o
  que os pluviômetros e o radar mostram agora.
- **Pontos de alagamento**: vêm de reportagens, não de uma base oficial, e a
  lista não é completa.
- **Inatividade**: o GitHub desativa workflows agendados de repositórios públicos
  depois de 60 dias sem atividade no repositório (só afeta a rede de segurança
  diária; o vigia do worker não depende disso).

Dados: Cemaden/MCTI · RainViewer · REDEMET/DECEA · OpenStreetMap/Nominatim/OSRM (ODbL) · ViaCEP · Open-Meteo (CC BY 4.0).
