import { Checkbox } from "@/components/ui/checkbox";
import { base44 } from "@/api/base44Client";

// One product card, many menus: ticking a menu adds the SAME product there (no copy is made).
export default function ProductMenus({ product, groups, onChanged }) {
  const toggle = async (name, on) => {
    const now = new Set(product.menu_groups || []);
    if (on) now.add(name); else now.delete(name);
    await base44.entities.MenuProduct.update(product.id, { menu_groups: [...now] });
    onChanged();
  };
  return (
    <div className="rounded-md border p-3" data-product-card={product.name}>
      <p className="font-medium">{product.name}</p>
      <p className="text-xs text-muted-foreground">
        Müügigrupp: {product.sales_group || "—"} · Laogrupi soovitus: {product.stock_group_suggestion || "—"}
      </p>
      <div className="mt-2 flex flex-wrap gap-3">
        {groups.map((g) => (
          <label key={g.id} className="flex items-center gap-2 text-sm min-h-11">
            <Checkbox
              checked={(product.menu_groups || []).includes(g.name)}
              onCheckedChange={(v) => toggle(g.name, v === true)}
              aria-label={`${product.name} menüüs ${g.name}`}
            />
            {g.name} ({g.place})
          </label>
        ))}
      </div>
    </div>
  );
}
