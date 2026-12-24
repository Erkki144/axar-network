// PreToolUse guard for Claude Code (.claude/settings.json, docs/agents/GUARD_HOOKS.md).
// Refuses four things an agent must never do in this repository:
//   1. put anything on `main` (push, API merge, API file write);
//   2. deploy to production, promote or roll back;
//   3. change a database migration that is already merged;
//   4. commit or push a key or password.
// It is a seat belt against mistakes, not a security boundary: it reads the tool
// call as text and cannot see what a script does inside. GitHub branch protection,
// the approval-gated deploy workflow and the CI secret scan stay the real locks.
// No dependencies. A refusal never prints the secret it found.

import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, resolve } from "node:path";
import { UNKNOWN, expand, parse } from "./shell.mjs";

const PROTECTED = "main";
const DEPLOY_WORKFLOW = "deploy-production";
// Branches whose migrations count as merged: main and the PRIME integration branch.
const MERGED_REFS = ["refs/remotes/origin/main", "refs/remotes/origin/prime/*integrated*"];
const MIGRATION = /(^|\/)migrations\/versions\/[^/]+\.py$/;
const MAX = 256 * 1024 * 1024;

const SAY = {
  main: "main-harusse ei kirjuta agent kunagi. Lükka oma haru ja tee mustand-PR; main'i ühendab ainult omanik.",
  deploy: `tootmisse avaldab ainult omaniku kinnitatud töövoog ${DEPLOY_WORKFLOW} (docs/deploy/README.md). Agent seda ei käivita.`,
  literal: "kaitse ei näe, kuhu see kirjutab. Kirjuta haru, PR-i number või töövoo failinimi käsku otse välja.",
};

class Refusal extends Error {}
const refuse = (why) => { throw new Refusal(why); };

function git(dir, ...args) {
  return execFileSync("git", ["-C", dir, "-c", "core.quotepath=off", ...args], {
    encoding: "utf8", maxBuffer: MAX, stdio: ["ignore", "pipe", "ignore"], timeout: 40_000,
  });
}
function tryGit(dir, ...args) {
  try { return git(dir, ...args).trim(); } catch { return null; }
}

// ---------------------------------------------------------------- secrets

const SECRETS = [
  ["privaatvõti", /-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----/],
  ["AWS-i võti", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/],
  ["GitHubi võti", /\bgh[pousr]_[A-Za-z0-9]{36,}|\bgithub_pat_[A-Za-z0-9_]{40,}/],
  ["Anthropicu võti", /\bsk-ant-[A-Za-z0-9_-]{20,}/],
  ["OpenAI võti", /\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{40,}/],
  ["Stripe'i võti", /\b(?:sk|rk)_live_[A-Za-z0-9]{16,}|\bwhsec_[A-Za-z0-9+/]{24,}/],
  ["Google'i võti", /\bAIza[0-9A-Za-z_-]{35}\b/],
  ["Slacki võti", /\bxox[abprs]-[A-Za-z0-9-]{20,}/],
  ["Verceli võti", /\bvc[pkria]_[A-Za-z0-9]{24,}/],
  ["Supabase'i võti", /\bsb(?:p|_secret)_[A-Za-z0-9_]{24,}/],
  ["Resendi võti", /\bre_[A-Za-z0-9]{6,}_[A-Za-z0-9]{16,}/],
  // password = "..." with a long value of letters and digits that looks random
  ["parool või võti", /(?:passw(?:or)?d|secret|token|api_?key)["']?\s*[:=]\s*["']([A-Za-z0-9+/_=.-]{24,})["']/i, looksRandom],
];
const SECRET_FILE = /(^|\/)(?:\.env(?:\.(?!example$|sample$|template$)[^/]*)?|id_(?:rsa|dsa|ecdsa|ed25519)|[^/]+\.(?:pem|p12|pfx|keystore)|credentials\.json|service-account[^/]*\.json)$/i;

function looksRandom(value) {
  if (!/[a-z]/.test(value) || !/[A-Z]/.test(value) || !/\d/.test(value)) return false;
  let bits = 0;
  for (const c of new Set(value)) {
    const p = value.split(c).length / value.length - 1 / value.length;
    bits -= p * Math.log2(p);
  }
  return bits >= 4;
}

