"""Scratch git repositories for the fixture home: `build(home)` gives the copy of the fixture home at `home` real
`api` and `web` repositories whose topic branches carry the changes the fixture's reports talk about, and points
the reports' `head` at real commits. Used by the tests and by make_mock.py, so the sample diffs in ui/mock are what
the server read from git, not hand-written."""
import os
import re
import subprocess


def git(repo, *args):
    out = subprocess.run(["git", "-C", repo, "-c", "user.name=factory", "-c", "user.email=factory@example.com",
                          "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True,
                         env=dict(os.environ, GIT_AUTHOR_DATE="2026-12-14T08:00:00Z",
                                  GIT_COMMITTER_DATE="2026-12-14T08:00:00Z"))
    return out.stdout.strip()


def write(repo, files):
    for rel, text in files.items():
        full = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)


def commit(repo, message, files):
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


RETRY_BASE = """\
import { provider } from "./provider";
import { PaymentError } from "./errors";
import type { Order } from "../orders/types";

// Charges an order once. A failure is final: the shopper starts over.
export async function chargeOrder(order: Order) {
  const res = await provider.charge(order);
  if (!res.ok) throw new PaymentError(res);
  return res;
}

export function describeFailure(err: PaymentError) {
  switch (err.code) {
    case "card_declined":
      return "Your card was declined.";
    case "insufficient_funds":
      return "The card has insufficient funds.";
    default:
      return "The payment could not be completed.";
  }
}
"""

RETRY_NEW = """\
import { provider } from "./provider";
import { PaymentError } from "./errors";
import { idempotencyKey } from "./idempotency";
import type { Order } from "../orders/types";

export const MAX_ATTEMPTS = 3;
const backoff = (n: number) => 1000 * 2 ** (n - 1);
const sleep = (ms: number) => new Promise((done) => setTimeout(done, ms));

export function describeFailure(err: PaymentError) {
  switch (err.code) {
    case "card_declined":
      return "Your card was declined.";
    case "insufficient_funds":
      return "The card has insufficient funds.";
    case "retry_limit":
      return "We could not complete the payment after three tries.";
    default:
      return "The payment could not be completed.";
  }
}

// How many retries the shopper has left, for the checkout page.
export function attemptsLeft(attempt: number) {
  return Math.max(0, MAX_ATTEMPTS - attempt);
}

function retryLater(order: Order, key: string) {
  // The provider may still finish the first call: ask again with the same key.
  return provider.charge(order, key);
}

// Retries a failed card payment up to MAX_ATTEMPTS times, with backoff.
// The idempotency key is stored before the provider is called, so that a
// retry from another tab charges once.
//
// Throws PaymentError with code "retry_limit" when it gives up.
export async function retryPayment(order: Order, attempt = 1) {
  const key = await idempotencyKey(order);
  const res = await provider.charge(order, key);
  if (res.ok) return res;
  if (res.timedOut) return retryLater(order, key);
  if (attempt >= MAX_ATTEMPTS) {
    throw new PaymentError({ ...res, code: "retry_limit" });
  }
  await sleep(backoff(attempt));
  return retryPayment(order, attempt + 1);
}

// POST /payments/:id/retry
export async function retryHandler(req: Request, orders: OrderStore) {
  const order = await orders.find(req.params.id);
  if (!order) return { status: 404 };
  if (order.paid) return { status: 409, body: { reason: "already_paid" } };
  // Hold the order while the retries run, and let it go if they take too
  // long: a second shopper session must not start a parallel retry on the
  // same order.
  const timer = setTimeout(() => orders.release(order.id), 30_000);
  try {
    const res = await retryPayment(order);
    return { status: 200, body: { status: res.status, attemptsLeft: 0 } };
  } catch (err) {
    return { status: 402, body: { reason: describeFailure(err as PaymentError) } };
  }
}
"""

IDEMPOTENCY_V1 = """\
import { db } from "../db";
import type { Order } from "../orders/types";

const TTL_HOURS = 24;

// One key per order: every retry of the same order reuses it.
export async function idempotencyKey(order: Order) {
  const found = await db.keys.find(order.id);
  if (found) return found.key;
  return `pay_${order.id}_${Date.now()}`;
}
"""

