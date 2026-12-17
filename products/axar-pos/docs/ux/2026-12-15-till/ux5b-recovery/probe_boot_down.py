import sys, time, pathlib
sys.path.insert(0, "tests_e2e")
from conftest import Server
from playwright.sync_api import sync_playwright
OUT = pathlib.Path(sys.argv[1])
tmp = OUT / "db"; tmp.mkdir(parents=True, exist_ok=True)
srv = Server(tmp)
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width":1024,"height":768})
        p = ctx.new_page()
        errs=[]; p.on("pageerror", lambda e: errs.append(str(e)))
        # A: boot with API down
        p.route("**/api/**", lambda r: r.abort())
        p.goto(f"{srv.base}/one/")
        p.wait_for_timeout(2500)
        p.screenshot(path=str(OUT/"A-boot-down.png"))
        print("A body:", p.locator("body").inner_text()[:600].replace("\n"," | "))
        print("A buttons:", p.locator("button:visible").all_inner_texts()[:20])
        # A2: API comes back: does it recover without reload?
        p.unroute("**/api/**")
        p.wait_for_timeout(6000)
        print("A2 products:", p.locator("#product-grid .product").count(), "pill:", p.locator("#net-status").inner_text())
        p.screenshot(path=str(OUT/"A2-after-back.png"))
        print("errors", errs)
        b.close()
finally:
    srv.stop()
