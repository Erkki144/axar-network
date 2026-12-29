// Runs inside the analysed page. With `mark` it only tags one menu item for clicking.
// Returns the structure of what a user can see and do right now:
// headings, menus, buttons, links, form fields, tables, dialogs. Only names and structure are
// recorded — never field values, table cells or free text (no copying of the other system's content).
({ navSelectors, mark, rootOnceSelector }) => {
  const MAX = 80;
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, MAX);
  const visible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = getComputedStyle(el);
    if (st.visibility === "hidden" || st.display === "none") return false;
    if (el.closest("[hidden],[aria-hidden='true'],dialog:not([open])")) return false;
    return el.getClientRects().length > 0;
  };
  // Visible text without icons and other aria-hidden parts (what a screen reader would announce).
  const text = (el) => {
    if (!el.querySelector("[aria-hidden='true']")) return el.innerText || el.textContent || "";
    const c = el.cloneNode(true);
    c.querySelectorAll("[aria-hidden='true']").forEach((x) => x.remove());
    return c.textContent || "";
  };
  const byId = (ids) => (ids || "").split(/\s+/).map((i) => document.getElementById(i)).filter(Boolean);
  const name = (el) => {
    const aria = el.getAttribute("aria-label");
    if (aria) return clean(aria);
    const lb = byId(el.getAttribute("aria-labelledby")).map((e) => e.innerText).join(" ");
    if (clean(lb)) return clean(lb);
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) {
      if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l && clean(l.innerText)) return clean(l.innerText); }
      const wrap = el.closest("label");
      if (wrap) {
        const c = wrap.cloneNode(true);
        c.querySelectorAll("input,select,textarea,option").forEach((x) => x.remove());
        if (clean(c.innerText || c.textContent)) return clean(c.innerText || c.textContent);
      }
      return clean(el.getAttribute("placeholder") || el.getAttribute("title") || el.getAttribute("name") || "");
    }
    return clean(text(el) || el.getAttribute("title") || el.getAttribute("value") || "");
  };
  const region = (el) => {
    if (el.closest("dialog[open],[role=dialog],[role=alertdialog]")) return "dialog";
    if (el.closest("nav,[role=navigation],[role=tablist],[role=menubar],[role=menu]")) return "nav";
    if (el.closest("header,[role=banner]")) return "header";
    if (el.closest("aside,[role=complementary]")) return "aside";
    if (el.closest("footer,[role=contentinfo]")) return "footer";
    return "main";
  };
  const selected = (el) => el.getAttribute("aria-selected") === "true" || el.hasAttribute("aria-current") ||
    el.classList.contains("active") || el.getAttribute("aria-pressed") === "true";
  const all = (sel) => [...document.querySelectorAll(sel)].filter(visible);

  const navSel = ["nav a", "nav button", "[role=navigation] a", "[role=navigation] button", "[role=tab]",
                  "[role=tablist] button", "[role=menubar] [role=menuitem]", "[role=menu] [role=menuitem]",
                  ...(navSelectors || [])].join(",");
  const navEls = all(navSel);
  const navSet = new Set(navEls);
  if (mark) {   // mark the n-th visible menu item with this name so Playwright can click it like a user
    document.querySelectorAll("[data-scout-target]").forEach((e) => e.removeAttribute("data-scout-target"));
    const hit = navEls.filter((el) => name(el) === mark.name)[mark.occurrence || 0];
    if (hit) hit.setAttribute("data-scout-target", "1");
    return { marked: !!hit };
  }
  const nav = navEls.map((el, i) => ({ name: name(el), selected: selected(el), tag: el.tagName.toLowerCase(),
    group: clean(el.closest("nav,[role=navigation],[role=tablist],[role=menubar],[role=menu]")?.getAttribute("aria-label") || ""),
    index: i, ...(el.hasAttribute("aria-expanded") ? { expanded: el.getAttribute("aria-expanded") === "true" } : {}), disabled: !!(el.disabled || el.getAttribute("aria-disabled") === "true"), ...(rootOnceSelector && el.matches(rootOnceSelector) && el.id
      ? { root_once_id: el.id } : {}) })).filter((n) => n.name);

  const buttons = all("button,[role=button],input[type=button],input[type=submit]")
    .filter((el) => !navSet.has(el))
    .map((el) => ({ name: name(el), disabled: !!(el.disabled || el.getAttribute("aria-disabled") === "true"), region: region(el) }))
    .filter((b) => b.name);
  const origin = location.origin;
  const links = all("a[href]").filter((el) => !navSet.has(el)).map((el) => {
    let href = "";
    try { const u = new URL(el.getAttribute("href"), location.href); href = u.origin === origin ? u.pathname + u.hash : "external"; } catch { href = "?"; }
    return { name: name(el), href, region: region(el) };
  }).filter((l) => l.name);
  const fields = all("input:not([type=hidden]):not([type=button]):not([type=submit]),select,textarea").map((el) => ({
    label: name(el), type: el.tagName === "SELECT" ? "select" : el.tagName === "TEXTAREA" ? "textarea" : (el.type || "text"),
    required: !!el.required, region: region(el),
    options: el.tagName === "SELECT" ? [...el.options].slice(0, 20).map((o) => clean(o.text)) : undefined,
  }));
  const tables = all("table,[role=grid],[role=table]").map((t) => ({
    headers: [...t.querySelectorAll("th,[role=columnheader]")].map((h) => clean(h.innerText)).filter(Boolean).slice(0, 30),
    rows: t.querySelectorAll("tbody tr,[role=row]").length,
  }));
  const dialogs = all("dialog[open],[role=dialog],[role=alertdialog]").map((d) => ({
    name: clean(d.getAttribute("aria-label") || byId(d.getAttribute("aria-labelledby")).map((e) => e.innerText).join(" ")
      || d.querySelector("h1,h2,h3")?.innerText || ""),
  }));
  const headings = all("h1,h2,h3,[role=heading]").map((h) => ({ level: Number(h.tagName[1]) || Number(h.getAttribute("aria-level")) || 2, text: clean(h.innerText) }))
    .filter((h) => h.text);
  const landmarks = all("header,nav,main,aside,footer,[role=banner],[role=navigation],[role=main],[role=complementary],[role=search],form")
    .map((el) => `${el.getAttribute("role") || el.tagName.toLowerCase()}${el.getAttribute("aria-label") ? ":" + clean(el.getAttribute("aria-label")) : ""}`);
  // Technical identity of the screen, read from what the application already has (never added for SCOUT):
  // data-testid, the selected menu items / tabs (aria-current, aria-selected), labelled regions.
  const testids = [...new Set(all("[data-testid]").map((e) => clean(e.getAttribute("data-testid"))))].slice(0, 40);
  const regions = [...new Set(all("[aria-label]").filter((e) => /^(SECTION|ASIDE|NAV|MAIN|FORM|DIALOG)$/.test(e.tagName) ||
    ["region", "dialog", "navigation", "complementary", "main", "form"].includes(e.getAttribute("role")))
    .map((e) => clean(e.getAttribute("aria-label"))))].slice(0, 20);
  return { url: location.href, path: location.pathname + location.hash, title: clean(document.title),
           testids, regions,
           headings, nav, buttons, links, fields, tables, dialogs, landmarks: [...new Set(landmarks)],
           forms: all("form").length };
}
