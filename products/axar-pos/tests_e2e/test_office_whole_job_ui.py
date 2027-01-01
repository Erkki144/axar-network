"""Every form of the office is filled as the person does it, and every answer of the server is lost once.

Owner 26.12: faults came out one form at a time. Here each job is done first undisturbed; the rows it adds to the
database are what the job is. Then the same job is done again for every request it sends: once the request never
arrives, once the server has done the work but its answer is lost. The person presses the same button again. In the
end there must be exactly the same rows, no complaint, and nothing typed may have been lost on the way.

The owner works on a computer, the manager of one place (of two) on a phone. ``MOST`` is how many fields and presses
a job may take, from the opened tab to saved."""

from __future__ import annotations

import os
import re
import sqlite3
import time
import uuid
from collections import Counter

import httpx
import pytest
from playwright.sync_api import Error, expect

from axar_pos import auth
from test_refund_limit_ui import owner_token
from test_server_auth import auth_server  # noqa: F401  (fixture)

PW = "office-password-123"
# Written beside the work, not the work itself.
ASIDE = {"alembic_version", "auth_events", "auth_sessions", "outbox_events", "event_inbox", "event_consumers",
         "event_dead_letters", "tenant_counters", "export_queue", "enrollment_codes", "form_answers", "stock_balances"}

QUIET = """(() => { const real = window.fetch; window.busy = 0; window.lastDone = performance.now();
  window.fetch = async (url, o = {}) => {
    if (String(url).includes('/events/stream')) return real(url, o);
    window.busy += 1;
    try {
      const r = await real(url, o);          // only the head of the answer: reading the rest is work as well (CI 27.12)
      for (const m of ['text', 'json', 'blob', 'arrayBuffer']) {
        const read = r[m].bind(r);
        r[m] = async () => { window.busy += 1; try { return await read(); } finally { window.busy -= 1; window.lastDone = performance.now(); } };
      }
      return r;
    } finally { window.busy -= 1; window.lastDone = performance.now(); }
  }; })()"""

TYPED = """() => [...document.querySelectorAll('.office-main input, .office-main select, .office-main textarea')]
  .filter((e) => e.type !== 'file' && e.getClientRects().length).map((e) => (e.tagName === 'SELECT' ? e.selectedOptions[0]?.textContent : e.value)).join(' | ')"""

COMPLAINTS = """() => [...document.querySelectorAll('.office-main .dialog-error, .office-main .error, .office-main [role=alert]')]
  .filter((e) => e.getClientRects().length && e.textContent.trim()).map((e) => e.textContent.trim())"""