/** The kind of secret in `line`, never the secret. */
export function secretIn(line) {
  for (const [kind, re, also] of SECRETS) {
    const m = re.exec(line);
    if (m && !m[0].includes("EXAMPLE") && (!also || also(m[1]))) return kind;
  }
  return null;
}

function refuseSecret(kind, where) {
  refuse(`${where}: ${kind}. Võtmeid ja paroole hoidlasse ei panda; hoia need keskkonnas (env / GitHubi saladused) ja kui võti on päris, vaheta see välja.`);
}

function checkPatch(patch) {
  let file = "";
  for (const line of patch.split("\n")) {
    if (line.startsWith("+++ ")) {
      file = line.slice(4).replace(/^b\//, "").trim();
      if (SECRET_FILE.test(file)) refuseSecret("salajane fail", file);
    } else if (line.startsWith("+")) {
      const kind = secretIn(line);
      if (kind) refuseSecret(kind, file);
    }
  }
}

function checkText(text, where) {
  for (const line of text.split("\n")) {
    const kind = secretIn(line);
    if (kind) refuseSecret(kind, where);
  }
}

// ------------------------------------------------------------- migrations

function mergedRefs(dir) {
  const refs = (tryGit(dir, "for-each-ref", "--format=%(refname)", ...MERGED_REFS) ?? "").split("\n").filter(Boolean);
  // Without a PRIME ref we cannot tell; then what is committed here counts as merged.
  return refs.some((r) => r.includes("/prime/")) ? refs : [...refs, "HEAD"];
}

/** Blob ids of `rel` on the merged branches; empty when the file is new. */
function mergedBlobs(dir, rel) {
  return mergedRefs(dir).map((r) => tryGit(dir, "rev-parse", "--verify", "-q", `${r}:${rel}`)).filter(Boolean);
}

function refuseMigration(rel) {
  refuse(`${rel} on juba ühendatud migratsioon ja võib olla andmebaasides rakendatud. Ära muuda ega kustuta seda; lisa uus migratsioon. Kui see fail on tegelikult uus, tee enne: git fetch origin.`);
}

/** Refuses a direct change to one file when it is a merged migration. */
function checkMigrationPath(path, cwd) {
  const file = resolve(cwd, path.replace(/\\/g, "/"));
  if (!MIGRATION.test(file.replace(/\\/g, "/")) || !existsSync(dirname(file))) return;
  const prefix = tryGit(dirname(file), "rev-parse", "--show-prefix");
  if (prefix === null) return; // not in a git checkout, such as a scratch copy
  if (basename(file).includes("*") || mergedBlobs(dirname(file), prefix + basename(file)).length) {
    refuseMigration(prefix + basename(file));
  }
}

/** Refuses when a listed migration now differs from every merged version of it. */
function checkMigrationBlobs(dir, files, blobOf) {
  for (const rel of new Set(files.filter((f) => MIGRATION.test(f)))) {
    const merged = mergedBlobs(dir, rel);
    if (merged.length && !merged.includes(blobOf(rel))) refuseMigration(rel);
  }
}

// -------------------------------------------------------------------- git

const lines = (s) => s.split("\n").filter(Boolean);

function checkCommit(dir, everything) {
  const top = tryGit(dir, "rev-parse", "--show-toplevel");
  if (!top) return;
  const hasHead = tryGit(top, "rev-parse", "--verify", "-q", "HEAD") !== null;
  const range = everything && hasHead ? ["HEAD"] : ["--cached"];
  const names = lines(git(top, "diff", "--no-renames", "--name-only", ...range));
  checkMigrationBlobs(top, names, (rel) => (everything
    ? (existsSync(resolve(top, rel)) ? tryGit(top, "hash-object", "--", rel) : null)
    : tryGit(top, "rev-parse", "--verify", "-q", `:${rel}`)));
  checkPatch(git(top, "diff", "--no-ext-diff", "--no-color", "--no-renames", "-U0", ...range));
  if (!everything) return;
  for (const rel of lines(git(top, "ls-files", "--others", "--exclude-standard"))) {
    const file = resolve(top, rel);
    if (SECRET_FILE.test(rel)) refuseSecret("salajane fail", rel);
    if (statSync(file, { throwIfNoEntry: false })?.size < 5_000_000) checkText(readFileSync(file, "utf8"), rel);
  }
}

/** Last look before commits leave this computer. */
function checkOutgoing(dir, sources) {
  for (const src of sources) {
    const ref = tryGit(dir, "rev-parse", "--verify", "-q", `${src}^{commit}`);
    if (!ref) continue;
    const range = [ref, "--not", "--remotes"];
    const names = lines(git(dir, "log", "--format=", "--name-only", "--no-renames", ...range));
    checkMigrationBlobs(dir, names, (rel) => tryGit(dir, "rev-parse", "--verify", "-q", `${ref}:${rel}`));
    checkPatch(git(dir, "log", "-p", "-U0", "--format=", "--no-ext-diff", "--no-color", "--no-renames", ...range));
  }
}

/** Splits words into options and the rest; `valued` options take the next word. */
function split(words, valued) {
  const options = [];
  const rest = [];
  for (let i = 0; i < words.length; i++) {
    if (words[i] === "--") { rest.push(...words.slice(i + 1)); break; }
    if (!words[i].startsWith("-") || words[i] === "-") { rest.push(words[i]); continue; }
    options.push(words[i]);
    if (valued.includes(words[i])) options.push(words[++i] ?? "");
  }
  return { options, rest };
}

const isMain = (ref) => ref.replace(/^refs\/heads\//, "").replace(/^heads\//, "") === PROTECTED;

function checkPush(dir, words, state) {
  const { options, rest } = split(words, ["-o", "--push-option", "--receive-pack", "--exec", "--repo"]);
  if (options.some((o) => ["--all", "--branches", "--mirror"].includes(o))) refuse(SAY.main);
  const specs = rest.slice(options.some((o) => o.startsWith("--repo")) ? 0 : 1);
  const branch = state.branch ?? tryGit(dir, "symbolic-ref", "--short", "-q", "HEAD") ?? "";
  if (!specs.length) {
    const target = state.branch ? "" : tryGit(dir, "rev-parse", "--abbrev-ref", "@{push}") ?? "";
    if (branch === PROTECTED || target.endsWith(`/${PROTECTED}`)) refuse(SAY.main);
  }
  const sources = [];
  for (const spec of specs) {
    const [src, dst = src] = spec.replace(/^\+/, "").split(":");
    if (dst.includes(UNKNOWN)) refuse(`git push: ${SAY.literal}`);
    const to = dst === "HEAD" || dst === "@" ? branch : dst;
    if (isMain(to) || to.includes("*") || spec.replace(/^\+/, "") === ":") refuse(SAY.main);
    if (src && !src.includes(UNKNOWN)) sources.push(src);
  }
  checkOutgoing(dir, sources.length ? sources : ["HEAD"]);
}

function checkGit(words, cwd, state) {
  let dir = cwd;
  let i = 1;
  for (; i < words.length && words[i].startsWith("-"); i++) {
    if (words[i] === "-C") dir = resolve(dir, words[++i] ?? "");
    else if (["-c", "--git-dir", "--work-tree", "--namespace"].includes(words[i])) i++;
  }
  const sub = words[i];
  const args = words.slice(i + 1);
  if (!existsSync(dir)) dir = cwd;
  if (sub === "push" || sub === "send-pack") checkPush(dir, args, state);
  else if (sub === "add" || sub === "stage") {
    state.added = true;
    for (const a of args) if (SECRET_FILE.test(a)) refuseSecret("salajane fail", a);
  } else if (sub === "commit") {
    const { options, rest } = split(args, ["-m", "-F", "-C", "-c", "--message", "--file", "--author", "--date", "--fixup", "--trailer"]);
    const all = options.some((o) => o === "--all" || /^-[a-z]*a/.test(o));
    checkCommit(dir, state.added || all || rest.length > 0);
  } else if (sub === "rm" || sub === "mv") {
    for (const a of args) checkMigrationPath(a, dir);
  } else if (sub === "checkout" || sub === "switch") {
    const make = args.findIndex((a) => ["-b", "-B", "-c", "-C", "--create", "--orphan"].includes(a));
    const name = make >= 0 ? args[make + 1] : args.find((a) => !a.startsWith("-"));
    if (name && (make >= 0 || name === PROTECTED || tryGit(dir, "rev-parse", "--verify", "-q", `refs/heads/${name}`))) state.branch = name;
  }
}

// ----------------------------------------------------------------- GitHub

/** Merging is the owner's word; the guard only makes sure it never lands on main. */
function checkMerge(repo, number) {
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo) || !/^\d+$/.test(String(number))) refuse(`PR-i ühendamine: ${SAY.literal}`);
  let base = "";
  try {
    base = execFileSync("gh", ["api", `repos/${repo}/pulls/${number}`, "--jq", ".base.ref"], {
      encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], timeout: 20_000,
    }).trim();
  } catch { /* refused below */ }
  if (!base) refuse(`PR #${number}: sihtharu ei saanud kontrollida, seega ei ühenda. Proovi uuesti, kui GitHub vastab.`);
  if (base === PROTECTED) refuse(`PR #${number} läheks main-harusse; ${SAY.main}`);
}

