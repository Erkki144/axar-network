// A small reader of shell text: which commands would run, with which words.
// Quoted text stays one word, so `grep "git push origin main"` is only a grep.
// Values it cannot know ($(...), unset variables) are marked with UNKNOWN.

export const UNKNOWN = "\u0001";
const OPEN = "\u0002"; // OPEN name CLOSE: a variable to fill in later
const CLOSE = "\u0003";
const NAME = /^[A-Za-z_][A-Za-z0-9_]*/;

/** Index just after the ")" that closes a "$(" whose content starts at `i`. */
function closeParen(s, i) {
  let depth = 1;
  let quote = "";
  for (; i < s.length; i++) {
    const c = s[i];
    if (c === "\\" && quote !== "'") i++;
    else if (quote) quote = c === quote ? "" : quote;
    else if (c === "'" || c === '"') quote = c;
    else if (c === "(") depth++;
    else if (c === ")" && --depth === 0) return i + 1;
  }
  return s.length;
}

/** @returns {{words: string[], writes: string[], input: string}[]} */
export function parse(src) {
  const out = [];
  const s = src.replace(/\r\n/g, "\n");
  let cmd = { words: [], writes: [], input: "" };
  let word = null;
  let redirect = ""; // "" | "write" | "read" | "heredoc" | "herestring"
  let waiting = []; // heredocs whose bodies start after this line
  let i = 0;

  const endWord = () => {
    if (word === null) return;
    if (redirect === "write") cmd.writes.push(word);
    else if (redirect === "herestring") cmd.input += word;
    else if (redirect.startsWith("heredoc")) waiting.push({ cmd, end: word, tabs: redirect === "heredoc-" });
    else if (!redirect) cmd.words.push(word);
    redirect = "";
    word = null;
  };
  const endCommand = () => {
    endWord();
    if (cmd.words.length || cmd.writes.length) out.push(cmd);
    cmd = { words: [], writes: [], input: "" };
  };
  const add = (t) => { word = (word ?? "") + t; };
  // `$...` or a backtick at s[i]: adds its marker and moves past it.
  const dollar = () => {
    if (s[i] === "`") {
      const end = s.indexOf("`", i + 1);
      const stop = end < 0 ? s.length : end;
      out.push(...parse(s.slice(i + 1, stop)));
      add(UNKNOWN);
      i = stop + 1;
      return;
    }
    if (s[i + 1] === "(") {
      const end = closeParen(s, i + 2);
      if (s[i + 2] !== "(") out.push(...parse(s.slice(i + 2, end - 1)));
      add(UNKNOWN);
      i = end;
      return;
    }
    const braced = s[i + 1] === "{";
    const name = NAME.exec(s.slice(i + (braced ? 2 : 1)))?.[0];
    if (braced) {
      const end = s.indexOf("}", i);
      const stop = end < 0 ? s.length : end;
      add(name && stop === i + 2 + name.length ? OPEN + name + CLOSE : UNKNOWN);
      i = stop + 1;
    } else if (name) {
      add(OPEN + name + CLOSE);
      i += 1 + name.length;
    } else if (/[0-9@*#?!$-]/.test(s[i + 1] ?? "")) {
      add(UNKNOWN);
      i += 2;
    } else {
      add("$");
      i++;
    }
  };

  while (i < s.length) {
    const c = s[i];
    if (c === "\\") {
      if (s[i + 1] !== "\n") add(s[i + 1] ?? "");
      i += 2;
    } else if (c === "'") {
      const end = s.indexOf("'", i + 1);
      const stop = end < 0 ? s.length : end;
      add(s.slice(i + 1, stop));
      i = stop + 1;
    } else if (c === '"') {
      add("");
      i++;
      while (i < s.length && s[i] !== '"') {
        if (s[i] === "\\" && /["\\$`\n]/.test(s[i + 1] ?? "")) {
          if (s[i + 1] !== "\n") add(s[i + 1]);
          i += 2;
        } else if (s[i] === "$" || s[i] === "`") dollar();
        else add(s[i++]);
      }
      i++;
    } else if (c === "$" && s[i + 1] === "'") {
      i++; // $'...': read the quoted text as it is
    } else if (c === "$" || c === "`") {
      dollar();
    } else if (c === "#" && word === null) {
      while (i < s.length && s[i] !== "\n") i++;
    } else if (c === "\n") {
      endCommand();
      i++;
      for (const h of waiting) {
        const lines = [];
        while (i < s.length) {
          const nl = s.indexOf("\n", i);
          const stop = nl < 0 ? s.length : nl;
          const line = s.slice(i, stop);
          i = stop + 1;
          if ((h.tabs ? line.replace(/^\t+/, "") : line) === h.end) break;
          lines.push(line);
        }
        h.cmd.input += lines.join("\n");
      }
      waiting = [];
    } else if (c === " " || c === "\t") {
      endWord();
      i++;
    } else if (c === "&" && s[i + 1] === ">") {
      endWord();
      redirect = "write";
      i += s[i + 2] === ">" ? 3 : 2;
    } else if (c === ">" || c === "<") {
      if (word !== null && /^\d+$/.test(word)) word = null; // the 2 of 2>file
      endWord();
      const op = /^(<<<|<<-|<<|<>|<&|<|>>|>&|>\||>)/.exec(s.slice(i))[0];
      i += op.length;
      if (op === ">&" && /[\d-]/.test(s[i] ?? "")) i++; // 2>&1 writes no file
      else redirect = { "<<<": "herestring", "<<-": "heredoc-", "<<": "heredoc" }[op] ?? (op.includes(">") ? "write" : "read");
    } else if (";|&()".includes(c)) {
      endCommand();
      i++;
    } else {
      add(c);
      i++;
    }
  }
  endCommand();
  return out;
}

/** Fills in the variables the same command text has set; others become UNKNOWN. */
export function expand(word, vars) {
  return word.replace(new RegExp(`${OPEN}([^${CLOSE}]*)${CLOSE}`, "g"), (_, n) => vars.get(n) ?? UNKNOWN);
}
