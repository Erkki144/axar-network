// node --test .claude/hooks/guard.test.mjs
// Runs the real hook command from .claude/settings.json on real git checkouts.
// Every fake key is put together at run time, so no key-like text is stored here.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, dirname, join, resolve } from "node:path";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const HOOK = JSON.parse(readFileSync(join(ROOT, ".claude/settings.json"), "utf8")).hooks.PreToolUse[0];
const VERSIONS = "products/axar-pos/axar_pos/migrations/versions";
const OLD = `${VERSIONS}/0001_old.py`;
const KEY = ["gh", "p_", "a1B2".repeat(10)].join("");
let box, repo, bin;

const g = (...args) => execFileSync("git", ["-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", ...args], { encoding: "utf8", stdio: "pipe" });
const put = (path, text) => {
  mkdirSync(dirname(join(repo, path)), { recursive: true });
  writeFileSync(join(repo, path), text);
};

function call(tool_name, tool_input, extra = {}) {
  const { command, args } = HOOK.hooks[0];
  const r = spawnSync(command, args.map((a) => a.replace("${CLAUDE_PROJECT_DIR}", ROOT)), {
    input: extra.raw ?? JSON.stringify({ tool_name, tool_input, cwd: extra.cwd ?? repo }),
    encoding: "utf8",
    env: { ...process.env, PATH: bin + delimiter + process.env.PATH, FAKE_BASE: extra.base ?? "" },
  });
  assert.equal(r.status, 0, r.stderr);
  if (!r.stdout) return "";
  const out = JSON.parse(r.stdout).hookSpecificOutput;
  assert.equal(out.permissionDecision, "deny");
  return out.permissionDecisionReason;
}
const bash = (command, extra) => call("Bash", { command }, extra);
const allows = (command, extra) => assert.equal(bash(command, extra), "", command);
const refuses = (command, why, extra) => assert.match(bash(command, extra), why, command);

before(() => {
  box = mkdtempSync(join(tmpdir(), "guard-"));
  bin = join(box, "bin");
  mkdirSync(bin);
  writeFileSync(join(bin, "gh"), '#!/bin/sh\n[ -n "$FAKE_BASE" ] && echo "$FAKE_BASE"\n');
  chmodSync(join(bin, "gh"), 0o755);
});
after(() => rmSync(box, { recursive: true, force: true }));

beforeEach(() => {
  repo = join(box, "repo");
  rmSync(repo, { recursive: true, force: true });
  mkdirSync(repo);
  g("init", "-q", "-b", "main");
  put(OLD, "revision = '0001'\n");
  g("add", ".");
  g("commit", "-qm", "base");
  g("update-ref", "refs/remotes/origin/main", "HEAD");
  g("update-ref", "refs/remotes/origin/prime/x-integrated-1", "HEAD");
  g("checkout", "-qb", "claude/work");
});

test("the hook watches every tool that can write", () => {
  const re = new RegExp(`^(?:${HOOK.matcher})$`);
  for (const t of ["Bash", "PowerShell", "Edit", "Write", "NotebookEdit", "mcp__Vercel__request_promote"]) assert.match(t, re);
  assert.doesNotMatch("Read", re);
});

test("refuses every way of pushing to main", () => {
  for (const c of [
    "git push origin main", "git push origin HEAD:main", "git push -f origin claude/work:refs/heads/main",
    "git push origin +HEAD:main", "git push origin :main", "git push origin --delete main", "git push --all origin",
    "git push --mirror", "git push origin 'refs/heads/*:refs/heads/*'", "git push origin :", "git push --repo=origin main",
    `git -C ${"."} push origin main`, "cd . && git push origin main", "true; git push origin main", "echo $(git push origin main)",
    "bash -c 'git push origin main'", "bash <<'E'\ngit push origin main\nE", "eval git push origin main", "sudo -n git push origin main",
    "timeout 60 git push origin main", "if true; then git push origin main; fi", "B=main; git push origin HEAD:$B",
    "B=main git push -u origin \\\n  main", "git checkout main && git push", "git switch main && git push origin HEAD",
    'echo "$(git push origin main)"',
    "git push origin ma\\\nin",
  ]) refuses(c, /main-harusse/);
  refuses("git push origin HEAD:$SOMETHING", /otse välja/);
});