function checkWorkflow(id) {
  const name = String(id ?? "");
  if (name.includes(DEPLOY_WORKFLOW)) refuse(SAY.deploy);
  if (!name || name.includes(UNKNOWN) || /^\d+$/.test(name)) refuse(`töövoo käivitamine: ${SAY.literal}`);
}

/** One write to the GitHub REST API. `fields` is null when the body is not visible. */
function checkGithubWrite(method, endpoint, fields) {
  if (method === "GET" || method === "HEAD") return;
  const path = endpoint.replace(/^https?:\/\/[^/]+/, "").replace(/^\/+/, "").replace(/\?.*$/, "");
  const branchField = (name) => {
    const value = fields?.get(name);
    if (value === undefined) refuse(`GitHubi API: väli "${name}" puudub või pole näha (vaikimisi main). ${SAY.literal}`);
    if (value.includes(UNKNOWN)) refuse(`GitHubi API: ${SAY.literal}`);
    if (isMain(value)) refuse(SAY.main);
  };
  const merge = /^repos\/([^/]+\/[^/]+)\/pulls\/([^/]+)\/(?:merge|ccr\/auto_merge)$/.exec(path);
  if (merge) return checkMerge(merge[1], merge[2]);
  if (/\/pulls\/[^/]+\/(?:merge|ccr\/auto_merge)$/.test(path)) refuse(`PR-i ühendamine: ${SAY.literal}`);
  if (/\/git\/refs\/heads\//.test(path)) {
    const ref = path.split("/git/refs/heads/")[1];
    if (ref.includes(UNKNOWN)) refuse(`GitHubi API: ${SAY.literal}`);
    if (ref === PROTECTED) refuse(SAY.main);
  }
  if (/\/git\/refs$/.test(path)) branchField("ref");
  if (/\/contents(\/|$)/.test(path)) branchField("branch");
  if (/\/merges$/.test(path)) branchField("base");
  if (/\/merge-upstream$/.test(path)) branchField("branch");
  if (new RegExp(`/branches/${PROTECTED}/`).test(path)) refuse(SAY.main);
  const run = /\/actions\/workflows\/([^/]+)\/dispatches$/.exec(path);
  if (run) checkWorkflow(run[1]);
  if (/\/(?:deployments|pending_deployments|deployment_protection_rule)(\/|$)|\/environments\/production(\/|$)/.test(path)) refuse(SAY.deploy);
}

