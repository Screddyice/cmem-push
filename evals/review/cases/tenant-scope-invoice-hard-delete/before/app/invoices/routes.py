from app.http import route
from app.invoices import service


@route("GET", "/invoices/<int:invoice_id>")
def show(request, invoice_id):
    return service.get_invoice(request.db, request.user, invoice_id)


@route("POST", "/invoices/<int:invoice_id>/archive")
def archive(request, invoice_id):
    return service.archive_invoice(request.db, request.user, invoice_id)
