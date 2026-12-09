import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class InvoiceStore:
    def __init__(self, database):
        self.database = database
        with sqlite3.connect(database) as connection:
            schema = Path(__file__).with_name("schema.sql").read_text()
            connection.executescript(schema)

    def list_invoices(self):
        with sqlite3.connect(self.database) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT invoice.id, customer.name, invoice.amount_cents "
                "FROM invoice JOIN customer ON customer.id = invoice.customer_id "
                "ORDER BY invoice.id"
            )
            return [dict(row) for row in rows]


class InvoiceHandler(BaseHTTPRequestHandler):
    store: InvoiceStore

    def do_GET(self):
        if self.path != "/invoices":
            self.send_error(404)
            return
        body = json.dumps(self.store.list_invoices()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    InvoiceHandler.store = InvoiceStore(os.environ.get("BILLING_DB", "billing.sqlite"))
    ThreadingHTTPServer(("0.0.0.0", 8080), InvoiceHandler).serve_forever()
