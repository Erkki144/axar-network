# till-lab (AXAR LAB ↔ Base44)

The till vertical slice (PIN → products → bill → kitchen → split by guest → card/cash → kitchen ready).
It uses synthetic data only, runs in the browser only, and has no Base44 SDK, entities or network calls.
Claude wrote it here and pushed it into the Base44 LAB app with the MCP file tools, which cost no credits.
The Base44 builder AI was not used for this slice.

| | |
|---|---|
| Base44 app | AXAR LAB app (`69d70363a7345241f6bc2db9`), route `/kassa` |
| Base44 checkpoint | `6b25f31ed05b07d0ceb04bb8` (git `8a057bb`) |
| Build in the Base44 sandbox | `npm run build` exit 0; `eslint` 0 errors |
| Preview in Base44 | not opened: the preview needs a Base44 login and its host is not allowlisted here |

sha256 values, computed in the Base44 sandbox and here (identical):

| File | sha256 |
|---|---|
| src/lib/axarContract.js | 10dc074ba2708b4d4c1cfdd5d4545e8b87aa2d17bbf3531b8910838ef0cc2723 |
| src/pages/TillLab.jsx | d2d745ef1a156b67c020ddf34da5ff61a2bd76831bfe6496f6a84edb33795320 |

`axarContract.js` simulates AXAR rules so the UX shows the same numbers the core would:

- cents and VAT-inclusive prices;
- `vat_from_gross` with half-up rounding;
- cash rounded to 5 cents;
- a card payment cannot exceed the amount due;
- the split invariant: guests plus unassigned equals the bill;
- the stock badge is derived from stock.

`test/contract.test.mjs` checks these values against AXAR, for example 12,40 € → 2,40 € VAT. This file is not an authority: in a real till the AXAR server decides.

Local run: `cd harness && npm ci && npm run build && node measure.mjs out/` (see `research/till-lab-comparison.md`).
