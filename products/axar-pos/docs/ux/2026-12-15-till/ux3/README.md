# UX-3: the other till views and the office, WCAG 2.2 AA and 48 px targets

Part of the #60 UX gate (owner 15.12), after UX-2 (sale view, #166).

`before-1024x768.txt` is the survey of `main` at 8cddf52. Each `L` line is low-contrast text:
ratio, px, count, selector, colour on background. Each `S` line is a target under 48 × 48 px.

## Found

| View | Before | Fix |
|---|---|---|
| Tables | "Vaba" 2.65:1, "Arve avatud …" 3.41:1 (11 px) | #5a6e6a 5.4:1, #7d5a24 5.6:1 |
| Kitchen | ticket time 2.82:1 (10 px); station filters and "Märgi valmis" 44 px | #5a6e6a 11 px; 48 px |
| Pickup | empty "—" 1.94:1 (61 px, needs 3:1) | #7f918b 3.3:1 |
| Shift | stat labels 2.95:1, stat lines 2.3:1 (10 px); empty line 3.39:1 | #4f6a62, #5a6e6a 11 px, #55696a |
| Office, every tab | brand 1.44 / 2.36:1 on the white bar; field labels 4.29:1; empty floor cells 2.18:1 | #2b7a62, #5a6e6a, #4f6460, #5a6e6a |
| Office, every tab | fields, selects, buttons, catalog rows and sections 44 px; phone nav 40 px; "Vaba summa" checkbox 13 px | 48 px; the checkbox label row is the 48 px target |

## Checks

`tests_e2e/test_views_contrast_ui.py` covers:

- **Till:** tables (one free table, one open), kitchen with a ticket, pickup and shift, at 1024×768 and 390×844.
- **Office:** all 12 tabs, at 1280×800 and 390×844.

All 4 tests fail on the old CSS and pass after the fix.
