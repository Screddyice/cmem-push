import type { InvoiceStore } from "./store";

export interface Invoice {
  id: string;
  dueDate: string; // YYYY-MM-DD, UTC
  paidAt: string | null;
}

export function isOverdue(invoice: Invoice, now: Date): boolean {
  if (invoice.paidAt) return false;
  return new Date(`${invoice.dueDate}T00:00:00Z`) < now;
}

export class OverdueService {
  constructor(private store: InvoiceStore) {}

  async overdueFor(orgId: string, now = new Date()): Promise<Invoice[]> {
    const open = await this.store.openInvoices(orgId);
    return open.filter((inv) => isOverdue(inv, now));
  }
}
