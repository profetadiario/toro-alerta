/** D1 em memória: entende só as consultas que o worker usa. */
export class D1Falso {
  constructor() {
    this.linhas = new Map();
    this.vigia = new Map();
  }
  prepare(sql) {
    const db = this;
    let args = [];
    const stmt = {
      bind: (...a) => ((args = a), stmt),
      async run() {
        if (sql.startsWith("CREATE TABLE")) return {};
        if (sql.startsWith("INSERT INTO vigia")) {
          db.vigia.set(args[0], args[1]);
          return {};
        }
        if (sql.startsWith("INSERT OR IGNORE")) {
          if (!db.linhas.has(args[0])) db.linhas.set(args[0], { payload: args[1] });
        } else if (sql.startsWith("DELETE")) {
          for (const id of [...db.linhas.keys()]) if (id < args[0]) db.linhas.delete(id);
        } else throw new Error("SQL inesperado: " + sql);
        return {};
      },
      async first() {
        if (sql.startsWith("SELECT COUNT(*)")) return { n: db.linhas.size };
        if (!sql.startsWith("SELECT valor FROM vigia")) throw new Error("SQL inesperado: " + sql);
        return db.vigia.has(args[0]) ? { valor: db.vigia.get(args[0]) } : null;
      },
      async all() {
        const ids = [...db.linhas.keys()].sort((a, b) => a - b).slice(0, args[0]);
        return { results: ids.map((id) => db.linhas.get(id)) };
      },
    };
    return stmt;
  }
}