test("refuses a bare push while on main or tracking it", () => {
  g("remote", "add", "origin", "https://example.invalid/x.git");
  g("config", "push.default", "upstream");
  g("branch", "-q", "--set-upstream-to=origin/main");
  refuses("git push", /main-harusse/);
  g("checkout", "-q", "main");
  refuses("git push origin", /main-harusse/);
  refuses("git push origin HEAD", /main-harusse/);
});

test("lets ordinary git work through", () => {
  for (const c of [
    "git push -u origin claude/work", "git push origin HEAD", "git push", "git push origin main:claude/copy", "git push origin HEAD:claude/main",
    "git fetch origin main", "git merge origin/main", "git log main", "git status", 'grep -rn "git push origin main" docs',
    "echo 'git push origin main'", "# git push origin main", "cat > note.md <<'E'\ngit push origin main\nvercel --prod\nE",
    'git commit --allow-empty -m "never git push origin main"', "git push origin claude/work 2>&1 | tail -3",
  ]) allows(c);
});

test("a pull request may be merged anywhere but main, and only when its base is known", () => {
  const merge = "gh api -X PUT repos/o/r/pulls/7/merge -f merge_method=merge";
  allows(merge, { base: "prime/x-integrated-1" });
  refuses(merge, /main-harusse/, { base: "main" });
  refuses(merge, /kontrollida/);
  refuses("gh api -XPUT /repos/o/r/pulls/7/merge", /main-harusse/, { base: "main" });
  refuses("gh api --method=PUT https://api.github.com/repos/o/r/pulls/7/merge", /main-harusse/, { base: "main" });
  refuses("for n in 1 2; do gh api -X PUT repos/o/r/pulls/$n/merge; done", /otse välja/, { base: "prime/x" });
  refuses("gh pr merge 7", /gh api/);
  refuses("curl -X PUT https://api.github.com/repos/o/r/pulls/7/merge", /main-harusse/, { base: "main" });
  const mcp = { owner: "o", repo: "r", pullNumber: 7 };
  assert.match(call("mcp__github__merge_pull_request", mcp, { base: "main" }), /main-harusse/);
  assert.equal(call("mcp__github__merge_pull_request", mcp, { base: "prime/x" }), "");
});

test("refuses writing main through the GitHub API", () => {
  for (const c of [
    "gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=abc", "gh api -X DELETE repos/o/r/git/refs/heads/main",
    "gh api repos/o/r/git/refs -f ref=refs/heads/main -f sha=abc", "gh api -X PUT repos/o/r/contents/a.txt -f branch=main -f content=x",
    "gh api -X PUT repos/o/r/contents/a.txt -f content=x", "gh api repos/o/r/merges -f base=main -f head=x",
    "gh api -X PUT repos/o/r/contents/a.txt --input body.json", "gh api -X DELETE repos/o/r/branches/main/protection",
  ]) refuses(c, /main/);
  assert.match(call("mcp__github__push_files", { branch: "main" }), /main-harusse/);
  assert.match(call("mcp__github__create_or_update_file", {}), /main-harusse/);
  for (const c of [
    "gh api repos/o/r/git/refs/heads/main", "gh api repos/o/r/contents/a.txt", "gh api repos/o/r/branches/main/protection",
    "gh api -X PUT repos/o/r/contents/a.txt -f branch=claude/x -f content=x", "gh api repos/o/r/pulls -f base=main -f head=claude/x -F draft=true",
    "gh api repos/o/r/issues/60/comments -F body=@note.md", "gh api -X POST repos/o/r/actions/runs/5/rerun-failed-jobs",
  ]) allows(c);
  assert.equal(call("mcp__github__push_files", { branch: "claude/x" }), "");
});

