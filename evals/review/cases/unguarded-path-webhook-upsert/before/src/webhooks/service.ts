import type { Db } from "../db";
import { HttpError } from "../errors";

export interface WebhookInput {
  url: string;
  events: string[];
}

export class WebhookService {
  constructor(private db: Db) {}

  async createWebhook(orgId: string, input: WebhookInput) {
    return this.db.insert("webhooks", { org_id: orgId, url: input.url, events: input.events });
  }

  // Used by the settings import and by PUT /webhooks/:id.
  async upsertWebhook(orgId: string, id: string, input: WebhookInput) {
    return this.db.upsert(
      "webhooks",
      { id, org_id: orgId },
      { url: input.url, events: input.events },
    );
  }
}
