// Legacy AXAR Network marketplace is not part of AXAR ONE.
// No env flag may activate these old endpoints before an access-control,
// side-effect and webhook idempotency review and explicit owner approval.
export function legacyMarketplaceGate(): Response {
  return Response.json(
    { error: 'Legacy marketplace is disabled' },
    { status: 410, headers: { 'Cache-Control': 'no-store' } },
  )
}
