/** The button that saves a form, on a strip of its own: on a computer the strip waits at the lower edge of the window. */
export function saveBar(...buttons) {
  const bar = document.createElement('div'); bar.className = 'save-bar'; bar.append(...buttons); return bar;
}