function checkGh(words) {
  if (words[1] === "pr" && words[2] === "merge") refuse(`kasuta kuju, kust sihtharu on kontrollitav: gh api -X PUT repos/<omanik>/<hoidla>/pulls/<nr>/merge -f sha=<head>. ${SAY.main}`);
  if (words[1] === "workflow" && words[2] === "run") checkWorkflow(split(words.slice(3), ["-r", "--ref", "-R", "--repo", "-f", "-F", "--field", "--raw-field"]).rest[0]);
  if (words[1] !== "api") return;
  const fields = new Map();
  let method = "";
  let endpoint = "";
  let hidden = false;
  for (let i = 2; i < words.length; i++) {
    const m = /^(-[XfFHqtp]|--(?:method|field|raw-field|header|input|jq|template|preview|hostname|cache))(?:=?([\s\S]+))?$/.exec(words[i]);
    if (!m) {
      if (!words[i].startsWith("-") && !endpoint) endpoint = words[i];
      continue;
    }
    const value = m[2] ?? words[++i] ?? "";
    if (m[1] === "-X" || m[1] === "--method") method = value.toUpperCase();
    else if (m[1] === "--input") hidden = true;
    else if (["-f", "-F", "--field", "--raw-field"].includes(m[1])) {
      const eq = value.indexOf("=");
      fields.set(value.slice(0, eq), value.slice(eq + 1));
    }
  }
  if (endpoint === "graphql") {
    if (/mergePullRequest|enablePullRequestAutoMerge|createCommitOnBranch|updateRef|mergeBranch/.test([...fields.values()].join(" "))) refuse(SAY.main);
    return;
  }
  checkGithubWrite(method || (fields.size || hidden ? "POST" : "GET"), endpoint, hidden ? null : fields);
}