test("refuses production deploys, promotes and rollbacks", () => {
  for (const c of [
    "vercel --prod", "vercel deploy --prod", "npx vercel@68.9.0 deploy --target=production", "pnpm dlx vercel --target production",
    "vc promote dpl_1", "vercel rollback", "vercel redeploy dpl_1", "vercel alias set a b", "vercel tokens add x",
    "gh api -X POST repos/o/r/actions/workflows/deploy-production.yml/dispatches -f ref=main", "gh workflow run deploy-production.yml -f sha=x",
    "gh workflow run --ref main deploy-production", "gh api repos/o/r/deployments -f ref=x",
    "gh api -X POST repos/o/r/actions/runs/5/pending_deployments -f state=approved", "curl -X POST https://api.vercel.com/v13/deployments -d x",
  ]) refuses(c, /tootmisse/);
  refuses("gh api -X POST repos/o/r/actions/workflows/12345/dispatches -f ref=main", /otse välja/);
  for (const t of ["request_promote", "request_rollback", "assign_alias"]) assert.match(call(`mcp__Vercel__${t}`, {}), /tootmisse/);
  assert.match(call("mcp__Vercel__create_deployment", { target: "production" }), /tootmisse/);
  assert.match(call("mcp__Vercel__create_deployment", { deploymentId: "dpl_1" }), /tootmisse/);
  assert.match(call("mcp__github__actions_run_trigger", { method: "run_workflow", workflow_id: "deploy-production.yml" }), /tootmisse/);
  for (const c of [
    "vercel", "vercel deploy", "npx vercel ls", "vercel alias ls", "npm run build", "cat .github/workflows/deploy-production.yml",
    "gh api -X POST repos/o/r/actions/workflows/axar-pos.yml/dispatches -f ref=claude/x", "gh api repos/o/r/deployments",
    "curl -s https://api.vercel.com/v6/deployments",
  ]) allows(c);
  assert.equal(call("mcp__Vercel__list_deployments", {}), "");
  assert.equal(call("mcp__Vercel__create_deployment", { target: "preview" }), "");
});

test("a merged migration cannot be edited, a new one can", () => {
  const file = (p) => ({ file_path: join(repo, p) });
  for (const t of ["Edit", "Write"]) assert.match(call(t, file(OLD)), /ühendatud migratsioon/);
  assert.match(call("Edit", { file_path: OLD }), /ühendatud migratsioon/);
  assert.equal(call("Write", file(`${VERSIONS}/0002_new.py`)), "");
  assert.equal(call("Edit", file("products/axar-pos/axar_pos/models.py")), "");
  put(`${VERSIONS}/0002_new.py`, "x");
  g("add", ".");
  g("commit", "-qm", "mine");
  assert.equal(call("Edit", file(`${VERSIONS}/0002_new.py`)), "", "a draft's own migration stays editable");
  for (const c of [
    `rm ${OLD}`, `git rm ${OLD}`, `git mv ${OLD} x.py`, `sed -i s/a/b/ ${OLD}`, `echo x >> ${OLD}`, `cat > ${OLD} <<'E'\nx\nE`,
    `cp x.py ${OLD}`, `cd ${VERSIONS} && rm 0001_old.py`, `rm ${VERSIONS}/*.py`, `F=${OLD}; echo x > "$F"`, `echo x | tee ${OLD}`,
  ]) refuses(c, /ühendatud migratsioon/);
  for (const c of [`cat ${OLD}`, `cp ${OLD} x.py`, `sed -n 1p ${OLD}`, `git checkout origin/main -- ${OLD}`, `rm ${VERSIONS}/0002_new.py`]) allows(c);
});

test("without a PRIME ref a committed migration counts as merged", () => {
  put(`${VERSIONS}/0002_new.py`, "x");
  g("add", ".");
  g("commit", "-qm", "x");
  g("update-ref", "-d", "refs/remotes/origin/prime/x-integrated-1");
  assert.match(call("Edit", { file_path: `${VERSIONS}/0002_new.py` }), /git fetch origin/);
});

