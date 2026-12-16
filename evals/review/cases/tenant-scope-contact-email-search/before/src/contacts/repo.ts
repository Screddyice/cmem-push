import type { Db } from "../db";

export interface Contact {
  id: string;
  orgId: string;
  name: string;
  email: string;
}

export class ContactRepo {
  constructor(private db: Db) {}

  async list(orgId: string, limit = 50): Promise<Contact[]> {
    return this.db.query<Contact>(
      'SELECT id, org_id AS "orgId", name, email FROM contacts WHERE org_id = $1 ORDER BY name LIMIT $2',
      [orgId, limit],
    );
  }

  async get(orgId: string, id: string): Promise<Contact | null> {
    const rows = await this.db.query<Contact>(
      'SELECT id, org_id AS "orgId", name, email FROM contacts WHERE org_id = $1 AND id = $2',
      [orgId, id],
    );
    return rows[0] ?? null;
  }
}
