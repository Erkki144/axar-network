import sys, time, pathlib
sys.path.insert(0, "tests_e2e")
from conftest import Server
from test_cashier_ui import open_drawer, add, wait_quote
from playwright.sync_api import sync_playwright
OUT = pathlib.Path(sys.argv[1])
tmp = OUT / "db2"; tmp.mkdir(parents=True, exist_ok=True)
srv = Server(tmp)
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width":1024,"height":768})
        p = ctx.new_page()
        errs=[]; p.on("pageerror", lambda e: errs.append(str(e)))
        p.route("**/api/**", lambda r: r.abort())
        p.goto(f"{srv.base}/one/")
        p.wait_for_timeout(1500)
        t=time.time(); p.click("text=Proovi uuesti"); p.wait_for_timeout(1500)
        print("A3 retry while down:", p.locator("#view-root").inner_text()[:200].replace("\n"," | "))
        for tab in ["Lauad","Köök","Väljastus","Vahetus"]:
            p.click(f"nav >> text={tab}") if p.locator(f"nav >> text={tab}").count() else p.click(f"text={tab}")
            p.wait_for_timeout(800)
            print("tab", tab, "->", p.locator("#view-root").inner_text()[:160].replace("\n"," | "))
        p.screenshot(path=str(OUT/"A4-tab-down.png"))
        p.unroute("**/api/**")
        p.click("text=Kiirmüük"); p.wait_for_timeout(1500)
        print("after back + Kiirmüük tap:", p.locator("#product-grid .product").count(), p.locator("#view-root").inner_text()[:120].replace("\n"," | "))
        p.reload(); p.wait_for_selector("#product-grid .product")
        # D: server drops mid-session in express mode
        open_drawer(p); add(p,"Kohv"); wait_quote(p)
        p.route("**/api/**", lambda r: r.abort())
        add(p,"Kohv"); p.wait_for_timeout(1500)
        print("D quote-state:", p.locator("#quote-state").inner_text(), "| pill:", p.locator("#net-status").inner_text(), "| pay disabled:", p.locator("#pay-button").is_disabled())
        p.screenshot(path=str(OUT/"D-down.png"))
        p.unroute("**/api/**")
        p.wait_for_timeout(12000)
        print("D after 12s back, no taps: quote-state:", p.locator("#quote-state").inner_text(), "| pill:", p.locator("#net-status").inner_text(), "| pay disabled:", p.locator("#pay-button").is_disabled())
        p.screenshot(path=str(OUT/"D-back.png"))
        print("errors", errs)
        b.close()
finally:
    srv.stop()
