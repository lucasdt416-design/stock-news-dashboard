// A stand-in for Cloudflare D1, on Node's own SQLite, with the real migrations applied in order.
// Shared by the account tests. Not a test file itself.
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

class Statement {
  constructor(db, sql, params = []) { this.db = db; this.sql = sql; this.params = params; }
  bind(...params) { return new Statement(this.db, this.sql, params); }
  async first() { return this.db.prepare(this.sql).get(...this.params) ?? null; }
  async all() { return { results: this.db.prepare(this.sql).all(...this.params) }; }
  async run() {
    const info = this.db.prepare(this.sql).run(...this.params);
    return { success: true, meta: { changes: Number(info.changes) } };
  }
}

export function fakeD1() {
  const db = new DatabaseSync(":memory:");
  db.exec("PRAGMA foreign_keys = ON;");
  const folder = join(here, "..", "..", "migrations");
  for (const file of readdirSync(folder).filter((f) => f.endsWith(".sql")).sort()) {
    db.exec(readFileSync(join(folder, file), "utf8"));
  }
  return {
    raw: db,
    prepare(sql) { return new Statement(db, sql); },
    // Like D1, a batch runs all at once in one transaction: nothing else runs in between.
    async batch(statements) {
      db.exec("BEGIN");
      try {
        const out = [];
        for (const s of statements) {
          const info = db.prepare(s.sql).run(...s.params);
          out.push({ success: true, meta: { changes: Number(info.changes) } });
        }
        db.exec("COMMIT");
        return out;
      } catch (e) {
        db.exec("ROLLBACK");
        throw e;
      }
    },
  };
}
