# AXAR network repository — separated products

**Legacy Next.js marketplace at the root is quarantined.** Its historical source
is preserved in Git; routes return HTTP 410 without importing database, payment
or AI code. Automatic root Vercel Git deployments are disabled. Re-enablement
requires separate owner authorization and a complete security/business review.

AXAR ONE is the restaurant operating system in [products/axar-pos](products/axar-pos/README.md).
AXAR BUILD and SCOUT are independent tools in their own product directories.
Do not start or deploy the legacy root as AXAR ONE. Follow the product-specific
README and deployment safety gates.

This branch changes no existing deployment, database, external payment or AI account.
