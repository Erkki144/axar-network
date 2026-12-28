// What the server says when it refuses something in the office set-up or at sign-in, in Estonian.
// tests/test_office_forms.py: every refusal a person can meet in these forms is here, and nothing else is.

export const SAID = [
  [/wrong login, password or code/, () => 'Kasutajanimi, parool või kood on vale. Oota rakenduses uut koodi ja proovi uuesti.'],
  [/too many failed logins/, () => 'Liiga palju valesid katseid. Oota veidi ja proovi siis uuesti.'],
  [/a place with code (\S+) already exists/, (m) => `Koht koodiga ${m[1]} on juba olemas. Kood peab olema ettevõttes ainulaadne.`],
  [/a till with code (\S+) already exists/, (m) => `Kassa koodiga ${m[1]} on juba olemas. Kood peab olema ettevõttes ainulaadne.`],
  [/close the drawer of this till/, () => 'Selle kassa sahtel on avatud. Sulge enne sahtel.'],
  [/a kitchen with this name already exists here/, () => 'Sellise nimega köök on siin kohas juba olemas.'],
  [/(?:register|kitchen) is not at this place/, () => 'See kassa või köök ei ole enam siin kohas. Ava vaade uuesti.'],
  [/one route per till and station/, () => 'Ühel kassal saab igal real olla üks köök.'],
  [/the table has an open bill/, () => 'Laual on lahti arve. Võta makse vastu, tõsta arve teisele lauale või ühenda see enne.'],
  [/a table with this code already exists/, () => 'Sellise koodiga laud on juba olemas. Jäta kood tühjaks, siis tuleb see ise.'],
  [/floor map is taken by (.+)/, (m) => `Sellel ruudul on juba ${m[1]}. Vali teine ruut.`],
  [/floor map was just taken/, () => 'See ruut võeti just ära. Vali teine ruut.'],
  [/give both map_row and map_col/, () => 'Vali laua koht kaardil uuesti.'],
  [/a staff member with this name already exists/, () => 'Sellise nimega töötaja on juba olemas. Lisa nimele täht või perekonnanimi.'],
  [/could not find a free PIN/, () => 'Vaba PIN-i ei leitud. Proovi uuesti.'],
  [/PIN identity needs/, () => 'Serveris puudub PIN-ide salavõti. Selle paneb paika süsteemi paigaldaja.'],
  [/at least one role is required|unknown role/, () => 'Vali roll.'],
  [/only an owner can grant the owner role/, () => 'Omaniku rolli saab anda ainult omanik.'],
  [/register (\S+) is not active/, (m) => `Kassa ${m[1]} on välja lülitatud. Ava vaade uuesti.`],
  [/give the staff member a role at this register's location first/, () => 'Töötajal pole selles kohas rolli.'],
  [/only an owner can manage an owner/, () => 'Omaniku andmeid saab muuta ainult omanik.'],
  [/only an owner can set back-office credentials/, () => 'Kontori ligipääsu saab anda ainult omanik.'],
  [/back-office login is only for managers and owners/, () => 'Kontori ligipääsu saab anda ainult juhatajale või omanikule.'],
  [/this login is already used/, () => 'See kasutajanimi on juba kasutusel. Vali teine.'],
  [/password must be (\d+)-/, (m) => `Parool peab olema vähemalt ${m[1]} märki.`],
  [/you cannot change your own roles/, () => 'Oma rolle ei saa ise muuta. Seda teeb teine omanik või juhataja.'],
  [/your own rights just changed/, () => 'Sinu enda õigused muutusid äsja. Ava kontor uuesti.'],
  [/this staff member was changed meanwhile/, () => 'Keegi muutis seda töötajat samal ajal. Midagi ei salvestatud. Vajuta „Loobu“ ja ava muutmine uuesti.'],
  [/this staff member already works here/, () => 'See töötaja on juba tagasi tööl. Ava vaade uuesti.'],
  [/this staff member is deactivated/, () => 'See töötaja on deaktiveeritud. Ava vaade uuesti.'],
  [/a staff member needs a readable name/, () => 'Sisesta nimi.'],
  [/you cannot deactivate yourself/, () => 'Iseennast ei saa deaktiveerida.'],
  [/manager or owner role required/, () => 'Selleks on vaja juhataja või omaniku õigust.'],
  [/managers may administer only their own locations/, () => 'Juhataja saab muuta ainult oma kohti. Ettevõtteülesed muudatused teeb omanik või kõigi kohtade juhataja.'],
  [/only the owner changes the refund limits/, () => 'Tagastuse piire saab muuta ainult omanik.'],
  [/(?:location|register|kitchen|table|device|staff member|invoice|bank line \d+) not found/, () => 'Seda enam ei leitud. Ava vaade uuesti.'],
  [/the bank line was decided meanwhile/, () => 'Keegi lahendas selle pangarea vahepeal. Vajuta „Värskenda“ ja vaata üle.'],
  [/this bank line and invoice now fit/, () => 'Arve või pangarida muutus vahepeal, midagi ei kantud. Vajuta „Värskenda“ ja vaata üle.'],
  [/bank line key already used/, () => 'See valik on juba saadetud. Vajuta „Värskenda“ ja vaata üle.'],
  [/a reason is required to close a bank line/, () => 'Kirjuta põhjus.'],
  [/^Viga 422$/, () => 'Mõni lahter on tühi, vigane või liiga pikk. Kontrolli andmeid.'],
];

/** The refusal in Estonian, or null when it is not one of these. */
export function said(e) {
  for (const [re, say] of SAID) { const m = re.exec(e?.message || ''); if (m) return say(m); }
  return null;
}