function checkCurl(words) {
  const url = words.find((w) => /api\.(github|vercel)\.com/.test(w));
  if (!url) return;
  let method = "";
  words.forEach((w, i) => {
    if (w === "-X" || w === "--request") method = (words[i + 1] ?? "").toUpperCase();
    else if (/^-X./.test(w)) method = w.slice(2).toUpperCase();
    else if (/^--request=/.test(w)) method = w.slice(10).toUpperCase();
    else if (!method && /^(-d|--data|--json|-F|--form|-T|--upload-file)/.test(w)) method = "POST";
  });
  if (!method || method === "GET" || method === "HEAD") return;
  if (url.includes("api.vercel.com")) refuse(SAY.deploy);
  checkGithubWrite(method, url, null);
}

// ----------------------------------------------------------------- Vercel

function checkVercel(words) {
  const args = words.slice(1);
  if (args.some((a, i) => a === "--prod" || a === "--production" || a === "--target=production" || (a === "--target" && args[i + 1] === "production"))) refuse(SAY.deploy);
  const sub = split(args, ["--scope", "-S", "--token", "-t", "--cwd", "--local-config", "-A", "--global-config", "-Q"]).rest[0];
  if (["promote", "rollback", "redeploy", "alias", "rolling-release", "rr", "tokens"].includes(sub)
    && !args.some((a) => a === "ls" || a === "list" || a === "status")) refuse(SAY.deploy);
}

// ------------------------------------------------------------------ shell

const base = (w) => basename(w.replace(/\\/g, "/")).replace(/\.(exe|cmd|ps1)$/i, "");
const SHELLS = ["bash", "sh", "zsh", "dash"];
const WRAPPERS = ["sudo", "env", "command", "exec", "nohup", "time", "timeout", "nice", "stdbuf", "xargs", "setsid"];
const RUNNERS = ["npx", "pnpx", "bunx", "npm", "pnpm", "yarn", "bun"];
const KEYWORDS = ["if", "then", "else", "elif", "while", "until", "do", "!", "{", "&"];
const WRITERS = ["rm", "unlink", "mv", "truncate", "tee", "shred", "Remove-Item", "Move-Item", "Set-Content", "Out-File"];
const KNOWN = [...SHELLS, ...WRITERS, "git", "gh", "vercel", "vc", "curl", "wget", "eval", "cp", "install", "sed", "perl", ...RUNNERS];

