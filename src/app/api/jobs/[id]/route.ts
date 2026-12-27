import { legacyMarketplaceGate } from '@/lib/legacy-gate'

// Legacy marketplace routes are isolated from AXAR ONE. No DB, payment or AI imports.
export async function GET() {
  return legacyMarketplaceGate()
}
export async function POST() {
  return legacyMarketplaceGate()
}