class Work:
    """One person at the office, and a count of what the hand does."""

    def __init__(self, browser, srv, role):
        self.srv, self.role, self.hand, self.n = srv, role, 0, 0
        self.head = {"Authorization": f"Bearer {owner_token(srv)}"}
        self.db = srv.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///")
        self.world()
        size = {"width": 1280, "height": 900} if role == "owner" else {"width": 390, "height": 844}
        self.ctx = browser.new_context(viewport=size)
        self.p = self.ctx.new_page()
        self.errors = []
        self.p.on("pageerror", lambda e: self.errors.append(str(e)))
        self.p.on("dialog", lambda d: d.accept())
        self.p.add_init_script(QUIET)
        self.session = None
        self.fault, self.sent, self.wrote = None, [], []
        self.p.route("**/api/v1/**", self._wire)

    # ---------------------------------------------------------- the world: two places, goods in both
    def till_api(self, method, path, body=None):
        return self.api(method, path, body, key=True, head=self.till)

    def api(self, method, path, body=None, ok=(200, 201), key=False, head=None):
        head = {**(head or self.head), **({"Idempotency-Key": str(uuid.uuid4())} if key else {})}
        r = httpx.request(method, self.srv.base + path, headers=head, json=body, timeout=15)
        assert r.status_code in ok, f"{path}: {r.text}"
        return r.json()

    def world(self):
        a = self.api
        self.here = a("GET", "/api/v1/admin/locations")["locations"][0]
        self.there = a("POST", "/api/v1/admin/locations", {"code": "KAUGE", "name": "Aia kohvik"})
        self.wh = next(w["id"] for w in self.here["warehouses"] if w["is_default"])
        self.far = self.there["warehouses"][0]["id"]
        a("POST", "/api/v1/inventory/warehouses", {"location_id": self.here["id"], "code": "KYLM", "name": "Külmladu"})
        self.supplier = a("POST", "/api/v1/inventory/suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
        self.goods = {n: a("POST", "/api/v1/inventory/items", {"name": n, "kind": k, "uom": u})["id"]
                      for n, k, u in (("Jahu", "ingredient", "kg"), ("Kartul", "ingredient", "kg"), ("Limonaad", "resale", "pcs"),
                                      ("Taigen", "finished", "kg"))}
        for wh in (self.wh, self.far):
            self.doc(wh, post=True, qty=500)
        a("POST", "/api/v1/inventory/recipes", {"output_item_id": self.goods["Taigen"], "yield_micro": 1_000_000,
                                                "valid_from": "2026-01-01", "lines": [{"item_id": self.goods["Jahu"], "qty_micro": 500_000}]})
        # The very first recipe also changes what the product takes from stock (F107 keeps that); the job is a next version.
        soup = next(o["id"] for o in a("GET", "/api/v1/inventory/offers") if o["name"] == "Päevasupp")
        a("POST", "/api/v1/inventory/recipes", {"product_id": soup, "valid_from": "2026-01-01",
                                                "lines": [{"item_id": self.goods["Kartul"], "qty_micro": 50_000}]})
        a("PUT", "/api/v1/admin/pos-settings", {"offline_limit_hours": 72})
        roles = [{"role": "owner"}] if self.role == "owner" else [{"role": "manager", "location_id": self.here["id"]}]
        who = a("POST", "/api/v1/admin/staff", {"display_name": "Kontor", "roles": roles})["id"]
        self.secret = a("PUT", f"/api/v1/admin/staff/{who}/credentials", {"login": "kontor", "password": PW})["totp_secret"]

    def doc(self, wh, post=False, qty=10, kind="invoice"):
        no = f"P-{uuid.uuid4().hex[:8]}"
        d = self.api("POST", "/api/v1/inventory/documents", {
            "supplier_id": self.supplier, "doc_type": kind, "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": wh,
            "lines": [{"item_id": self.goods[g], "qty_micro": qty * 1_000_000, "net_cents": qty * 200, "vat_rate_bp": 2400}
                      for g in ("Jahu", "Kartul", "Limonaad")]})
        if post:
            self.api("POST", f"/api/v1/inventory/documents/{d['id']}/post")
        return no

    # ---------------------------------------------------------- the wire
    def _wire(self, route):
        q = route.request
        path = q.url.split("/api/v1", 1)[1].split("?")[0]
        if path == "/auth/login" and self.session:
            route.fulfill(status=200, content_type="application/json", body=self.session)       # one code, many visits
            return
        if q.method == "GET" or path.startswith("/auth/") or "preview" in path or path.endswith(("/match", "/last-prices")) \
                or '"preview":true' in (q.post_data or ""):
            route.continue_()
            return
        self.sent.append(f"{q.method} {path}")
        if self.fault and self.fault[1] == len(self.sent):
            kind, self.fault = self.fault[0], None
            if kind == "twice":
                self.p.wait_for_timeout(250)
                route.continue_()
                return
            if kind == "lost":
                answer = route.fetch()
                assert answer.status < 400, f"{path}: {answer.text()}"
            route.abort()
            return
        route.continue_()

    def settle(self):
        self.p.wait_for_function("() => window.busy === 0 && performance.now() - window.lastDone > 120", timeout=20_000)

    def visit(self):
        self.p.goto(f"{self.srv.base}/office/")
        self.p.fill("#login-tenant", "demo")
        self.p.fill("#login-user", "kontor")
        self.p.fill("#login-password", PW)
        self.p.fill("#login-totp", auth.totp_at(self.secret, int(time.time()) // 30))
        if self.session:
            self.p.click("#login-submit")
        else:
            with self.p.expect_response("**/auth/login") as r:
                self.p.click("#login-submit")
            self.session = r.value.text()
        self.p.wait_for_selector("#office-menu [aria-current]", state="attached")
        self.settle()

    # ---------------------------------------------------------- the hand
    def _at(self, x):
        return self.p.locator(x).first if isinstance(x, str) else x

    def go(self, *path):
        """To the place of the work; not counted."""
        for x in path:
            self._at(x).click()
            self.settle()

    def tap(self, x):
        self._at(x).click()
        self.hand += 1
        self.settle()

    def type(self, x, text):
        self._at(x).fill(text)
        self.wrote.append(text)
        self.hand += 1

    def pick(self, x, **kw):
        self._at(x).select_option(**kw)
        self.hand += 1
        self.settle()

    def rows(self):
        with sqlite3.connect(self.db) as c:
            names = [r[0] for r in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
            return Counter({n: c.execute(f'select count(*) from "{n}"').fetchone()[0] for n in names if n not in ASIDE})


def stock(w, tab):
    w.go(f"[data-tab={tab}]")


def office(w, tab):
    w.go(f"#office-tab-{tab}")


# ------------------------------------------------------------------ the jobs: each is filled and returns its button

def invoice(w):
    stock(w, "invoices")
    w.tap("#new-invoice")
    w.pick("#inv-supplier", label="Talu OÜ")
    w.type("#inv-no", f"A-{w.n}")
    w.pick(".inv-line .inv-item", label="Jahu (kg)")
    w.type(".inv-line .inv-qty", "10")
    w.type(".inv-line .inv-net", "20,00")
    return "#inv-save"


def invoice_all_new(w):
    """A new supplier brings known goods in a new bag."""
    stock(w, "invoices")
    w.tap("#new-invoice")
    w.pick("#inv-supplier", value="new")
    w.type("#inv-new-supplier", f"Mahe {w.n} OÜ")
    w.type("#inv-no", f"U-{w.n}")
    w.pick(".inv-line .inv-item", label="Jahu (kg)")
    w.pick(".inv-line .inv-unit", value="new-pack")
    w.type(".inv-line .inv-new-pack", f"Kott {w.n}")
    w.type(".inv-line .inv-new-pack-size", "25")
    w.type(".inv-line .inv-qty", "2")
    w.type(".inv-line .inv-net", "50,00")
    return "#inv-save"


def invoice_new_goods(w):
    stock(w, "invoices")
    w.tap("#new-invoice")
    w.pick("#inv-supplier", label="Talu OÜ")
    w.type("#inv-no", f"K-{w.n}")
    w.pick(".inv-line .inv-item", value="new")
    w.type(".inv-line .inv-new-item", f"Sool {w.n}")
    w.type(".inv-line .inv-qty", "10")
    w.type(".inv-line .inv-net", "20,00")
    return "#inv-save"


def invoice_post(w):
    no = w.doc(w.wh)
    stock(w, "invoices")
    return f"tr[data-doc='{no}'] .inv-post"


def supplier_return(w):
    no = w.doc(w.wh, post=True)
    stock(w, "invoices")
    w.tap(f"tr[data-doc='{no}'] .inv-return")
    w.type("#ret-qty", "1")
    w.type("#ret-no", f"T-{w.n}")
    return "#ret-save"


def supplier_credit(w):
    no = w.doc(w.wh, post=True)
    doc = next(d["id"] for d in w.api("GET", "/api/v1/inventory/documents") if d["doc_no"] == no)
    item = next(d for d in w.api("GET", "/api/v1/inventory/documents") if d["id"] == doc)["lines"][0]["item_id"]
    w.api("POST", f"/api/v1/inventory/documents/{doc}/returns", {"item_id": item, "qty_micro": 1_000_000, "return_no": f"TK-{w.n}"})
    stock(w, "invoices")
    w.tap("#inv-credits")
    w.type("#cr-no", f"KR-{w.n}")
    pick = f".cr-thing:has-text('TK-{w.n}') input[type=checkbox]"
    if not w.p.is_checked(pick):                                # the only thing owed is ticked already
        w.tap(pick)
    return "#cr-save"


def goods(w):
    stock(w, "items")
    w.type("#item-new-name", f"Suhkur {w.n}")
    return "#item-new-add"


def goods_edit(w):
    x = w.api("POST", "/api/v1/inventory/items", {"name": f"Vana {w.n}", "kind": "ingredient", "uom": "kg"})
    stock(w, "items")
    w.tap(f"tr[data-item='{x['sku']}'] .item-edit-open")
    w.type("#item-edit-name", f"Uus {w.n}")
    return "#item-edit-save"


def goods_group(w):
    stock(w, "items")
    w.type("#grp-new-name", f"Kuivained {w.n}")
    return "#grp-add"


def allergens(w):
    """The first goods nobody has checked are open: tick and save."""
    w.api("POST", "/api/v1/inventory/items", {"name": f"Pakk {w.n}", "kind": "ingredient", "uom": "kg"})
    stock(w, "allergens")
    w.tap(".alg-tick:has([value=gluten])")
    return "#alg-save"


def pack(w):
    stock(w, "stock")
    w.tap(w.p.locator("#inv-body tbody tr", has_text="Jahu").get_by_role("button").first)
    w.tap("#inv-packs > summary")
    w.type("#pack-name", f"Kott {w.n}")
    w.type("#pack-size", "25")
    return "#pack-add"


def transfer(w):
    stock(w, "transfers")
    w.pick("#tr-to", label="Külmladu")
    w.pick("#tr-item", label="Jahu (kg)")
    w.type("#tr-qty", "1")
    return "#tr-save"


def write_off(w):
    stock(w, "writeoffs")
    w.pick("#wo-item", label="Jahu (kg)")
    w.type("#wo-qty", "1")
    return "#wo-save"


def count_start(w):
    stock(w, "counts")
    return "#cnt-new"


def recipe(w):
    stock(w, "recipes")
    w.tap(".inv-offer[data-offer='Päevasupp']")
    w.pick("#recipe-lines .recipe-line .inv-item", label="Kartul (kg)")
    w.type("#recipe-lines .recipe-line .inv-qty", str(100 + w.n))
    return "#recipe-save"


def dish_words(w):
    """How a dish is made is one page that later saves write over, so every round has a dish of its own."""
    w.api("POST", "/api/v1/catalog/products", {"name": f"Roog {w.n}", "base_price_cents": 500})
    stock(w, "recipes")
    w.tap(f".inv-offer[data-offer='Roog {w.n}']")
    w.type("#dish-steps", f"Keeda pehmeks {w.n}")
    return "#dish-save"


def swap_goods(w):
    """The old goods run out: the new ones take their place in every recipe, with the same quantities."""
    old, _ = [w.api("POST", "/api/v1/inventory/items", {"name": f"{x} {w.n}", "kind": "ingredient", "uom": "kg"}) for x in ("Vana", "Uus")]
    base = w.api("POST", "/api/v1/inventory/items", {"name": f"Põhi {w.n}", "kind": "finished", "uom": "kg"})
    w.api("POST", "/api/v1/inventory/recipes", {"output_item_id": base["id"], "yield_micro": 1_000_000, "valid_from": "2026-01-01",
                                                "lines": [{"item_id": old["id"], "qty_micro": 200_000}]})
    stock(w, "items")
    w.go(f"[aria-label='Kus kasutatakse: Vana {w.n}']")
    w.pick("#use-to", label=f"Uus {w.n} (kg)")
    return "#use-save"


def ready_goods(w):
    stock(w, "production")
    w.pick("#prod-item", value="new")
    w.type("#prod-new-name", f"Supp {w.n}")
    return "#prod-new-save"


def produce(w):
    stock(w, "production")
    w.pick("#prod-item", label="Taigen (kg)")
    return "#prod-go"


def _short(w):
    """New goods the own warehouse has too little of; nobody has sold them to us yet."""
    item = w.api("POST", "/api/v1/inventory/items", {"name": f"Vajalik {w.n}", "kind": "ingredient", "uom": "kg"})
    w.api("PUT", "/api/v1/inventory/levels", {"warehouse_id": w.wh, "lines": [
        {"item_id": item["id"], "min_qty_micro": 5_000_000, "target_qty_micro": None, "was_min": None, "was_target": None}]})
    return item


def _advised(w):
    item = _short(w)
    stock(w, "stock")
    w.go("#ord-open")
    return w.p.locator(".ord-group", has=w.p.locator(f"[data-item='{item['sku']}']"))


def order_sent(w):
    group = _advised(w)
    w.pick(group.locator(".ord-from"), label="Talu OÜ")
    return group.locator("[data-act=ordered]")


def order_new_supplier(w):
    group = _advised(w)
    w.pick(group.locator(".ord-from"), value="new")
    w.type(group.locator(".ord-new-from"), f"Värske tarnija {w.n}")
    return group.locator("[data-act=ordered]")


def order_any_goods(w):
    """Enough of it is left; it comes with the same van."""
    w.api("POST", "/api/v1/inventory/items", {"name": f"Lisakaup {w.n}", "kind": "ingredient", "uom": "kg"})
    stock(w, "stock")
    w.go("#ord-open")
    w.pick("#ord-new-supplier", label="Talu OÜ")
    group = w.p.locator(f"[data-order='{w.wh}/{w.supplier}']")
    w.pick(group.locator(".ord-add"), label=f"Lisakaup {w.n}")
    w.type(group.locator(".ord-qty:focus"), "3")
    return group.locator("[data-act=ordered]")


def _sent(w):
    item = _short(w)
    o = w.api("POST", "/api/v1/inventory/orders", {"supplier_id": w.supplier, "warehouse_id": w.wh, "lines": [
        {"item_id": item["id"], "qty_micro": 5_000_000, "was_on_way_micro": 0}]})
    stock(w, "stock")
    w.go("#ord-open")
    return w.p.locator(f"[data-order='{o['id']}']")


def order_came(w):
    w.tap(_sent(w).locator("[data-act=invoice]"))
    w.type("#inv-no", f"T-{w.n}")
    w.type(".inv-line .inv-net", "20,00")
    return "#inv-save"


def order_off(w):
    return _sent(w).locator("[data-act=close]")


def warehouse(w):
    stock(w, "warehouses")
    w.type("#wh-name", f"Ladu {w.n}")
    return "#wh-save"


def product(w):
    office(w, "catalog")
    w.type("#new-name", f"Kook {w.n}")
    w.type("#new-price", "3,50")
    return "#new-submit"


def product_new_group(w):
    office(w, "catalog")
    w.type("#new-name", f"Pirukas {w.n}")
    w.type("#new-price", "2,50")
    w.pick("#new-group", value="new")
    w.type("#new-group-name", f"Küpsised {w.n}")
    return "#new-submit"


def _card(w, name="KOHV · Kohv", shows="#card-save"):
    office(w, "catalog")
    w.tap(w.p.locator("button.cat-open", has_text=name).first)
    w.p.wait_for_selector(shows)


def product_card(w):
    _card(w)
    w.type("#card-short", f"Kohv {w.n}")
    return "#card-save"


def _drink(w):
    """A bought thing that is sold as it is: its card shows the shelf."""
    goods_ = w.api("POST", "/api/v1/inventory/items", {"name": f"Limps {w.n}", "kind": "resale", "uom": "pcs"})["id"]
    made = w.api("POST", "/api/v1/catalog/products", {"name": f"Limonaad {w.n}", "base_price_cents": 250})["product"]
    w.api("POST", "/api/v1/inventory/sell-item", {"product_id": made["id"], "item_id": goods_})
    office(w, "catalog")
    w.tap(w.p.locator("button.cat-open", has_text=f"Limonaad {w.n}").first)
    w.p.wait_for_selector("#card-stock table")                             # a place manager has no card to save, but a shelf to count


def card_count(w):
    """A look at the shelf from the product's card: one number, booked as a count."""
    _drink(w)
    w.type("#card-stock input[aria-label*='loetud kogus'] >> nth=0", "7")
    return "#card-stock .card-count >> visible=true"


def card_minimum(w):
    _drink(w)
    w.type("#card-stock input[aria-label*='miinimum'] >> nth=0", "5")
    return "#card-stock .card-min-save >> visible=true"


def card_discount(w):
    """A discount for some products gets this one as well."""
    other = w.api("GET", "/api/v1/catalog/products")
    d = w.api("POST", "/api/v1/catalog/discounts", {"name": f"Mõned {w.n}", "pct": 5, "everything": False,
                                                    "product_ids": [next(x["id"] for x in other if x["name"] != "Kohv")]})
    _card(w)
    w.pick("#card-discount-pick", value=str(d["id"]))
    return "#card-discount-add"


def discount(w):
    """A discount with a name for the tills; the products that take none stay out by themselves."""
    office(w, "discounts")
    w.type("#disc-name", f"Tudeng {w.n}")
    w.type("#disc-pct", "10")
    return "#disc-save"


def discount_change(w):
    d = w.api("POST", "/api/v1/catalog/discounts", {"name": f"Sõber {w.n}", "pct": 5})
    office(w, "discounts")
    w.go(f"#discount-list button >> text={d['name']}")
    w.type("#disc-pct", "7")
    return "#disc-save"


def _part(w, no, words):
    """Search and take: the words of a search are not kept, so they are not counted as written."""
    w._at(f"#combo-find-{no}").fill(words)
    w.hand += 1
    w.tap(f"#combo-find-{no} >> xpath=ancestor::fieldset >> .combo-found button")


def _combo(w, name, **kw):
    ids = {p["name"]: p["id"] for p in w.api("GET", "/api/v1/catalog/products")}
    return w.api("POST", "/api/v1/catalog/combos", {"name": name, "price_cents": 720, "location_id": w.here["id"],
                                                    "parts": [{"products": [ids["Päevasupp"]]}, {"products": [ids["Kohv"]]}], **kw})


def combo(w):
    """Soup and coffee at one price: a name, the price and two products."""
    office(w, "combos")
    w.type("#combo-name", f"Lõuna {w.n}")
    w.type("#combo-price", "7,20")
    _part(w, 0, "supp")
    _part(w, 1, "kohv")
    return "#combo-save"


def combo_change(w):
    c = _combo(w, f"Eine {w.n}")
    _approved(w, c["version_id"])
    office(w, "combos")
    w.go(f"#combo-list button >> text=Eine {w.n}")
    w.type("#combo-price", "6,90")
    return "#combo-save"


def _approved(w, version):
    w.api("POST", f"/api/v1/catalog/combos/versions/{version}/approve", {}, head=_approver(w))


def _approver(w):
    """A third person: the owner has proposed, the one at the office is about to change."""
    if not getattr(w, "approver", None):
        made = w.api("POST", "/api/v1/admin/staff", {"display_name": "Teine omanik", "roles": [{"role": "owner"}]})["id"]
        secret = w.api("PUT", f"/api/v1/admin/staff/{made}/credentials", {"login": "teine", "password": PW})["totp_secret"]
        r = httpx.post(f"{w.srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "teine", "password": PW,
                                                                 "totp": auth.totp_at(secret, int(time.time()) // 30)}, timeout=10)
        assert r.status_code == 200, r.text
        w.approver = {"Authorization": f"Bearer {r.json()['token']}"}
    return w.approver


def combo_approve(w):
    _combo(w, f"Amps {w.n}")
    office(w, "combos")
    return w.p.locator(f"[data-waits='Amps {w.n}']").get_by_role("button", name="Kinnita")


def combo_back(w):
    """A place manager turns down what is meant for the own place."""
    _combo(w, f"Ei {w.n}")
    office(w, "combos")
    return w.p.locator(f"[data-waits='Ei {w.n}']").get_by_role("button", name="Lükka tagasi")


def combo_off(w):
    c = _combo(w, f"Välja {w.n}")
    _approved(w, c["version_id"])
    office(w, "combos")
    return w.p.locator(f"[data-combo='Välja {w.n}']").get_by_role("button", name="Võta müügilt")


def variant(w):
    _card(w)
    w.type("#variant-label", f"suur {w.n}")
    w.type("#variant-price", "4,00")
    return "#variant-add"


def extra(w):
    _card(w)
    w.type("#extra-name", f"Siirup {w.n}")
    w.type("#extra-price", "0,50")
    return "#extra-add"


def price(w):
    _card(w)
    w.type("tr[data-list=base] .cat-new-price", f"5,{w.n % 100:02d}")
    return "#price-submit"


def _dish(w):
    """A dish of its own: another job may give the shared coffee variants, and then its price stands on their cards."""
    w.dish = getattr(w, "dish", 0) + 1
    name = f"Lõunasupp {w.dish:03d}"
    made = w.api("POST", "/api/v1/catalog/products", {"name": name, "base_price_cents": 590})
    w.api("POST", f"/api/v1/pricing/prices/{made['price_draft']['id']}/approve", {}, head=_approver(w))
    return name, made["product"]["id"]


def _time_price(w, approved=False):
    """Of the own place, so the manager of a place has it too. The person scrolls the card to it."""
    name, dish = _dish(w)
    v = w.api("POST", f"/api/v1/pricing/products/{dish}/time-prices", {"location_id": w.here["id"], "price_cents": 490, "days": 127,
                                                                      "from_minute": 660, "to_minute": 840})["id"]
    if approved:
        w.api("POST", f"/api/v1/pricing/time-prices/{v}/approve", {}, head=_approver(w))
    _card(w, name, shows="#time-prices .disc-list")
    row = w.p.locator(f"#time-prices [data-time-price='{v}']")
    row.scroll_into_view_if_needed()
    return row


def time_price(w):
    """Lunch: weekdays and hours are chosen already, only the price is written."""
    _card(w, _dish(w)[0], shows="#time-add")
    w.tap("#time-add")
    w.type("#time-price", "4,90")
    return "#time-save"


def time_price_change(w):
    w.tap(_time_price(w, True).get_by_role("button", name="Muuda"))
    w.type("#time-price", "4,50")
    return "#time-save"


def time_price_end(w):
    return _time_price(w, True).get_by_role("button", name="Lõpeta")


def time_price_back(w):
    return _time_price(w).get_by_role("button", name="Lükka tagasi")


def time_price_approve(w):
    v = _time_price(w).get_attribute("data-time-price")
    w.hand = 0                                             # looked at on the card only to know which one it is
    office(w, "catalog")
    return w.p.locator(f"#time-pending [data-time-price='{v}']").get_by_role("button", name="Kinnita")


def cost_limit(w):
    """A limit of its own for one group; the one for everything is the same request without the group."""
    g = w.api("POST", "/api/v1/catalog/groups", {"name": f"Joogid {w.n}"})["id"]
    office(w, "margins")
    if not w.p.locator("#group-limits-save").is_visible():
        w.go("#group-limits > summary")
    w.type(f"#group-limit-{g}", "25")
    return "#group-limits-save"


def margin_price(w):
    """An offer costs too much: the price that is enough stands there already."""
    for x in w.api("GET", "/api/v1/pricing/prices/pending"):             # those of the jobs before this one
        w.api("POST", f"/api/v1/pricing/prices/{x['id']}/{'withdraw' if x['own'] else 'reject'}", {})
    goods_ = w.api("POST", "/api/v1/inventory/items", {"name": f"Juust {w.n}", "kind": "ingredient", "uom": "kg"})["id"]
    sup = w.api("GET", "/api/v1/inventory/suppliers")[0]["id"]
    wh = next(x["id"] for x in w.here["warehouses"])
    doc = w.api("POST", "/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "invoice", "doc_no": f"MG-{w.n}", "doc_date": "2026-12-01", "warehouse_id": wh,
        "lines": [{"item_id": goods_, "qty_micro": 1_000_000, "net_cents": 900, "vat_rate_bp": 2400}]})
    w.api("POST", f"/api/v1/inventory/documents/{doc['id']}/post")
    item = next(x["id"] for x in w.api("GET", "/api/v1/inventory/offers") if x["name"] == "Päevasupp")
    day = w.api("GET", "/api/v1/admin/today")["business_date"]          # the job ``recipe`` left one that holds from today
    w.api("POST", "/api/v1/inventory/recipes", {"product_id": item, "valid_from": day, "lines": [{"item_id": goods_, "qty_micro": 200_000}]})
    w.api("PUT", "/api/v1/pricing/cost-limits", {"limit_bp": 100, "product_id": item})
    office(w, "margins")
    w.type(f"[data-product='{item}'] .margin-price", f"{400 + w.n},50")
    return f"[data-product='{item}'] .margin-send"


def product_group(w):
    office(w, "catalog")
    if not w.p.locator("#group-name").is_visible():
        w.tap("#group-new > summary")
    w.type("#group-name", f"Hooaeg {w.n}")
    return "#group-submit"


def price_list(w):
    office(w, "catalog")
    w.type("#list-name", f"Suvi {w.n}")
    return "#list-submit"


def staff(w):
    office(w, "staff")
    w.tap("#staff-create > summary")
    w.type("#staff-new-name", f"Mari {w.n}")
    return "#staff-new-save"


def staff_change(w):
    """A name with a typo and one more role: the same person (F112)."""
    x = w.api("POST", "/api/v1/admin/staff", {"display_name": f"Mrai {w.n}", "roles": [{"role": "waiter", "location_id": w.here["id"]}]})
    office(w, "staff")
    w.tap(f"[data-staff='{x['id']}'] .staff-change-open")
    w.type("#staff-change-name", f"Mari-Liis {w.n}")
    w.tap("#staff-role-add")
    return "#staff-change-save"


def staff_return(w):
    """Somebody who left comes back as the same person (F124)."""
    x = w.api("POST", "/api/v1/admin/staff", {"display_name": f"Suvi {w.n}", "roles": [{"role": "waiter", "location_id": w.here["id"]}]})
    w.api("POST", f"/api/v1/admin/staff/{x['id']}/deactivate")
    office(w, "staff")
    return f"[data-staff='{x['id']}'] .staff-return"


def device(w):
    office(w, "devices")
    w.tap("#device-create > summary")
    w.type("#device-new-name", f"Tahvel {w.n}")
    return "#device-new-save"


def table(w):
    office(w, "tables")
    w.tap(w.p.locator(".floor-cell.empty").nth(3))
    w.type(".table-new-name", f"Terrass {w.n}")
    return ".table-add"


def kitchen(w):
    office(w, "kitchens")
    w.tap(".kitchen-create > summary")
    w.type(".kitchen-new-name", f"Grill {w.n}")
    return ".kitchen-add"


def timer(w):
    office(w, "kitchens")
    w.type(".timer-late", str(20 + w.n % 60))
    return ".timer-save"


def place(w):
    office(w, "places")
    w.tap("#place-create > summary")
    w.type(".place-new-name", f"Koht {w.n}")
    return "#place-add"


def place_building(w):
    """#32: the first place goes into a house nobody has named yet."""
    office(w, "places")
    w.tap(".building-edit")
    w.type(".place-building-name", f"Maja {w.n}")
    return ".building-save"


def building_name(w):
    w.api("PUT", f"/api/v1/admin/locations/{w.here['id']}/building", {"building": f"Vana {w.n}"})
    office(w, "places")
    w.tap(".building-rename")
    w.type(".building-new-name", f"Uus {w.n}")
    return ".building-rename-save"


def till(w):
    office(w, "places")
    w.tap(".register-create > summary")
    return ".register-add"


def settings(w):
    office(w, "settings")
    w.type("#discount-free-pct", str(w.n % 90))
    return "#settings-save"


def money_nobody_took(w):
    """A table paid by bank transfer at the till, and the same sum in the bank without its reference number."""
    if not getattr(w, "till", None):
        got = httpx.post(f"{w.srv.base}/api/v1/auth/devices/enroll", json={"code": w.srv.enroll_code()}, timeout=15)
        assert got.status_code == 201, got.text
        w.till = {"X-Device-Token": got.json()["device_token"]}
        got = httpx.post(f"{w.srv.base}/api/v1/auth/pin-login", headers=w.till, json={"pin": "7351"}, timeout=15)
        assert got.status_code == 200, got.text
        w.till["Authorization"] = f"Bearer {got.json()['token']}"
        w.reg = next(r["id"] for r in w.api("GET", "/api/v1/admin/registers") if r["code"] == "KASSA1")
        w.till_api("POST", "/api/v1/drawer/open", {"register_id": w.reg, "opening_float_cents": 0})
    a = w.till_api
    order = a("POST", f"/api/v1/tables/{a('GET', '/api/v1/tables')[0]['id']}/order")
    coffee = next(x["id"] for x in a("GET", "/api/v1/products") if x["name"] == "Kohv")
    order = a("PUT", f"/api/v1/orders/{order['id']}/lines", {"version": order["version"], "lines": [{"product_id": coffee, "quantity": 1}]})
    total = a("GET", f"/api/v1/orders/{order['id']}/bill")["total_cents"]
    who = f"Klient {w.n}"
    a("POST", f"/api/v1/orders/{order['id']}/payments", {"method": "transfer", "register_id": w.reg, "expected_total_cents": total,
                                                       "amount_cents": total, "customer_name": who})
    inv = next(i["invoice_no"] for i in w.api("GET", "/api/v1/receivables/invoices") if i["customer_name"] == who)
    tx = f"TX-{w.n}"
    w.api("POST", "/api/v1/receivables/bank-import", {"lines": [{"bank_tx_id": tx, "booked_date": "2026-12-11", "amount_cents": total,
                                                              "reference": "", "payer": who}]})
    office(w, "receivables")
    w.tap(w.p.locator(f'[data-bank-tx="{tx}"]').get_by_role("button", name="Lahenda"))
    return w.p.locator(f'[data-bank-tx="{tx}"]'), inv


def bank_to_invoice(w):
    line, inv = money_nobody_took(w)
    return line.locator(f'[data-candidate="{inv}"]').get_by_role("button")


def bank_closed(w):
    line, _ = money_nobody_took(w)
    w.type(line.get_by_label("Põhjus"), f"Tagastatud {w.n}")
    return line.get_by_role("button", name="Märgi üle vaadatuks")


JOBS = [invoice, invoice_all_new, invoice_new_goods, invoice_post, supplier_return, supplier_credit, goods, goods_edit, allergens, goods_group, pack, transfer,
        write_off, count_start, recipe, dish_words, swap_goods, ready_goods, produce, order_sent, order_new_supplier, order_any_goods, order_came, order_off, warehouse, product, product_new_group, product_card, card_count, card_minimum, card_discount, discount, discount_change, combo, combo_change, combo_approve, combo_back, combo_off, variant, extra, price, time_price, time_price_change, time_price_end, time_price_back, time_price_approve, cost_limit, margin_price,
        product_group, price_list, staff, staff_change, staff_return, device, table, kitchen, timer, place, place_building, building_name, till, settings, bank_to_invoice, bank_closed]


# These hold in every place, so the manager of one place does not see the form at all (F117).
WHOLE_COMPANY = {place_building, building_name, card_discount, discount, discount_change, combo_approve, time_price_approve, goods_edit, allergens, recipe, dish_words, swap_goods, ready_goods, product, product_new_group, product_card, variant, extra, price, cost_limit, margin_price, product_group, price_list, staff, staff_change, staff_return, device, settings, place, bank_to_invoice, bank_closed}

# Fields and presses from the opened tab to saved. A job that needs more has become harder: that is a decision, not a slip.
MOST = {invoice: 7, invoice_all_new: 11, invoice_new_goods: 8, invoice_post: 1, supplier_return: 4, supplier_credit: 4, goods: 2, goods_edit: 3, allergens: 2, goods_group: 2,
        pack: 5, transfer: 4, write_off: 3, count_start: 1, recipe: 4, dish_words: 3, swap_goods: 2, ready_goods: 3, produce: 2, order_sent: 2, order_new_supplier: 3, order_any_goods: 4, order_came: 4, order_off: 1, warehouse: 2, product: 3,
        product_new_group: 5, product_card: 3, card_count: 3, card_minimum: 3, card_discount: 3, discount: 3, discount_change: 3, combo: 7, combo_change: 2, combo_approve: 1, combo_back: 1, combo_off: 1, variant: 4, extra: 4, price: 3, time_price: 4, time_price_change: 4, time_price_end: 2, time_price_back: 2, time_price_approve: 1, cost_limit: 2, margin_price: 2, product_group: 3, price_list: 2, staff: 3, staff_change: 4, staff_return: 1, device: 3, table: 3,
        kitchen: 3, timer: 2, place: 3, place_building: 3, building_name: 3, till: 2, settings: 2, bank_to_invoice: 2, bank_closed: 3}


def once(w, job, fault=None):
    """One job from the sign-in to saved. With a fault: what stood on the page after it, and after the second press."""
    w.n += 1
    w.visit()
    w.hand, w.wrote, w.fault = 0, [], None
    button = w._at(job(w))
    w.settle()
    expect(button).to_be_enabled()
    before = w.rows()
    w.sent, w.fault = [], fault
    if fault and fault[0] == "twice":
        button.evaluate("(b) => { b.click(); setTimeout(() => b.click(), 100); }")
        w.p.wait_for_timeout(150)
        w.settle()
    else:
        w.tap(button)
    out = {"sent": [re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}|\d+", "*", x) for x in w.sent], "hand": w.hand}
    if fault and fault[0] != "twice":
        assert w.fault is None, "the fault was never met"
        out["warned"] = " ".join(w.p.evaluate(COMPLAINTS))
        page = w.p.evaluate(TYPED)
        out["forgot"] = [x for x in w.wrote if x not in page]
        if button.is_visible():
            button.click()
            w.settle()
        else:
            out["gone"] = True
    out["said"] = w.p.evaluate(COMPLAINTS)
    after = w.rows()
    out["rows"] = {k: v - before[k] for k, v in after.items() if v != before[k]}
    return out


SAVES = 152
PARTS = 5


@pytest.mark.parametrize("part", range(PARTS))
@pytest.mark.parametrize("role", ["owner", "manager"])
def test_every_job_is_done_exactly_once_whatever_the_line_does(browser, auth_server, role, part):  # noqa: F811
    w, wrong = Work(browser, auth_server, role), []
    w.p.set_default_timeout(8000)
    for job in JOBS[part::PARTS]:
        name = job.__name__
        try:
            if role == "manager" and job in WHOLE_COMPANY:
                w.n += 1
                w.visit()
                w.p.set_default_timeout(700)
                try:
                    if w._at(job(w)).is_visible():
                        wrong.append(f"{name}: offered to a place manager, whom the server refuses")
                except (Error, AssertionError):
                    pass
                w.p.set_default_timeout(8000)
                continue
            clean = once(w, job)
            if clean["said"]:
                wrong.append(f"{name}: {clean['said']}")
                continue
            if clean["hand"] > MOST[job]:
                wrong.append(f"{name}: {clean['hand']} fields and presses, {MOST[job]} were enough")
            faults = [(kind, k) for k in range(1, len(clean["sent"]) + 1) for kind in ("never", "lost")] + [("twice", 1)]
            for fault in faults:
                got = once(w, job, fault)
                at = f"{name}, request {fault[1]} {fault[0]}"
                if got["rows"] != clean["rows"]:
                    wrong.append(f"{at}: {got['rows']} instead of {clean['rows']}")
                if got["said"]:
                    wrong.append(f"{at}: in the end it says {got['said']}")
                if got.get("forgot") or got.get("gone"):
                    wrong.append(f"{at}: the page lost {got.get('forgot')}")
                if fault[0] != "twice" and "Vajuta uuesti" not in got["warned"]:
                    wrong.append(f"{at}: the person is not told what to do: {got['warned']!r}")
        except (Error, AssertionError) as e:
            wrong.append(f"{name}: could not be done: {str(e)[:300]}")
            if os.environ.get("AXAR_SHOTS"):
                w.p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/job-{role}-{name}.png")
    assert (wrong, w.errors) == ([], []), "\n".join(wrong)
    w.ctx.close()


@pytest.mark.parametrize("role", ["owner", "manager"])
def test_no_tab_of_the_office_opens_only_to_refuse(browser, auth_server, role):  # noqa: F811
    """F117: staff, devices and settings showed a place manager a red refusal and nothing else."""
    w, wrong, seen = Work(browser, auth_server, role), [], 0
    w.visit()
    for area, tabs in (("office", "[id^=office-tab-]"), ("inventory", "[data-tab]")):
        for i in range(w.p.locator(tabs).count()):
            tab = w.p.locator(tabs).nth(i)
            tab.click()
            w.settle()
            seen += 1
            text = w.p.locator("main").inner_text()
            for name, tab_id in (("Töötajad", "staff"), ("Seadmed", "devices"), ("Kassaseaded", "settings"), ("Ülekandearved ja laekumised", "receivables")):
                if area == "office" and f"({name})" in text and not w.p.locator(f"#office-tab-{tab_id}").count():
                    wrong.append(f"{tab.inner_text()}: sends the person to {name}, which they do not have")
            if said := w.p.evaluate(COMPLAINTS):
                wrong.append(f"{tab.inner_text()}: {said}")
    assert seen > 15 and (wrong, w.errors) == ([], []), "\n".join(wrong)
    w.ctx.close()


def test_a_place_manager_reads_the_product_and_gets_no_field_that_cannot_be_filled(browser, auth_server):  # noqa: F811
    w = Work(browser, auth_server, "manager")
    w.visit()
    office(w, "catalog")
    w.go("button.cat-open >> text=KOHV · Kohv")
    w.settle()
    card = w.p.locator("#cat-card")
    expect(card).to_contain_text("Tavamäär (24 %)")
    expect(card).to_contain_text("2,50 €")
    own = card.locator("#cat-prices")                                                       # owner 28.12: the price of the own place
    expect(own.locator("tr[data-list]:not(.price-seen) .cat-new-price")).to_have_count(1)
    expect(own.locator('tr[data-list="base"] input')).to_have_count(0)
    expect(card.locator("input:not(#cat-prices *), select:not(#cat-prices *)")).to_have_count(0)
    expect(card.locator('[data-way="recipe"]').first).to_be_visible()                       # this one is the manager's own work
    expect(w.p.locator("#cat-to-new")).to_have_count(0)                                    # it led to a form that is not there
    w.ctx.close()


def test_a_place_manager_proposes_the_price_of_the_own_place(browser, auth_server):  # noqa: F811
    """Owner 28.12: proposed at the place, decided by the whole company. Seen on a phone, from the card to the price."""
    w = Work(browser, auth_server, "manager")
    here, there = w.here["name"], w.there["name"]
    w.visit()

    def card():
        office(w, "catalog")
        w.go("button.cat-open >> text=KOHV · Kohv")
        w.settle()
        return w.p.locator("#cat-card")
    c = card()
    own, other = (c.locator("#cat-prices tr[data-list]", has_text=n) for n in (here, there))
    expect(c.locator("#cat-prices tr[data-list]").nth(1)).to_contain_text(here)               # the own place first, after the base price
    expect(other).to_contain_text("2,50 €")
    expect(other.locator("input, select, button")).to_have_count(0)
    own.locator(".cat-new-price").fill("2,90")
    expect(own.locator(".price-mode")).to_have_value("own")
    assert w.p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if os.environ.get("AXAR_SHOTS"):
        c.screenshot(path=f"{os.environ['AXAR_SHOTS']}/koha-hind.png")
    w.p.locator("#price-submit").dblclick()
    expect(w.p.locator("#price-msg")).to_contain_text("Esitatud 1 hind.")
    waiting = w.api("GET", "/api/v1/pricing/prices/pending")
    assert [(v["product_name"], v["price_cents"], v["places"]) for v in waiting] == [("Kohv", 290, [here])]
    mine = w.p.locator("#cat-pending li[data-version]")
    expect(mine).to_have_count(1)
    expect(mine.locator(".cat-withdraw")).to_be_visible()
    expect(w.p.locator(".cat-approve, .cat-reject, #cat-approve-many")).to_have_count(0)      # never a press that is refused
    w.api("POST", f"/api/v1/pricing/prices/{waiting[0]['id']}/approve", {})
    w.visit()
    c = card()
    expect(c.locator("#cat-prices tr[data-list]", has_text=here)).to_contain_text("2,90 €")
    expect(c.locator("#cat-prices tr[data-list]", has_text=there)).to_contain_text("2,50 €")
    expect(w.p.locator("#cat-pending")).to_have_count(0)
    assert w.errors == []
    w.ctx.close()


@pytest.mark.parametrize("role", ["owner", "manager"])
def test_the_costs_of_another_place_are_a_dash_and_the_page_says_why(browser, auth_server, role):  # noqa: F811
    """F119: a place manager sees how much the other places have; what it cost there is a dash, never 0 €."""
    w = Work(browser, auth_server, role)
    isle = w.api("POST", "/api/v1/admin/locations", {"code": "SAAR", "name": "Saare kohvik"})["warehouses"][0]["id"]
    w.api("POST", "/api/v1/inventory/transfers", {"from_warehouse_id": w.far, "to_warehouse_id": isle,
                                                  "lines": [{"item_id": w.goods["Jahu"], "qty_micro": 5_000_000}]}, key=True)
    for wh in (w.wh, w.far):
        w.api("POST", "/api/v1/inventory/production", {"output_item_id": w.goods["Taigen"], "warehouse_id": wh, "batches": 1}, key=True)
    far = w.there["warehouses"][0]["name"]
    w.visit()
    body, owner = w.p.locator("#inv-body"), role == "owner"

    def look(name, away, own=None):
        """``away``/``own``: a row of another place and one of the own; its text has a sum in euros or a dash."""
        assert ("€" in away.inner_text(), "—" in away.inner_text()) == (owner, not owner), away.inner_text()
        if own is not None:
            assert "€" in own.inner_text() and "—" not in own.inner_text(), own.inner_text()
        expect(body.locator(".costs-hidden")).to_have_count(0 if owner else 1)
        assert w.p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if os.environ.get("SHOTS"):
            w.p.screenshot(path=f"{os.environ['SHOTS']}/{role}-{name}.png", full_page=True)

    stock(w, "stock")
    row = body.locator("tbody tr", has_text="Jahu")
    look("stock", row.filter(has_text=far).first, row.filter(has_not_text=far).first)
    expect(body).to_contain_text("Laovaru kokku" if owner else "Sinu koha laovaru kokku")
    row.first.get_by_role("button").click()
    w.settle()
    moves = body.locator(".inv-card tbody tr")
    look("card", moves.filter(has_text=far).first)
    assert (moves.filter(has_text=far).locator("details").count() > 0) == owner        # no paper that is then refused
    stock(w, "transfers")
    look("transfers", body.locator(".inv-transfers tbody tr").first)
    stock(w, "production")
    row = body.locator(".inv-batches tbody tr")
    look("batches", row.filter(has_text=far).first, row.filter(has_not_text=far).first)
    assert row.locator("details").count() == (2 if owner else 1)
    if not owner:                                                    # only reads it (F125)
        soup = next(x["id"] for x in w.api("GET", "/api/v1/inventory/offers") if x["name"] == "Päevasupp")
        w.api("POST", "/api/v1/inventory/recipes", {"product_id": soup, "valid_from": "2026-01-01",
                                                    "lines": [{"item_id": w.goods["Kartul"], "qty_micro": 200_000}]})
    stock(w, "recipes")
    w.go(".inv-offer[data-offer='Päevasupp']")
    if owner:
        w.pick("#recipe-lines .recipe-line .inv-item", label="Kartul (kg)")
        w.type("#recipe-lines .recipe-line .inv-qty", "200")
    expect(w.p.locator("#cost-per-portion")).to_contain_text("€")
    expect(w.p.locator("#recipe-cost").get_by_text("sinu koha lao hindadega")).to_have_count(0 if owner else 1)
    assert w.errors == []
    w.ctx.close()


def test_a_lost_save_is_still_the_same_one_after_another_was_saved(browser, auth_server):  # noqa: F811
    """"Vajuta uuesti: topelt midagi ei salvestata" has to stay true when something else was saved in between.

    After ten minutes the same content is a new piece of work: the person has looked, and means a second one."""
    w = Work(browser, auth_server, "owner")
    w.p.clock.install()
    w.visit()
    office(w, "catalog")
    before = w.rows()["price_lists"]

    def save(name):
        w.type("#list-name", name)
        w.tap("#list-submit")
        w.settle()
        return w.rows()["price_lists"] - before, " ".join(w.p.evaluate(COMPLAINTS))

    w.sent, w.fault = [], ("lost", 1)
    n, said = save("Suvi")
    assert n == 1 and "topelt midagi ei salvestata" in said
    assert save("Talv") == (2, "")
    assert save("Suvi") == (2, "")                                   # its own first answer, not "already exists"
    w.sent, w.fault = [], ("lost", 1)
    assert save("Kevad")[0] == 3
    w.p.clock.fast_forward(11 * 60 * 1000)
    n, said = save("Kevad")
    assert n == 3 and "on juba olemas" in said
    w.ctx.close()


def test_a_place_manager_reads_recipes_and_makes_batches(browser, auth_server):  # noqa: F811
    """F125: recipes hold in every place. On the phone the manager sees what goes in and what it costs, and no field to fill."""
    w = Work(browser, auth_server, "manager")
    p, offer = w.p, next(x for x in w.api("GET", "/api/v1/inventory/offers") if x["stock_mode"] != "item")
    w.api("POST", "/api/v1/inventory/recipes", {"product_id": offer["id"], "valid_from": "2026-01-01",
                                                "lines": [{"item_id": w.goods["Kartul"], "qty_micro": 250_000}]})
    group = w.api("POST", "/api/v1/inventory/item-groups", {"name": "Kuivained", "parent_id": None})["id"]
    w.api("POST", f"/api/v1/inventory/items/{w.goods['Jahu']}/packs", {"name": "Kott 25 kg", "qty_micro": 25_000_000})
    w.visit()

    def shot(name):
        if os.environ.get("AXAR_SHOTS"):
            p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}.png", full_page=True)

    def only_read(box, *words):
        for x in words:
            expect(p.locator(box)).to_contain_text(x)
        expect(p.locator(f"{box} :is(input, select, button.primary-btn):visible")).to_have_count(0)
    everywhere = "Retsept kehtib kõigis müügikohtades"
    stock(w, "recipes")
    p.locator(f".inv-offer[data-offer='{offer['name']}']").click()
    only_read("#recipe-editor", "Kartul", "250 g", "Omahind portsjonis", "0,50", "sinu koha lao hindadega", everywhere)
    expect(p.get_by_text(f"Retsept: {offer['name']}")).to_be_in_viewport()       # not under the whole list
    shot("recipe-read")
    p.locator(".inv-offer:not(.selected)").first.click()
    only_read("#recipe-editor", everywhere)
    stock(w, "production")
    expect(p.locator("#prod-item option[value=new]")).to_have_count(0)
    p.select_option("#prod-item", label="Taigen (kg)")
    only_read("#prod-editor > .inv-cost", "Jahu", "500 g", "1,00")
    expect(p.locator("#prod-editor")).to_contain_text("Ühest partiist valmib 1 kg")
    expect(p.locator("#prod-recipe-save")).to_have_count(0)
    shot("batch-read")
    p.click("#prod-go")
    expect(p.locator("#inv-body")).to_contain_text("Toodetud 1 kg Taigen")
    stock(w, "items")
    expect(p.locator(".item-pick, .grp-move:visible")).to_have_count(0)
    p.click(f"[data-group='{group}']")
    expect(p.locator("#grp-add")).to_have_text("+ Alamrühm")                    # the group is open
    expect(p.locator("#grp-rename, #grp-archive")).to_have_count(0)
    p.click("[data-group='all']")
    p.click("[aria-label='Kus kasutatakse: Jahu']")
    only_read(".use-box", "Taigen", "500 g", everywhere)
    shot("use-read")
    stock(w, "stock")
    p.locator("#inv-body tbody tr", has_text="Jahu").get_by_role("button").first.click()
    p.click("#inv-packs > summary")
    expect(p.locator("[data-pack='Kott 25 kg']")).to_be_visible()
    expect(p.locator("[data-pack] button")).to_have_count(0)
    expect(p.locator("#pack-add")).to_be_visible()
    assert w.errors == []
    w.ctx.close()


def test_the_pin_of_a_new_person_is_shown_though_the_first_answer_was_lost(browser, auth_server):  # noqa: F811
    """The server never keeps a PIN: the repeated answer comes without it, so a new one is made at once."""
    w = Work(browser, auth_server, "owner")
    assert once(w, staff, ("lost", 1))["rows"].get("staff") == 1
    expect(w.p.locator("#staff-pin-value")).to_have_text(re.compile(r"^\d{4}$"))
    w.ctx.close()


def test_a_new_save_is_looked_at_here():
    """A new save in the office makes somebody look here: does it need a job above?

    Every save carries the key of F116 (app.mjs ``api``). Not walked through as a job yet: edits of a supplier, table,
    place, till and kitchen; the receiving check; minimum levels; counted lines and closing a count; the link of a sold
    item and the batch recipe; grants, office access and leaving of staff; files; the bank statement; price approval;
    the approval of a discount given without the centre (walked in test_edge_setup_ui.py); closing a
    shift or a day; receipt series; kitchen routes; many goods moved to a group and headings made into groups
    (test_groups_ui.py; a second press sets the same group again); a place leaves a
    shared price list (test_place_prices_ui.py; a second press finds it done).
    What an event really cost, and taking it back, has its whole job, with a lost answer and a double press, in test_event_result_ui.py.
    An offer to a client has its whole job, with a lost answer and a double press, in test_catering_offer_ui.py; its
    sums while it is written are only asked, nothing is kept. Pictures of
    a dish (test_dish_cards_ui.py) and taking an extra away (test_extras_ui.py; a second press finds it done) are there.
    The till's buttons (a draft is kept by its version, publishing twice changes nothing) are in test_till_buttons_ui.py.
    A setting changed in the product list itself (saved at once, a refused one goes back) is in test_product_card_ui.py.
    PEOPLE (shifts, copy and publish of a week, clock time) has its whole jobs, with a lost answer and a double press,
    in test_people_week_ui.py and test_people_clock_ui.py; what a shift was for has them in test_people_shares_ui.py.
    A new own PIN (test_manager_pin_ui.py, also with a lost answer) is truly made again by a second press: no PIN is kept.
    """
    from pathlib import Path

    import axar_pos

    office = Path(axar_pos.__file__).parent / "static/office"
    saves = sum(len(re.findall(r"method: '(?:POST|PUT|DELETE|PATCH)'", p.read_text(encoding="utf-8"))) for p in office.glob("*.mjs"))
    assert saves == SAVES, "a save was added or taken away: add its job to JOBS (or say here why not), then change SAVES"
