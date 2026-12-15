import sys, tempfile
from pathlib import Path
sys.path.insert(0, "tests_e2e")
from conftest import Server
from playwright.sync_api import sync_playwright
PRODS = sys.argv[2].split(",")
srv = Server(Path(tempfile.mkdtemp()))
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for w, h in [(1024, 768), (1280, 800), (1366, 768), (1920, 1080), (390, 844)]:
            p = b.new_page(viewport={"width": w, "height": h})
            p.goto(f"{srv.base}/one/"); p.wait_for_selector("#product-grid .product")
            if p.locator("#open-drawer").is_visible(): p.click("#open-drawer"); p.fill("#float-input", "50,00"); p.click("#confirm-open-drawer"); p.wait_for_timeout(400)
            for prod in PRODS:
                p.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {prod},"]').click()
            p.wait_for_timeout(500)
            sy = p.evaluate("scrollY"); info = p.evaluate("""() => [...document.querySelectorAll('button')].filter(b => /^(Sularaha|Kaart|Jaga arve|Maksa)/.test(b.innerText.trim()) && b.offsetParent)
              .map(b => { const r = b.getBoundingClientRect(); return `${b.id||''}:${b.innerText.trim().slice(0,20)} top=${Math.round(r.top)} bottom=${Math.round(r.bottom)} h=${Math.round(r.height)} inView=${r.bottom <= innerHeight && r.top >= 0}`; })""")
            print(f"{w}x{h} scrollY={sy}", [i.replace(chr(10)," ") for i in info if i.startswith(("pay","mini"))])
            p.screenshot(path=f"{sys.argv[1]}/till-{w}x{h}-4-open-basket.png")
            if (w, h) == (1024, 768):
                p.evaluate("window.scrollTo(0, document.body.scrollHeight)"); p.screenshot(path=f"{sys.argv[1]}/till-1024x768-3-open-scrolled.png")
        b.close()
finally:
    srv.stop()
