import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export default function MenuColumn({ group, products }) {
  const shown = products.filter((p) => (p.menu_groups || []).includes(group.name));
  return (
    <Card data-menu-group={group.name}>
      <CardHeader className="pb-2">
        <CardTitle className="text-base flex items-center justify-between gap-2">
          <span>{group.name}</span>
          <Badge variant="secondary">{group.place}</Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {shown.length === 0 && <p className="text-sm text-muted-foreground">Selles menüüs tooteid pole.</p>}
        {shown.map((p) => (
          <div key={p.id} data-product={p.name} className="flex items-center justify-between rounded-md border px-3 py-2 min-h-12">
            <span className="font-medium">{p.name}</span>
            <span className="text-sm text-muted-foreground">{((p.price_cents || 0) / 100).toFixed(2)} €</span>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