IDEMPOTENCY_V2 = """\
import { db } from "../db";
import type { Order } from "../orders/types";

const TTL_HOURS = 24;

function expiry() {
  return new Date(Date.now() + TTL_HOURS * 3600 * 1000);
}

// One key per order: every retry of the same order reuses it. The key is
// written before the caller reaches the provider, so two tabs that retry at
// the same moment read the same key.
export async function idempotencyKey(order: Order) {
  const found = await db.keys.find(order.id);
  if (found) return found.key;
  const key = `pay_${order.id}_${Date.now()}`;
  // insertIfAbsent: the first writer wins, the second reads the winner's key.
  await db.keys.insertIfAbsent(order.id, key, expiry());
  return (await db.keys.find(order.id)).key;
}
"""

BANNER = """\
import { Banner } from "../components/Banner";
import { useRetry } from "./useRetry";

type Props = { paymentId: string; reason: string };

// Shown on the checkout page when a card payment failed.
export function RetryBanner({ paymentId, reason }: Props) {
  const { retry, retrying, attempt, failed } = useRetry(paymentId);
  return (
    <Banner tone={failed ? "error" : "warning"}>
      <p>{failed ? "We could not complete the payment." : reason}</p>
      {!failed && <small>Try {attempt + 1} of 3</small>}
      <button onClick={retry} disabled={retrying || failed}>
        {retrying ? "Retrying" : "Try again"}
      </button>
    </Banner>
  );
}
"""

USE_RETRY = """\
import { useState } from "react";
import { api } from "../api";

export function useRetry(paymentId: string) {
  const [retrying, setRetrying] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);

  async function retry() {
    setRetrying(true);
    const res = await api.post(`/payments/${paymentId}/retry`);
    setRetrying(false);
    setAttempt((n) => n + 1);
    if (res.status !== 200 && res.body.attemptsLeft === 0) setFailed(true);
  }

  return { retry, retrying, attempt, failed };
}
"""

RETRY_TEST = """\
import { describe, expect, it, vi } from "vitest";
import { retryPayment, MAX_ATTEMPTS } from "../../src/payments/retry";
import { provider } from "../../src/payments/provider";

describe("retryPayment", () => {
  it("retries a declined card up to the limit", async () => {
    const charge = vi.spyOn(provider, "charge").mockResolvedValue({ ok: false });
    await expect(retryPayment(order())).rejects.toThrow();
    expect(charge).toHaveBeenCalledTimes(MAX_ATTEMPTS);
  });

  it("waits 1s, 2s and 4s between tries", async () => {
    const waits = await recordWaits(() => retryPayment(order()));
    expect(waits).toEqual([1000, 2000]);
  });

  it("charges once when two tabs retry together", async () => {
    const charge = vi.spyOn(provider, "charge").mockResolvedValue({ ok: true });
    await Promise.all([retryPayment(order()), retryPayment(order())]);
    expect(new Set(charge.mock.calls.map((c) => c[1])).size).toBe(1);
  });
});
"""

FACETS_BASE = """\
import { index } from "./index";
import type { Query, Result } from "./types";

export async function search(query: Query): Promise<Result> {
  const hits = await index.find(query);
  return { hits, total: hits.length };
}
"""

FACETS_NEW = """\
import { index } from "./index";
import type { Facets, Query, Result } from "./types";

const PRICE_BANDS = [25, 50, 100, 250];

function band(price: number) {
  const top = PRICE_BANDS.find((limit) => price < limit);
  return top ? `under-${top}` : "over-250";
}

// Counts per brand, price band and rating over the hits that the other
// active filters leave, so a count is what the shopper gets by choosing it.
export function countFacets(hits: Hit[], query: Query): Facets {
  const count = (key: (h: Hit) => string, skip: keyof Query) => {
    const rest = hits.filter((h) => matches(h, { ...query, [skip]: undefined }));
    return tally(rest.map(key));
  };
  return {
    brand: count((h) => h.brand, "brand"),
    price: count((h) => band(h.price), "price"),
    rating: count((h) => String(Math.floor(h.rating)), "rating"),
  };
}

export async function search(query: Query): Promise<Result> {
  const all = await index.find({ text: query.text });
  const hits = all.filter((h) => matches(h, query));
  return { hits, total: hits.length, facets: countFacets(all, query) };
}
"""

INDEX_BASE = """\
import { db } from "../db";

export const index = {
  find: (query) => db.products.search(query),
  rebuild: () => db.products.reindexAll(),
};

export async function onProductChanged(e: ProductChanged) {
  await index.rebuild();
}
"""

