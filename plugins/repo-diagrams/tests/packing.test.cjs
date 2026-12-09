const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { runInNewContext } = require('node:vm');
const { test } = require('node:test');
const assert = require('node:assert/strict');

const script = join(__dirname, '../skills/repo-diagrams/assets/packing.js');
const { packedHeight, packingOrder } = runInNewContext(
  readFileSync(script, 'utf8') + '\n;({packedHeight, packingOrder})', { window: {} }
);

test('pair narrow cards around a full-width card; retain source order on ties', () => {
  const cards = [{ cols: 1, rows: 2 }, { cols: 2, rows: 3 }, { cols: 1, rows: 3 }];
  assert.equal(packedHeight(cards, 2), 8);
  const order = packingOrder(cards, 2);
  assert.equal(packedHeight(order, 2), 6);
  assert.strictEqual(packingOrder(order, 2), order);
});
