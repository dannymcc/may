# Moving your data from upstream May to this fork

This fork keeps May's database schema and only adds columns
(`users.oidc_sub`, `users.show_quick_fab`), so your existing data folder works
unchanged. Nothing has to be exported or converted.

## Option A: reuse the data folder (fastest, keeps everything)

Covers the database, receipts and attachments, logos, and the saved `.secret_key`,
so existing logins and API keys keep working.

```bash
# 1. Stop May and back up its data
docker compose stop may
#    bind mount (./data:/app/data):
cp -a ./data ./data-backup-$(date +%F)
#    or the default named volume (check the name with `docker volume ls`):
docker run --rm -v may_may_data:/d -v "$PWD":/b alpine tar czf /b/may-data-$(date +%F).tgz -C /d .

# 2. In the same docker-compose.yml, change only the image line; keep the volume as it is:
#      image: ghcr.io/<your-github-user>/may:latest   # pushed by the fork's GitHub Actions
#    or build from your clone:
#      build: .

# 3. Start it. The entrypoint runs `flask db upgrade`, which adds the two new columns.
docker compose up -d
docker logs -f may
```

Because the volume is unchanged, May's own startup checks also add any missing
columns, even if a migration is skipped.

If you use PostgreSQL (`DATABASE_URL=postgresql://...`), point the fork at the
same database. Back it up first with `pg_dump`.

**Rolling back:** stop the fork, restore the backup, and switch the image
line back. The upstream code ignores the extra columns anyway.

## Option B: a fresh instance alongside the old one

Use this to run both side by side while you test.

1. In the old May, for each user: **Settings → Export → Full Backup** (a `may_full_backup_*.zip`).
   Backups are per user.
2. Start the fork with a new, empty data folder and sign in.
3. **Settings → Import → Restore May Backup**, upload the ZIP, review the preview, and confirm. The restore
   merges records and skips duplicates.

Option B does not carry over users, app-wide settings (SMTP, branding, DVLA/Tessie keys)
or API keys. Re-enter those by hand.

## Proxmox tips

- Snapshot the LXC/VM before you switch (`pct snapshot <id> pre-may-fork`).
  That is the simplest rollback there is.
- If May runs in an LXC with a bind mount, the data path stays put. Only the
  image or build changes.