INDEX_NEW = """\
import { db } from "../db";

export const index = {
  find: (query) => db.products.search(query),
  rebuild: () => db.products.reindexAll(),
  reindex: (ids: string[]) => db.products.reindex(ids),
};

// Reindex only the product whose brand changed: a full rebuild per edit
// made brand changes take minutes to reach the facets.
export async function onProductChanged(e: ProductChanged) {
  if (!e.changed.includes("brand")) return;
  await index.reindex([e.productId]);
}
"""


def build(home):
    """Create <home>/api and <home>/web with a `main` branch and the two topic branches. Returns
    {(topic, attempt): {repo: commit}} for the attempts whose reports were pointed at real commits."""
    api, web = os.path.join(home, "api"), os.path.join(home, "web")
    for repo in (api, web):
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
    commit(api, "base", {"api/src/payments/retry.ts": RETRY_BASE, "api/src/search/facets.ts": FACETS_BASE,
                         "api/src/search/index.ts": INDEX_BASE,
                         "api/README.md": "# api\n\n## Payments\n\nA failed payment is final.\n"})
    commit(web, "base", {"web/src/checkout/CheckoutPage.tsx":
                         "export function CheckoutPage() {\n  return <PayButton />;\n}\n"})
    heads = {}
    # The fixture's reports point at these lines: keep the sample code and the reports in step.
    assert "res.timedOut" in RETRY_NEW.splitlines()[41] and "setTimeout" in RETRY_NEW.splitlines()[57]
    assert "insertIfAbsent" in IDEMPOTENCY_V2.splitlines()[17] and "attempt + 1" in BANNER.splitlines()[11]

    git(api, "switch", "-q", "-c", "factory/checkout-retry")
    commit(api, "factory(t1): retry endpoint", {"api/src/payments/retry.ts": RETRY_NEW})
    commit(api, "factory(t2): idempotency key", {"api/src/payments/idempotency.ts": IDEMPOTENCY_V1})
    a1 = commit(api, "factory(t4): payment tests", {"api/test/payments/retry.test.ts": RETRY_TEST})
    commit(api, "factory(t2): store the key before the provider call",
           {"api/src/payments/idempotency.ts": IDEMPOTENCY_V2})
    a2 = commit(api, "factory(simplify): readme", {"api/README.md":
                "# api\n\n## Payments\n\nA failed card payment can be retried three times.\n"})
    git(web, "switch", "-q", "-c", "factory/checkout-retry")
    w1 = commit(web, "factory(t3): retry banner", {
        "web/src/checkout/RetryBanner.tsx": BANNER, "web/src/checkout/useRetry.ts": USE_RETRY,
        "web/src/checkout/CheckoutPage.tsx":
        "import { RetryBanner } from \"./RetryBanner\";\n\nexport function CheckoutPage({ payment }) {\n"
        "  return (\n    <>\n      {payment.failed && <RetryBanner paymentId={payment.id} reason={payment.reason} />}\n"
        "      <PayButton />\n    </>\n  );\n}\n"})
    heads[("checkout-retry", 1)] = {"api": a1, "web": w1}
    heads[("checkout-retry", 2)] = {"api": a2, "web": w1}

    git(api, "switch", "-q", "main")
    git(api, "switch", "-q", "-c", "factory/search-facets")
    commit(api, "factory(t1): facet counts", {"api/src/search/facets.ts": FACETS_NEW})
    commit(api, "factory(t2): reindex one product", {"api/src/search/index.ts": INDEX_NEW})
    git(web, "switch", "-q", "main")
    git(web, "switch", "-q", "-c", "factory/search-facets")
    git(api, "switch", "-q", "main")
    git(web, "switch", "-q", "main")

    # The reports name commits that never existed: point them at the ones just made, keeping each file's mtime.
    for (topic, n), by_repo in heads.items():
        path = os.path.join(home, ".the-factory", topic, "attempts", f"{n}.md")
        stat = os.stat(path)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for repo, sha in by_repo.items():
            tree = git(os.path.join(home, repo), "rev-parse", sha + "^{tree}")
            text = re.sub(rf"^(\| {repo} \| \S+ \| \S+ \|) \S+ \| \S+ \|$", rf"\1 {sha[:12]} | {tree[:12]} |",
                          text, flags=re.M)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    return heads
