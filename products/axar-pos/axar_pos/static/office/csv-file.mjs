// A sales file for the accountant. When a till has not been in touch, its sales may be missing from the file: the server
// says so in a header, and the name of the file and the message carry it on. The rows stay as they are, so a program
// that reads the file is not disturbed.

export function saveCsv({ data, headers }, name, announce, said = 'CSV laaditud.') {
  const missing = Number(headers?.get('x-axar-silent-tills') || 0);
  const url = URL.createObjectURL(new Blob([data], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a'); a.href = url; a.download = missing ? name.replace(/\.csv$/, '-poolik.csv') : name;
  document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  announce(missing ? `CSV laaditud, aga müügid võivad puududa: ${missing === 1 ? '1 kassa ei ole' : `${missing} kassat ei ole`} ühendust võtnud. Laadi fail hiljem uuesti.` : said);
}
