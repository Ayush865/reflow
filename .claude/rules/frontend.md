---
paths:
  - "frontend/**"
---

# Frontend rules (Reflow)

- Every visible control performs a real action through the API. No placeholder buttons, no disabled-looking controls that do nothing.
- Read and write sets, impact paths, and confidence are always shown on the plan screen. Do not hide them behind a tooltip only.
- Show "conservative" or "unknown" plainly when the plan has them. Never render a conservative plan as exact.
- Show estimates with their inputs and confidence. Label an estimate as an estimate everywhere it appears.
- Publish is a separate, explicit action. It must be disabled until the validation gate reports passed, and it must show the stale-head state if the base hash moved.
- Paginate or virtualise long partition lists. Do not render unbounded lists.
- Accessible: semantic elements, labelled form fields, keyboard operable, visible focus, colour is never the only signal.
- Responsive down to a narrow laptop width. Check the layout after each change.
- No fetch to any host other than the configured local API. No third-party scripts or CDN assets.
- Do not store secrets or tokens in local storage.
- Do not display raw business rows. Show IDs, counts and partition ranges.
- Type-check and lint before reporting done. Test files live under `frontend/tests`.
- Do not claim a view works unless it was exercised against the running API (or an e2e test covers it).
