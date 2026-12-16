def render_footer(invoice):
    lines = [f"Invoice {invoice['number']}", f"Due {invoice['due_date']}"]
    return "\n".join(lines)
