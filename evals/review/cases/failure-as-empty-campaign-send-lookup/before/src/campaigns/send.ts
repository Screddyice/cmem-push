import { suppressionClient } from "../clients/suppression";
import { mailer } from "../clients/mailer";
import type { Campaign, Recipient } from "./types";

async function loadSuppressed(orgId: string): Promise<Set<string>> {
  const emails = await suppressionClient.list(orgId);
  return new Set(emails.map((e) => e.toLowerCase()));
}

export async function sendCampaign(campaign: Campaign, recipients: Recipient[]): Promise<number> {
  const suppressed = await loadSuppressed(campaign.orgId);
  let sent = 0;
  for (const r of recipients) {
    if (suppressed.has(r.email.toLowerCase())) continue;
    await mailer.send({ to: r.email, subject: campaign.subject, html: campaign.html });
    sent += 1;
  }
  return sent;
}
