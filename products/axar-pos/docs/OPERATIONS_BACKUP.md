# Backup, restore and restore drill (SEC-2, #34)

Status: **tooling + automated drill test exist.** A self-hosting bundle with `backup.sh` / `backup.sh drill` is in `deploy/selfhost/` (smoke-tested in CI). **There is no production schedule yet**, because no server has been chosen yet (audit B2). This page states only what is tested and what is not.

## Tool

`python -m axar_pos.backup {dump|restore|verify}` uses the owner connection from `AXAR_POS_ADMIN_DATABASE_URL`. Credentials go to `pg_dump`/`pg_restore` through libpq environment variables, never as command-line arguments. Add `newkey` for a backup key.

| Step | What it guarantees |
| --- | --- |
| `dump --out X.dump` | **The dump:** `pg_dump` custom format, including RLS policies and grants. **Sidecar files:** `X.dump.sha256`, and `X.dump.manifest.json` (alembic revision + row count + content md5 of every table). **Consistency on a live server:** the manifest fingerprint and `pg_dump` read one exported snapshot (`pg_export_snapshot` + `pg_dump --snapshot`), so sales committed during the backup neither fail it nor enter it (test `test_a_live_backup_is_consistent_while_the_till_keeps_selling`). |
| (encryption, F202) | With `AXAR_POS_BACKUP_KEY` the dump and the manifest are encrypted (AES-256-GCM, 1 MiB chunks, a derived key per file). `pg_dump` writes into a pipe, so nothing unencrypted reaches the backup disk. A changed, shortened, reordered or foreign file is refused before the restore begins; so is a plain file, unless `--allow-plain` is given. Files have mode 600. `X.dump` appears only when it is complete, and is never written over. |
| `restore --dump X.dump` | Refuses a dump whose checksum does not match. Refuses a target that is not empty. Refuses a server without the `axar_app` role (roles are per server; create it first). Restores in **one transaction**: all or nothing. |
| (all) | **Client tools must match the server's major version.** A newer `pg_dump` writes SQL an older server rejects. This happened in CI: `pg_dump` 17+ wrote `SET transaction_timeout`, which PostgreSQL 16 refused. The tool searches `$AXAR_POS_PG_BIN`, then `/usr/lib/postgresql/<server major>/bin`, then `PATH`. If none matches, it refuses with a clear error. |
| `verify --dump X.dump` | Compares every table's row count and content hash, plus the alembic revision. Exit code 0 only if they are identical. |

## Tested (CI job `test-postgres`, `tests/test_backup_restore.py`; encryption: `tests/test_backup_encryption.py`)

| Test | Proves |
| --- | --- |
| `test_backup_restores_identical_content_rls_grants_and_keeps_selling` | **Data:** a business day (4 sales, a refund, a table bill through the kitchen, a stock invoice, worker consumption) restores into a new database with **every table identical**. **RLS:** without a tenant the app role sees 0 sales; with tenant `t-a` it sees 4. **Selling continues:** on the restored copy the till sells with receipt number = last + 1. **Idempotency:** an original key replays the original sale; it does not sell twice. |
| `test_corrupted_dump_and_non_empty_target_are_refused` | One flipped byte → refused, and nothing is written. A non-empty target → refused. |
| `test_verify_detects_a_changed_restore` | A one-cent price change in the restored copy is reported by `verify`. |
| `test_credentials_never_go_on_the_command_line` | The password goes only into `PGPASSWORD` (environment), not into argv. |

**Mutation check (run locally, 2026-11-25).** Each mutant makes the relevant test fail:
- restore with `--no-privileges` (grants lost);
- skipping the checksum check;
- a fingerprint that counts rows only, without content.

**CLI run (local PostgreSQL 16):** dump 0.54 s, restore 0.65 s, `verify OK`. A second restore into the same, now non-empty, database is refused with exit code 1. These timings are for a nearly empty database and say **nothing** about pilot-sized data.

## RPO / RTO — honest statement

| | With this tool alone | Target for the pilot (needs hosting decision B2) |
| --- | --- | --- |
| RPO (data that can be lost) | up to the interval between dumps (e.g. **24 h** with a nightly dump) | **≤ 5 min**: managed PostgreSQL with continuous WAL archiving / point-in-time recovery, **plus** offline-first tills that keep unsynced sales locally (ADR-0012), so a central loss does not lose sales made at the till |
| RTO (time to serve again) | restore time + app start; **not measured at pilot data size** | **≤ 1 h** for central; tills keep selling offline meanwhile (ADR-0012) |

## Runbook

1. **Prepare the target server (once):**
   - create the roles: the owner role, and `axar_app` with LOGIN and its password from the secret store;
   - create an empty database.
2. **Restore:** run `AXAR_POS_ADMIN_DATABASE_URL=<owner URL of the empty DB> python -m axar_pos.backup restore --dump X.dump`.
3. **Verify:** run `python -m axar_pos.backup verify --dump X.dump`. It must print `verify OK`.
4. **Start the app** against the restored database, using its `axar_app` URL.
5. **Smoke test:** open a drawer on a test register, make one sale, and check that the receipt number is the next one.
6. **Record the drill:** date, dump file, sizes, restore duration, `verify` output, and the operator.

**Drill schedule:** monthly, and after every schema migration. The automated test runs on every PR.

## Not covered (gaps with owners)

- **The backup key.** Whoever loses it loses the encrypted backups; it must be kept apart from them. It lies in `.env` on the server, not in a KMS or TPM. Without a key the tool still writes plain files and says `NOT ENCRYPTED`.
- **The live database on disk is not encrypted** by AXAR; that is the server's disk (LUKS) or the hosting (decision B2).
- **Off-site copies.** This tool uploads nothing; keep **separate copies in another place**.
- **An older genuine backup under a newer name is not detected.** `restore` prints when the data was taken; read it.
- **Point-in-time recovery / WAL archiving.** Use managed PostgreSQL, or configure `archive_command`. Not implemented here.
- **Edge (till) SQLite backups.** These belong to ADR-0012 stage O5.
- **Restoring a single tenant out of a multi-tenant dump.** Not supported. The restore is for the whole database.
