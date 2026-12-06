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

Comandos: `/novo [CEP ou endereço]` `/locais` `/status` `/remover [número]` `/parar` `/voltar` `/ajuda`.
Sem parâmetro, o bot explica o que falta e oferece botões.

## Regras de risco (resumo)

| Sinal | Atenção 🟡 | Alerta 🟠 | Perigo 🔴 |
|---|---|---|---|
| Chuva em 1 h (pluviômetro) | | ≥ 15 mm | ≥ 25 mm (ou ≥ 15 mm com solo encharcado) |
| Chuva em 3 h | | | ≥ 35 mm |
| Solo (72 h) | ≥ 70 mm | | |
| Radar | moderada a ≤ 25 km | núcleo forte (≥ 45 dBZ) a ≤ 25 km | forte sobre o local |
| Rio, só para locais a ≤ 500 m dele | 7 dias ≥ 100 mm | 7 dias ≥ 150 mm · nível ≥ cota de atenção | 7 dias ≥ 190 mm · nível ≥ cota de alerta |

Os limiares vêm de 9 temporais com alagamento (2022–2026) e de 19 anos da estação
A518 do INMET. Estão em `config/limiares.json` e podem ser ajustados. O teste de
backtest garante que os 9 eventos reais dariam "perigo".

## Instalação (uns 5 minutos)

1. **Crie o bot**: no Telegram, fale com o **@BotFather**, mande `/newbot`, escolha
   um nome e um usuário terminado em `bot`, e copie o token.
2. **Cadastre o token** no repositório: *Settings → Secrets and variables → Actions
   → New repository secret*, com nome `TELEGRAM_TOKEN` e o token como valor.
3. **Rode uma vez à mão**: aba *Actions → monitor → Run workflow*. Daí em diante
   ele roda sozinho a cada ~5 minutos.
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

O repositório pode ser público: os cadastros (localizações e chat_id) ficam
criptografados no branch `dados`, e os logs nunca mostram o token. Em
repositório privado, o plano grátis do Actions não cobre um ciclo a cada 5 min.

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

- **Respostas com atraso**: o bot responde no próximo ciclo (o GitHub agenda no
  mínimo a cada 5 min e às vezes atrasa).
- **Nível do rio**: calculado como `offset − leitura do sensor`. É a convenção que
  fica coerente com as cotas em todas as estações do Cemaden, mas ainda não foi
  confirmada oficialmente.
- **Radar**: no zoom 7, cada pixel cobre por volta de 1 km. Serve para ver o
  temporal chegando, não para acertar a rua.
- **Pontos de alagamento**: vêm de reportagens, não de uma base oficial, e a
  lista não é completa.
- **Inatividade**: o GitHub desativa workflows agendados de repositórios públicos
  depois de 60 dias sem atividade no repositório. Se acontecer, o GitHub avisa por
  e-mail e basta reativar na aba Actions.

Dados: Cemaden/MCTI · RainViewer · OpenStreetMap/Nominatim (ODbL) · ViaCEP.
