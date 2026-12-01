# #81 PIN-only till: measured journey (30.11.2026)

The measurements come from a real server: real sessions, no demo identity, demo data only, simulated cash. They are produced by `tests_e2e/test_server_auth.py::test_pin_only_tap_journey_is_measured`, which writes the numbers to `AXAR_TAP_REPORT`.

| Viewport | Wrong PIN | Login (taps) | Login latency | Sale: product → pay → confirm (taps) | Page errors |
|---|---|---|---|---|---|
| 1366×768 | 5 taps → "Vale PIN." | **5** (4 digits + ✓) | 144–337 ms | 3 + typing the amount | 0 |
| 1024×768 | 5 taps → "Vale PIN." | **5** (4 digits + ✓) | 143–154 ms | 3 + typing the amount | 0 |

The latency is measured from the ✓ tap until the sales screen shows the cashier's name, on a local machine.

What the screens prove:

- `pin-screen-*.png`: only the keypad. There are no names and no register or tenant choice. The device, location and register appear only as information.
- `sale-done-*.png`: the cash sale is confirmed by the server. The register is the device's own (`#register-fixed-label`), and there is no `#register-select` in the DOM.
- The device info for the locked screen lists only the managers who can approve a step-up. Cashiers are not listed.

Found on the way, not fixed here: the receipt prints the cashier's internal ID ("Kassiir 4a94…") instead of their name. That needs a separate small fix in the receipt layout.
