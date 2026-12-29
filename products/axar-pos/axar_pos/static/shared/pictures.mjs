// Pictures of dishes, for the office and the kitchen. They are drawn on a canvas, so the page's rule "pictures from
// this server only, nothing in-page" stays as it is.

/** Draws the picture ``load()`` answers with (a Blob). Until then, and if it fails, the box says so in words. */
export function pictureBox(load, alt, cls) {
  const box = document.createElement('div'); box.className = `dish-picture ${cls || ''}`.trim(); box.setAttribute('aria-busy', 'true');
  box.ready = load().then((blob) => createImageBitmap(blob)).then((bitmap) => {
    const c = document.createElement('canvas'); c.width = bitmap.width; c.height = bitmap.height;
    c.setAttribute('role', 'img'); c.setAttribute('aria-label', alt); c.getContext('2d').drawImage(bitmap, 0, 0); bitmap.close?.(); box.replaceChildren(c);
  }).catch(() => { box.textContent = 'Pilti ei saanud laadida.'; box.classList.add('lost'); }).finally(() => box.removeAttribute('aria-busy'));
  return box;
}

/** Keeps the pictures already seen: a picture never changes under its number. */
export function pictureStore(fetchOne, keep = 60) {
  const have = new Map();
  return (id, small = false) => {
    const key = `${id}/${small}`;
    if (!have.has(key)) {
      if (have.size >= keep) have.delete(have.keys().next().value);
      const p = fetchOne(id, small); have.set(key, p); p.catch(() => have.delete(key));
    }
    return have.get(key);
  };
}

const asBase64 = async (blob) => {
  const bytes = new Uint8Array(await blob.arrayBuffer()); let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
};

async function jpeg(bitmap, side, most) {
  const k = Math.min(1, side / Math.max(bitmap.width, bitmap.height)); const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(bitmap.width * k)); c.height = Math.max(1, Math.round(bitmap.height * k));
  const g = c.getContext('2d'); g.fillStyle = 'white'; g.fillRect(0, 0, c.width, c.height); g.drawImage(bitmap, 0, 0, c.width, c.height);
  for (const q of [0.85, 0.7, 0.5, 0.3]) {
    const blob = await new Promise((done) => { c.toBlob(done, 'image/jpeg', q); });
    if (blob && blob.size <= most) return blob;
  }
  throw new Error('Pilt on liiga suur. Vali teine pilt.');
}

/** A photo of any size from a phone, made small enough here: what goes to the server is a JPEG and a small copy for lists. */
export async function shrink(file) {
  let bitmap;
  try { bitmap = await createImageBitmap(file); } catch { throw new Error('Seda faili ei saa pildina avada. Vali JPEG- või PNG-pilt.'); }
  try { return { content_b64: await asBase64(await jpeg(bitmap, 1600, 1_500_000)), thumb_b64: await asBase64(await jpeg(bitmap, 320, 100_000)) }; }
  finally { bitmap.close?.(); }
}
