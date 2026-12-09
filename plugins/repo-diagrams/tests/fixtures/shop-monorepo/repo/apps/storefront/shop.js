import { formatPrice } from "@shop/catalog";

const state = { status: "idle", products: [] };

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function Navigation() {
  const nav = document.createElement("nav");
  for (const [route, title] of [["#/", "Catalog"], ["#/about", "About"]]) {
    const link = element("a", title);
    link.href = route;
    nav.append(link, " ");
  }
  return nav;
}

function ProductList() {
  const list = document.createElement("ul");
  for (const { name, cents } of state.products) {
    list.append(element("li", name + " — $" + formatPrice(cents)));
  }
  return list;
}

function CatalogPage() {
  if (state.status === "ready") return ProductList();
  return element("p", state.status === "failed" ? "Catalog unavailable" : "Loading…");
}

function AboutPage() {
  return element("p", "A small stationery shop.");
}

function ShopApp() {
  const page = location.hash === "#/about" ? AboutPage() : CatalogPage();
  document.querySelector("#app").replaceChildren(Navigation(), page);
}

async function loadCatalog() {
  state.status = "loading";
  ShopApp();
  try {
    const response = await fetch("/api/products");
    if (!response.ok) throw new Error("Catalog request failed");
    state.products = await response.json();
    state.status = "ready";
  } catch {
    state.status = "failed";
  }
  ShopApp();
}

addEventListener("hashchange", ShopApp);
loadCatalog();