test("a migration changed by a script is caught at commit and at push", () => {
  put(OLD, "changed\n");
  refuses("git commit -am x", /ühendatud migratsioon/);
  refuses("git add -A && git commit -m x", /ühendatud migratsioon/);
  g("add", ".");
  refuses("git commit -m x", /ühendatud migratsioon/);
  g("commit", "-qm", "x");
  refuses("git push -u origin claude/work", /ühendatud migratsioon/);
  g("rm", "-q", OLD);
  refuses("git commit -m x", /ühendatud migratsioon/);
});

test("taking PRIME's own version of a migration is not a change", () => {
  g("checkout", "-q", "main");
  put(OLD, "prime version\n");
  g("commit", "-qam", "prime");
  g("update-ref", "refs/remotes/origin/prime/x-integrated-1", "HEAD");
  g("checkout", "-q", "claude/work");
  put(OLD, "prime version\n");
  allows("git commit -am sync");
});

test("a key is refused at commit and at push, and never shown", () => {
  const seen = (reason) => {
    assert.match(reason, /GitHubi võti/);
    assert.ok(!reason.includes(KEY), "the refusal must not repeat the key");
  };
  put("a.txt", "fine\n");
  g("add", ".");
  allows("git commit -m x");
  put("b.txt", `x = ${KEY}\n`);
  allows("git commit -m x"); // b.txt is not part of this commit
  seen(bash("git add b.txt && git commit -m x"));
  g("add", ".");
  seen(bash("git commit -m x"));
  seen(bash("cd products && git commit -m x"));
  seen(bash(`git -C ${repo} commit -m x`, { cwd: tmpdir() }));
  g("commit", "-qm", "x");
  seen(bash("git push -u origin claude/work"));
  g("rm", "-q", "b.txt");
  g("commit", "-qm", "gone");
  seen(bash("git push -u origin claude/work")); // still in the history that would leave
  seen(bash(`git commit --allow-empty -m "${KEY}"`));
  seen(bash(`gh api repos/o/r/issues/60/comments -f body=${KEY}`));
});

test("knows other keys and secret files, and leaves dummies alone", () => {
  const random = "Zk3".concat("vQ9xLm2Rt7Wb4Yc8Hd5Jf6Ng");
  for (const bad of [
    ["-----BEGIN RSA", "PRIVATE KEY-----"].join(" "), ["AK", "IA", "ABCDEFGH12345678"].join(""), ["sk_", "live_", "a1b2c3d4e5f6g7h8"].join(""),
    ["sk-", "ant-", "api03-", "abcdefghij0123456789"].join(""), `password = "${random}"`, `"api_key": "${random}"`,
  ]) {
    put("c.txt", `${bad}\n`);
    refuses("git add c.txt && git commit -m x", /c\.txt: /);
  }
  for (const ok of [
    ["AK", "IA", "IOSFODNN7EXAMPLE"].join(""), 'password = "local_test_only"', "token = os.environ['TOKEN']",
    'secret = "tok_SUPERSECRET_plain_words_only"', "-----BEGIN CERTIFICATE-----", "commit 1bba33d0c1a2b3c4d5e6f708192a3b4c5d6e7f80",
  ]) {
    put("c.txt", `${ok}\n`);
    allows("git add c.txt && git commit -m x");
  }
  refuses("git add -f .env", /salajane fail/);
  refuses("git add keys/server.pem", /salajane fail/);
  put(".env.local", "A=1\n");
  g("add", "-f", ".env.local");
  refuses("git commit -m x", /salajane fail/);
  g("rm", "-q", "--cached", ".env.local");
  rmSync(join(repo, ".env.local"));
  put(".env.example", "A=\n");
  allows("git add .env.example && git commit -m x");
});

test("a fault in the guard refuses instead of letting the call through", () => {
  assert.match(call("", {}, { raw: "not json" }), /ei saanud kontrollitud/);
});
