import type { Report } from "./types";

const LEGACY_COLUMNS = ["Date", "Amount", "Memo"];

function formatLegacyRow(row: Report["rows"][number]): string[] {
  return [row.date.slice(0, 10), (row.amountCents / 100).toFixed(2), row.memo ?? ""];
}

const COLUMNS = ["date", "amount", "currency", "memo"];

function formatRow(row: Report["rows"][number]): string[] {
  return [row.date, (row.amountCents / 100).toFixed(2), row.currency, row.memo ?? ""];
}

function escape(cell: string): string {
  return /[",\n]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell;
}

export function toCsv(report: Report): string {
  const lines = [COLUMNS, ...report.rows.map(formatRow)];
  return lines.map((cells) => cells.map(escape).join(",")).join("\n");
}
