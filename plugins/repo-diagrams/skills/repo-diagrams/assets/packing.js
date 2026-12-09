// Bottom-left strip packing on the same column and 4px row tracks as CSS Grid.
function packedHeight(cards, columns) {
  const boxes = [];
  let height = 0;
  for (const card of cards) {
    let bestY = Infinity, bestX = 0;
    for (let x = 0; x <= columns - card.cols; x++) {
      let y = 0;
      for (const box of boxes) {
        if (y + card.rows <= box.top) break;
        if (x < box.right && box.left < x + card.cols) y = Math.max(y, box.bottom);
      }
      if (y < bestY) { bestY = y; bestX = x; }
      if (!bestY) break;
    }
    const bottom = bestY + card.rows;
    const box = {top:bestY, bottom, left:bestX, right:bestX + card.cols};
    const next = boxes.findIndex(other => other.top > bestY);
    boxes.splice(next < 0 ? boxes.length : next, 0, box);
    height = Math.max(height, bottom);
  }
  return height;
}

function packingOrder(cards, columns) {
  let best = cards, height = packedHeight(cards, columns);
  for (const compare of [
    (a,b) => b.rows - a.rows,
    (a,b) => b.cols - a.cols || b.rows - a.rows,
    (a,b) => b.cols * b.rows - a.cols * a.rows,
  ]) {
    const order = cards.slice().sort(compare);
    const candidate = packedHeight(order, columns);
    if (candidate < height) { best = order; height = candidate; }
  }
  return best;
}

if ('ResizeObserver' in window) {
  for (const grid of document.querySelectorAll('.diagram-grid')) {
    if (grid.children.length < 2) continue;
    const gutter = parseFloat(getComputedStyle(grid).getPropertyValue('--gutter'));
    function pack() {
      const tracks = getComputedStyle(grid).gridTemplateColumns.split(' ').map(parseFloat).filter(n => n > 0);
      if (tracks.length < 2) return;
      const cards = Array.from(grid.children, element => {
        const {width, height} = element.getBoundingClientRect();
        return {element, cols:Math.round((width + gutter) / (tracks[0] + gutter)), rows:Math.ceil((height + gutter) / 4)};
      });
      packingOrder(cards, tracks.length).forEach(({element, rows}, rank) => {
        element.style.setProperty('--rows', rows);
        element.style.setProperty('--rank', rank);
      });
      grid.classList.add('packed');
    }
    const observer = new ResizeObserver(pack);
    observer.observe(grid);
    for (const card of grid.children) observer.observe(card, {box:'border-box'});
  }
}
