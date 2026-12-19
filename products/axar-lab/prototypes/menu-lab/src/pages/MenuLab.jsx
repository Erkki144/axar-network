import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { base44 } from "@/api/base44Client";
import { Input } from "@/components/ui/input";
import MenuColumn from "@/components/lab/MenuColumn";
import ProductMenus from "@/components/lab/ProductMenus";

const page = (r) => (Array.isArray(r) ? r : r?.items || []);

export default function MenuLab() {
  const qc = useQueryClient();
  const groups = useQuery({ queryKey: ["menu-groups"], queryFn: async () => page(await base44.entities.MenuGroup.list("sort")) });
  const products = useQuery({ queryKey: ["menu-products"], queryFn: async () => page(await base44.entities.MenuProduct.list("name")) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["menu-products"] });
  const [query, setQuery] = useState("");
  if (groups.isLoading || products.isLoading) return <p className="p-6">Laadin…</p>;
  const q = query.trim().toLowerCase();
  const filteredProducts = q
    ? products.data.filter((p) => (p.name || "").toLowerCase().includes(q))
    : products.data;
  return (
    <main className="mx-auto max-w-6xl p-4 md:p-8 flex flex-col gap-6">
      <header>
        <p className="text-sm text-muted-foreground">AXAR LAB · sünteetilised andmed · prototüüp</p>
        <h1 className="text-3xl font-bold">Kassamenüüd ja müügitooted (G2)</h1>
        <p className="text-muted-foreground">Üks tootekaart võib olla mitmes menüüs ja müügikohas. Laogrupp on ainult soovitus.</p>
      </header>
      <section className="grid gap-4 md:grid-cols-3" aria-label="Menüüd">
        {groups.data.map((g) => <MenuColumn key={g.id} group={g} products={products.data} />)}
      </section>
      <section className="flex flex-col gap-3" aria-label="Tootekaardid">
        <h2 className="text-xl font-semibold">Tootekaardid</h2>
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Otsi toodet nime järgi…"
            aria-label="Otsi tootekaarte nime järgi"
            className="pl-9"
          />
        </div>
        {filteredProducts.length === 0 && (
          <p className="text-sm text-muted-foreground">Selle otsinguga tooteid ei leitud.</p>
        )}
        {filteredProducts.map((p) => <ProductMenus key={p.id} product={p} groups={groups.data} onChanged={refresh} />)}
      </section>
    </main>
  );
}