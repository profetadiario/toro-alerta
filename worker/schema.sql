-- Fila de mensagens do Telegram recebidas pelo webhook, esperando o bot (GitHub Actions).
CREATE TABLE IF NOT EXISTS atualizacoes (
  update_id   INTEGER PRIMARY KEY,
  payload     TEXT    NOT NULL,
  recebido_em TEXT    NOT NULL
);
