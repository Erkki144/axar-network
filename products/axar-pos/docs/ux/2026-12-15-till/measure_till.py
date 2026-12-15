"""UX gate (#60, owner 15.12): measure the real till sale view at 4 viewports.
Run from products/axar-pos:  python <this> <outdir>"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "tests_e2e")
from conftest import Server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
VIEWS = {"1024x768": (1024, 768), "1280x800": (1280, 800), "1920x1080": (1920, 1080), "mobile-390x844": (390, 844)}

MEASURE = r"""(minTarget) => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && !e.closest('[hidden]'); };
  const label = (e) => (e.getAttribute('aria-label') || e.innerText || e.value || e.id || e.className || '').trim().replace(/\s+/g, ' ').slice(0, 50);
  const ctrls = [...document.querySelectorAll('button, [role=button], a[href], input:not([type=hidden]), select, textarea')].filter(vis);
  const small = ctrls.map((e) => { const r = e.getBoundingClientRect(); return { el: label(e), w: Math.round(r.width), h: Math.round(r.height) }; })
    .filter((x) => x.w < minTarget || x.h < minTarget);
  const unnamed = ctrls.filter((e) => e.matches('button,[role=button]') && !label(e)).length;
  const rgb = (s) => { const m = s.match(/[\d.]+/g); return m ? m.map(Number) : [0, 0, 0, 0]; };
  const lum = ([r, g, b]) => { const f = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const bgOf = (e) => { for (let n = e; n; n = n.parentElement) { const c = rgb(getComputedStyle(n).backgroundColor); if ((c[3] ?? 1) > 0.5) return c; } return [255, 255, 255]; };
  const lowContrast = [];
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e) || ![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    const cs = getComputedStyle(e); const fg = rgb(cs.color); const bg = bgOf(e);
    const [a, b] = [lum(fg), lum(bg)]; const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const large = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.66 && Number(cs.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) lowContrast.push({ el: label(e), ratio: Math.round(ratio * 100) / 100, size: cs.fontSize });
  }
  return { controls: ctrls.length, small_targets: small, unnamed_buttons: unnamed, low_contrast: lowContrast,
           horizontal_scroll: document.documentElement.scrollWidth > innerWidth,
           page_height: document.documentElement.scrollHeight, viewport_h: innerHeight };
}"""

tmp = Path(tempfile.mkdtemp())
srv = Server(tmp)
report = {}
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for name, (w, h) in VIEWS.items():
            ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=1, has_touch=w < 500)
            p = ctx.new_page()
            p.goto(f"{srv.base}/one/")
            p.wait_for_selector("#product-grid .product")
            r = {"empty": p.evaluate(MEASURE, 48)}
            p.screenshot(path=str(OUT / f"till-{name}-1-empty.png"))
            for prod in ("Kohv", "Päevasupp"):
                p.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {prod},"]').click()
            p.wait_for_timeout(600)
            r["basket"] = p.evaluate(MEASURE, 48)
            p.screenshot(path=str(OUT / f"till-{name}-2-basket.png"))
            report[name] = r
            ctx.close()
        b.close()
finally:
    srv.stop()
(OUT / "measure.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
for v, r in report.items():
    for k, m in r.items():
        print(v, k, "controls", m["controls"], "small<48", len(m["small_targets"]), "lowcontrast", len(m["low_contrast"]),
              "unnamed", m["unnamed_buttons"], "hscroll", m["horizontal_scroll"], "h", m["page_height"], "/", m["viewport_h"])
