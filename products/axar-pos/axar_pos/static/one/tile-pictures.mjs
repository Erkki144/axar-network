// The dish's photo on its button. The words stand on a dark foot of the picture, so they read on any photo.
//
// A button is as high as it will be from the start: a picture that arrives moves nothing under the finger. Pictures
// are asked for only when their button comes near the screen, two at a time, so that a sale never waits behind them.

const AT_ONCE = 2;
const KEEP = 400;

/** ``fetchOne(id)`` answers with a Blob. A picture never changes under its number. */
export function createTilePictures(fetchOne) {
  const have = new Map();                                     // number → its drawn-ready picture
  const asked = new Set(); const line = []; let busy = 0;
  let near = null;

  function show(tile) {
    const bitmap = have.get(tile.dataset.picture);
    if (!bitmap || tile.classList.contains('has-photo')) return;
    const c = document.createElement('canvas'); c.className = 'tile-photo'; c.setAttribute('aria-hidden', 'true');
    c.width = bitmap.width; c.height = bitmap.height; c.getContext('2d').drawImage(bitmap, 0, 0);
    tile.prepend(c); tile.classList.add('has-photo');
  }
  async function next() {
    if (busy >= AT_ONCE || !line.length) return;
    const id = line.shift(); busy += 1;
    try {
      const bitmap = await createImageBitmap(await fetchOne(id));
      if (have.size >= KEEP) { const [old, b] = have.entries().next().value; have.delete(old); b.close?.(); }
      have.set(id, bitmap);
      document.querySelectorAll(`.product[data-picture="${CSS.escape(id)}"]`).forEach(show);
    } catch { /* the coloured button does as well; asked again when the menu is drawn anew */ }
    finally { asked.delete(id); busy -= 1; next(); }
  }
  function want(id) { if (have.has(id) || asked.has(id)) return; asked.add(id); line.push(id); next(); }

  return {
    /** Before the first button of a menu drawn anew. */
    start() {
      near?.disconnect(); line.splice(0).forEach((id) => asked.delete(id));
      near = new IntersectionObserver((seen) => seen.forEach((x) => {
        if (x.isIntersecting) { near.unobserve(x.target); want(x.target.dataset.picture); }
      }), { rootMargin: '200px' });
    },
    put(tile, id) { tile.dataset.picture = id; if (have.has(id)) show(tile); else near?.observe(tile); },
  };
}
