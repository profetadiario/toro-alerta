# Privacidade e LGPD no Toró Alerta

O Toró Alerta é um projeto voluntário, sem fins lucrativos, que avisa de chuva
forte, alagamento e deslizamento em Juiz de Fora pelo Telegram. Este documento
explica o que ele guarda sobre quem usa, por quê e como apagar. O mesmo texto,
mais curto, aparece no bot em `/privacidade`.

## O que é guardado

| dado | para quê |
|---|---|
| número da conversa do Telegram (chat_id) | mandar os avisos |
| lugares cadastrados: ponto no mapa e o nome dado pela pessoa ("Casa") | saber onde avaliar o risco |
| trajetos: pontos ao longo do caminho, horários, nome | responder "vai chover no trajeto?" |
| preferências: modo dos avisos, avisos pausados, avisos da encosta | respeitar a escolha da pessoa |
| último aviso de cada lugar (nível e hora) | não repetir o mesmo aviso |
| conversa em andamento (só a etapa e o rascunho) | continuar o cadastro |

**Não é guardado**: nome da pessoa (usado só para cumprimentar, a partir da
própria mensagem), telefone, o CEP ou endereço digitado (vira só o ponto no
mapa), o histórico de mensagens.

## Base legal (LGPD, art. 7º)

- I: consentimento. A pessoa inicia a conversa e cadastra os lugares por vontade própria.
- VII: proteção da vida e da incolumidade física. Os avisos existem para tirar
  gente de perto de alagamento e deslizamento.

Localização de casa não é dado sensível pelo art. 5º, II, mas é tratada com o
mesmo cuidado.

## Onde fica e quem vê

- **Cadastros**: `estado.enc` no branch `dados`, cifrado com Fernet (AES-128 +
  HMAC). A chave (`DADOS_CHAVE`) é segredo do GitHub Actions; sem ela o arquivo
  é ilegível, mesmo com o repositório público.
- **`status.json`** (público): só dados de chuva e rio, nenhum dado de pessoa.
- **Painel** (`/painel`, só o administrador): números agregados e lugares por
  apelido (HMAC), sem chat_id, nome, endereço ou coordenada.
- **Fila do webhook** (Cloudflare D1): a mensagem fica lá só até o bot ler,
  depois é apagada.
- **Logs do GitHub Actions** (públicos): passam pelo filtro de
  `src/toro/privacidade.py`, que apaga CEP, números longos (chat_id),
  coordenadas e endereços em URLs, inclusive dentro de erros. Quando é preciso
  identificar alguém num log, aparece um apelido (`#a1b2c3`) que não dá para
  reverter sem o segredo.

## Serviços de terceiros

| serviço | recebe | quando |
|---|---|---|
| Telegram | as mensagens | sempre (é o canal) |
| ViaCEP | o CEP digitado | ao cadastrar por CEP |
| OpenStreetMap Nominatim | o endereço digitado | ao cadastrar por endereço |
| OSRM | pontos de origem e destino | ao cadastrar trajeto |
| Open-Meteo | pontos do trajeto | ao perguntar a previsão do trajeto |

Nenhum deles recebe chat_id, nome ou qualquer coisa que ligue o ponto à pessoa.

## Direitos de quem usa (LGPD, art. 18)

| direito | como |
|---|---|
| saber o que é guardado (acesso) | `/meus_dados` no bot |
| corrigir | `/remover` e `/novo`, `/remover_trajeto` e `/trajeto` |
| apagar tudo (eliminação) e revogar o consentimento | `/apagar_meus_dados`; apaga na hora |
| pausar sem apagar | `/parar` (e `/voltar`) |

## Retenção

Os dados ficam enquanto a pessoa usar, até ela apagar. O histórico do branch
`dados` guarda versões antigas do arquivo cifrado; elas continuam ilegíveis sem
a chave.

## Para quem mantém o código

- Nunca logue `MensagemRecebida`, `Inscrito`, `Local`, `Trajeto`, CEP ou texto
  digitado. Para identificar alguém, use `privacidade.pseudonimo()`.
- Erros HTTP mostram só o servidor (`http.so_o_servidor`), nunca o caminho ou a
  query.
- Novo campo guardado sobre a pessoa? Atualize esta tabela, o `/privacidade` e o
  `/meus_dados`, e garanta que `/apagar_meus_dados` o apaga.
