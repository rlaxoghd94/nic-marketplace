import { createServer } from "node:http";
import { products } from "@shop/catalog";

export function listProducts(request, response) {
  if (request.method === "GET" && request.url === "/api/products") {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify(products));
    return;
  }
  response.writeHead(404).end();
}

createServer(listProducts).listen(3001, "127.0.0.1");
