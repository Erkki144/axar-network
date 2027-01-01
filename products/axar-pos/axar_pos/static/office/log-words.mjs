// AXAR ONE — office: the activity log in words. Every event the server writes has a name here.
export const EVENT_ET = {
  'bootstrap.owner': 'Omanik loodud', 'login.password': 'Kontori sisselogimine', 'login.pin': 'Kassa PIN-sisselogimine',
  logout: 'Väljalogimine', 'session.revoked': 'Sessioon lõpetatud', 'device.enroll': 'Seade seotud',
  'device.revoke': 'Seade tühistatud', 'enroll_code.create': 'Sidumiskood loodud', 'staff.create': 'Töötaja lisatud', 'staff.renamed': 'Töötaja nimi muudetud', 'staff.roles_set': 'Töötaja rollid muudetud',
  'staff.pin_set': 'PIN muudetud', 'staff.registers_set': 'Kassaõigused muudetud', 'staff.credentials_set': 'Kontori ligipääs antud',
  'staff.deactivate': 'Töötaja deaktiveeritud', 'staff.return': 'Töötaja tagasi tööl', 'drawer.closed_in_office': 'Vahetus suletud kontoris', 'pos_settings.changed': 'Kassa seaded muudetud',
  'stock.item_created': 'Laokaup lisatud', 'stock.supplier_created': 'Tarnija lisatud', 'stock.recipe_saved': 'Retsept salvestatud', 'stock.dish_card_saved': 'Valmistamise juhis salvestatud',
  'stock.dish_picture_added': 'Roa pilt lisatud', 'stock.dish_picture_removed': 'Roa pilt eemaldatud', 'stock.dish_picture_first': 'Roa pilt esimeseks',
  'stock.warehouse_created': 'Ladu lisatud', 'stock.warehouse_changed': 'Ladu muudetud', 'stock.transferred': 'Kaup liigutatud',
  'stock.produced': 'Partii toodetud', 'pricing.list_created': 'Hinnakiri lisatud', 'catalog.imported': 'Tooted loetud sisse failist',
  'stock.offer_linked': 'Toote laokaup muudetud', 'receipt_series.changed': 'Tšekiseeria muudetud', 'card.late_approval': 'Kaardimakse hiline kinnitus',
  'card.provider_mismatch': 'Kaardimakse lahknevus', 'sync.conflict': 'Võrguühenduseta kirje konflikt',
  'sync.chain_broken': 'Võrguühenduseta kirjete ahel katki', 'sync.added_to_closed_shift': 'Ootel kirje lisati oma suletud vahetusse', 'sync.older_price_accepted': 'Kassa müük võeti vastu varasema kinnitatud hinnaga', 'sync.discount_accepted': 'Kassas antud soodustus kinnitati tagantjärele', 'sync.refund_without_stock': 'Kassa tagastus: raha kirjas, laoseis ei muutunud (müük ei võtnud laost)', 'sync.refund_money_only': 'Kassa tagastus võeti vastu ainult rahana, laoseis ei muutunud', 'sync.quarantine_dismissed': 'Võrguühenduseta kirje tagasi lükatud',
  // products, prices and the till menu
  'catalog.combo_proposed': 'Komplekt esitatud kinnitamiseks', 'catalog.combo_approved': 'Komplekt kinnitatud',
  'catalog.combo_rejected': 'Komplekti ettepanek tagasi lükatud', 'catalog.combo_active': 'Komplekt müüki pandud või müügilt võetud',
  'catalog.discount_saved': 'Soodustus salvestatud', 'catalog.discount_limit': 'Toote soodustuse piir muudetud',
  'catalog.extra_added': 'Lisand tootele lisatud', 'catalog.extra_removed': 'Lisand tootelt eemaldatud',
  'catalog.group_saved': 'Tooterühm salvestatud', 'catalog.groups_ordered': 'Tooterühmade järjekord muudetud', 'catalog.headings_adopted': 'Kassa pealkirjadest tehti rühmad',
  'catalog.products_regrouped': 'Tooted tõsteti teise rühma', 'pricing.cost_limit': 'Toorainekulu piir muudetud', 'pricing.lists_imported': 'Müügikohtade hinnad loetud sisse failist',
  'pricing.time_price_proposed': 'Ajahind esitatud kinnitamiseks', 'pricing.time_price_approved': 'Ajahind kinnitatud',
  'pricing.time_price_rejected': 'Ajahinna ettepanek tagasi lükatud', 'pricing.time_price_ended': 'Ajahind lõpetatud',
  'pricing.own_list': 'Koht sai oma hinnakirja', 'pricing.prices_proposed': 'Hind esitatud kinnitamiseks', 'product.sold_out': 'Toode märgitud otsas olevaks', 'product.available': 'Toode jälle müügil',
  'menu.draft_saved': 'Kassamenüü mustand salvestatud', 'menu.published': 'Kassamenüü avaldatud', 'menu.reused': 'Kassamenüü võetud teisest kohast', 'catering.offer_saved': 'Cateringi pakkumine salvestatud', 'catering.offer_marked': 'Cateringi pakkumise vastus märgitud', 'catering.menu_saved': 'Cateringi menüü salvestatud', 'catering.draft_revision': 'Cateringu mustand salvestatud',
  // places, days, money
  'location.created': 'Koht lisatud', 'location.changed': 'Koht muudetud', 'location.building': 'Koha hoone muudetud', 'building.changed': 'Hoone nimi muudetud', 'register.created': 'Kassa lisatud', 'register.changed': 'Kassa muudetud',
  'day.closed': 'Päev suletud (Z)', 'bank.line_decided': 'Pangarea otsus',
  // stock
  'stock.item_changed': 'Laokaup muudetud', 'stock.item_renamed': 'Laokaup ümber nimetatud', 'stock.item_group_saved': 'Laorühm salvestatud', 'stock.items_imported': 'Laokaubad loetud sisse failist',
  'stock.items_regrouped': 'Laokaubad tõsteti teise rühma', 'stock.level_changed': 'Miinimum muudetud', 'stock.line_checked': 'Vastuvõtu rida kontrollitud', 'stock.order_placed': 'Tellimus tehtud', 'stock.order_closed': 'Tellimus suletud',
  'stock.pack_created': 'Pakend lisatud', 'stock.pack_changed': 'Pakend muudetud', 'stock.supplier_changed': 'Tarnija muudetud', 'stock.supplier_name_learned': 'Tarnija nimetus seotud laokaubaga',
  'stock.document_corrected': 'Ostudokument parandatud', 'stock.document_cancelled': 'Ostudokument tühistatud', 'stock.credit_saved': 'Tarnija kreeditarve salvestatud', 'stock.credit_taken_back': 'Tarnija kreeditarve tagasi võetud',
  'stock.source_archived': 'Saatelehe originaal salvestatud', 'stock.recipe_goods_changed': 'Retsepti kaup vahetatud', 'stock.recipes_imported': 'Retseptid loetud sisse failist', 'stock.batch_recipes_imported': 'Partii retseptid loetud sisse failist',
  'stock.transfer_batch': 'Mitu kaupa liigutatud', 'stock.written_off': 'Kaup maha kantud', 'stock.event_goods': 'Sündmuse kaup laost võetud või tagasi toodud', 'stock.count.posted': 'Inventuur kinnitatud',
  // people
  'people.invite': 'Töötaja kutsutud oma lehele', 'people.activate': 'Töötaja avas oma lehe', 'people.access.set': 'Töötaja lehe õigused muudetud', 'people.access.invalidate': 'Töötaja lehe õigused lõpetatud',
  'people.access.template': 'Õiguste mall salvestatud', 'people.contract.read': 'Leping avatud', 'people.contract.read_ack': 'Leping loetuks märgitud', 'people.planning_settings': 'Graafiku seaded muudetud',
  'people.position_create': 'Amet lisatud', 'people.position_change': 'Amet muudetud', 'people.time.review': 'Tööaeg üle vaadatud', 'people.time.approve': 'Tööaeg kinnitatud',
  // food safety
  'safe.form_draft': 'Enesekontrolli vormi mustand salvestatud', 'safe.observation': 'Enesekontrolli mõõtmine kirja pandud', 'safe.original_read': 'Enesekontrolli originaal avatud', 'safe.plan_published': 'Enesekontrolli plaan avaldatud',
};
const APPROVAL_ET = { refund: 'tagastus', drawer_close: 'kassa sulgemine vahega', drawer_cash_out: 'sularaha väljamakse',
  order_void: 'köögile saadetud rea tühistamine', bill_discount: 'kogu arve soodustus', discount: 'soodustus' };
const DEVIATION_ET = { action: 'parandus kirja pandud', recheck: 'uuesti mõõdetud', verify: 'üle vaadatud' };
const CONTRACT_ET = { draft: 'mustand', review: 'antud tutvumiseks', withdrawn: 'tagasi võetud' };
export const OUTCOME_ET = { ok: 'korras', fail: 'ebaõnnestus', locked: 'lukustatud', denied: 'keelatud', refused: 'tagasi lükatud',
  grant: 'õigus eemaldatud', conflict: 'konflikt' };
const MANY_ET = { 'approval.': ['Juhataja kinnitus', APPROVAL_ET], 'safe.deviation.': ['Enesekontrolli kõrvalekalle', DEVIATION_ET], 'people.contract.': ['Leping', CONTRACT_ET] };
/** What happened, in words. A name without words is a fault that tests/test_log_words.py stops. */
export function eventEt(e) {
  if (EVENT_ET[e]) return EVENT_ET[e];
  for (const [start, [what, words]] of Object.entries(MANY_ET)) if (e.startsWith(start)) return `${what}: ${words[e.slice(start.length)] || e.slice(start.length)}`;
  return e;
}
