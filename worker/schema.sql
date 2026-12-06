-- Fila de mensagens do Telegram recebidas pelo webhook, esperando o bot (GitHub Actions).
CREATE TABLE IF NOT EXISTS atualizacoes (
  update_id   INTEGER PRIMARY KEY,
  payload     TEXT    NOT NULL,
  recebido_em TEXT    NOT NULL
);

-- Estado do vigia (cron): último relato do Python, último disparo, contagem do mês.
CREATE TABLE IF NOT EXISTS vigia (
  chave TEXT PRIMARY KEY,
  valor TEXT NOT NULL
);
