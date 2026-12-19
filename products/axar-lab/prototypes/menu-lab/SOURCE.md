# menu-lab (Base44 → AXAR LAB)

Pulled read-only from the Base44 LAB app (synthetic data only) on 2026-12-19.

| | |
|---|---|
| Base44 checkpoint | `6b25e81ff59c37cb4dc0560e` (git `2c7f255`) |
| Framework | `vite_spa` (agent-profile) |
| Build in Base44 sandbox | `npm run build` exit 0, `eslint` exit 0 |

sha256 of every file, computed in the Base44 sandbox and here (identical):

| File | sha256 |
|---|---|
| src/pages/MenuLab.jsx | 073e72ba24cf32a93a1eacad8a2902ce17fdaaf52c9e449aec38082904c4bb7a |
| src/components/lab/MenuColumn.jsx | ad2135f5e5ca886a466a3a98453131b410ea59770a4e4171a6232e35c046d0b0 |
| src/components/lab/ProductMenus.jsx | 762e875c8d5db370354ceb01a62a71edbfbdbbd0eb2c914ea26a77777f4ad237 |
| base44/entities/MenuGroup.jsonc | ac808daad5b66484fae4a6c265ebe497d262741046f462292c298c52c977d8d2 |
| base44/entities/MenuProduct.jsonc | c256cf216c71c3ccd1fc46ff45c5247073f0d2d58ee5c15c5288d11d39973bc9 |
| base44/entities/StockGroup.jsonc | 6980c17da0d4f666cdd0c80defa5231c12cd3398e853bf9a5a7c8afbd2f62aba |

Base44 re-serialises entity files (2-space JSON, no trailing newline); the files here are in that form.
This code is a UX reference. It is NOT shipped: an adopted idea is rebuilt on the AXAR API.