function checkShell(text, cwd, state = { vars: new Map(), added: false, branch: null, dir: cwd }) {
  for (const cmd of parse(text)) {
    let words = cmd.words.map((w) => expand(w, state.vars));
    for (const w of cmd.writes) checkMigrationPath(expand(w, state.vars), state.dir);
    while (words.length && KEYWORDS.includes(words[0])) words.shift();
    while (words.length && /^[A-Za-z_]\w*=/.test(words[0])) {
      const [, name, value] = /^(\w+)=([\s\S]*)$/.exec(words.shift());
      state.vars.set(name, value);
    }
    if (!words.length) continue;
    if (["export", "local", "declare", "readonly"].includes(words[0])) {
      for (const w of words.slice(1)) {
        const m = /^(\w+)=([\s\S]*)$/.exec(w);
        if (m) state.vars.set(m[1], m[2]);
      }
      continue;
    }
    if (words[0] === "for") { state.vars.delete(words[1]); continue; }
    if (words[0] === "cd" || words[0] === "pushd") {
      const to = resolve(state.dir, words.find((w, i) => i && !w.startsWith("-")) ?? ".");
      if (existsSync(to)) state.dir = to;
      continue;
    }
    if (WRAPPERS.includes(base(words[0]))) {
      const at = words.findIndex((w, i) => i && KNOWN.includes(base(w)));
      if (at < 0) continue;
      words = words.slice(at);
    }
    if (RUNNERS.includes(base(words[0]))) {
      const at = words.findIndex((w, i) => i && /^(vercel|vc)(@.*)?$/.test(w));
      if (at < 0) continue;
      words = ["vercel", ...words.slice(at + 1)];
    }
    const name = base(words[0]);
    if (name === "eval") checkShell(words.slice(1).join(" "), cwd, state);
    else if (SHELLS.includes(name)) {
      const c = words.findIndex((w) => /^-[a-z]*c$/.test(w));
      if (c > 0) checkShell(words[c + 1] ?? "", cwd, state);
      else if (cmd.input) checkShell(cmd.input, cwd, state);
    } else if (name === "git") {
      if (words.includes("commit") || words.includes("push")) checkText(text, "käsk ise");
      checkGit(words, state.dir, state);
    } else if (name === "gh") {
      checkText(text, "käsk ise");
      checkGh(words);
    } else if (name === "vercel" || name === "vc") checkVercel(words);
    else if (name === "curl" || name === "wget") checkCurl(words);
    else if (WRITERS.includes(name)) for (const w of words.slice(1)) checkMigrationPath(w, state.dir);
    else if (name === "cp" || name === "install") checkMigrationPath(words.at(-1), state.dir);
    else if ((name === "sed" || name === "perl") && words.some((w) => /^(-[a-zA-Z]*i|--in-place)/.test(w))) {
      for (const w of words.slice(1)) checkMigrationPath(w, state.dir);
    }
  }
}

// -------------------------------------------------------------- MCP tools

const VERCEL_DEPLOY = ["request_promote", "request_rollback", "assign_alias", "start_rolling_release", "approve_rolling_release_stage", "complete_rolling_release"];

function checkMcp(tool, input) {
  const [, server, action] = tool.split("__");
  if (/vercel/i.test(server)) {
    if (VERCEL_DEPLOY.includes(action)) refuse(SAY.deploy);
    if (action === "create_deployment") {
      const text = JSON.stringify(input);
      if (/"production"/.test(text) || (/"deploymentId"/.test(text) && !/"(preview|staging)"/.test(text))) refuse(SAY.deploy);
    }
  }
  if (/github/i.test(server)) {
    if (/merge_pull_request|auto_merge/.test(action)) checkMerge(`${input.owner}/${input.repo}`, input.pullNumber ?? input.pull_number ?? "");
    if (["push_files", "create_or_update_file", "delete_file"].includes(action)) {
      if (!input.branch || isMain(String(input.branch))) refuse(SAY.main);
      checkText(JSON.stringify(input), "saadetav fail");
    }
    if (action === "run_workflow" || (action === "actions_run_trigger" && input.method === "run_workflow")) checkWorkflow(input.workflow_id);
  }
}

// ------------------------------------------------------------------- main

function check(call) {
  const input = call.tool_input ?? {};
  const cwd = call.cwd && existsSync(call.cwd) ? call.cwd : process.cwd();
  const tool = call.tool_name ?? "";
  if (tool === "Bash" || tool === "PowerShell") checkShell(String(input.command ?? ""), cwd);
  else if (tool.startsWith("mcp__")) checkMcp(tool, input);
  else if (input.file_path || input.notebook_path) checkMigrationPath(input.file_path ?? input.notebook_path, cwd);
}

function main() {
  let reason = "";
  try {
    check(JSON.parse(readFileSync(0, "utf8")));
  } catch (e) {
    // An unexpected fault refuses too: a guard that fails open is no guard.
    // Only the kind of fault is named; its text could hold what was checked.
    reason = e instanceof Refusal ? e.message : `kaitse ise ei saanud kontrollitud (${e.code ?? e.name}); ära hiili mööda, paranda .claude/hooks/guard.mjs või küsi omanikult.`;
  }
  if (!reason) return;
  process.stdout.write(JSON.stringify({
    hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: `AXAR kaitse: ${reason}` },
  }));
}

if (process.argv[1] && basename(process.argv[1]) === "guard.mjs") main();
