# Local Shelf

Request one ebook at a time from KOReader or the web dashboard. The standalone connector uses Prowlarr, qBittorrent and Calibre. No Readarr, author monitoring or RSS scans are required. Search covers releases returned by your configured indexers. This is a single-household pilot, not a public multi-user service.

## How it works

1. Tap **Discover** in the Local Shelf header. Enter the connector hostname on first use and your Kindle API key for this session. **Search releases** sends your title or author query to Prowlarr's Books/EBook category (7020) on the specified indexers. The bridge offers up to 40 eligible torrent results with title, size and seed count. Search results expire after 15 minutes or a connector restart. Use only sources and books you have permission to download.
2. Check the release and confirm **Request**. The server sends it to a dedicated qBittorrent category with a unique tag. The server accepts a magnet or a direct HTTPS torrent response hosted at the configured Prowlarr base URL. External torrent links, redirect chains, NZBs and releases without a usable size are excluded or rejected. Not every indexer will work.
3. A single worker polls qBittorrent every 30 seconds while requests are pending. It accepts one completed EPUB or PDF up to 256 MiB, checks the file, and stages a temporary copy. It leaves qBittorrent's original in place for seeding and never asks qBittorrent to delete it. Multi-book packs and ambiguous files require manual review. The book size filter uses the indexer's estimate and does not enforce actual download traffic. Use a dedicated share with a quota.
4. The bridge runs `calibredb add` against your authenticated HTTPS Content Server. The server manages its own library. No Calibre filesystem mount, watched folder, direct database edit or .calnotes mapping is involved. Calibre checks title/author duplicates on import. The bridge suppresses repeated requests for the same release. Different releases of the same book can still download.
5. Open **Discover → My requests** to see refreshed status. Select an imported or duplicate row to refresh **All**, then tap the book to download and open it. The connector continues while the Kindle sleeps. It doesn't push a file to a sleeping Kindle or automatically open a queued release. **Downloaded** works offline.

## Unraid setup

Use one connector instance, a test Calibre library and a dedicated qBittorrent category first. Existing Readarr jobs should use a different category. Nothing here changes your existing applications' configuration.

1. Copy `.env.example` to `.env` and set the values. Use the image path you published, or build locally. The Compose project works with the Unraid Compose Manager plugin or Docker Compose v2. For an image-only deployment, copy the Compose file and your local configuration, then use `docker compose pull && docker compose up -d --no-build`.
2. Provide HTTPS base URLs without API suffixes for Prowlarr and qBittorrent. Use a trusted HTTPS Content Server URL without `/opds`, and the actual Calibre server library ID, which can differ from the display name. Set `INDEXER_IDS` to a comma-separated list of permitted Prowlarr numeric indexer IDs. Check that the chosen indexers actually return eligible links. Plain HTTP endpoints are rejected. If a service is HTTP-only, provide a secured endpoint before enabling it. Do not expose these admin UIs to the internet.
3. Create the `localshelf` category in qBittorrent and configure its dedicated save path. Set `QBIT_DOWNLOAD_ROOT` to the absolute directory **as reported inside qBittorrent**. Set `DOWNLOADS_DIR` to the same directory **on Unraid**. For example, if the content path is `/data/downloads/localshelf/Novel.epub` and the host stores it in `/mnt/user/data/downloads/localshelf/Novel.epub`, use the two directory values in the sample. Docker mounts this folder read-only at `/downloads`. Do not mount your whole media share.
4. Create `state/` and `secrets/` next to the Compose file. Set ownership to the configured numeric UID/GID, with directories mode 0700 and secret files 0600. The process needs read access to downloads and write access to state. The state directory contains the SQLite job ledger with titles, status and fingerprints. Back it up. The connector is designed for one user and all holders of the token share the same request list.
5. Create these files in `secrets/` locally. Each value is plain text, one per file unless PEM. Never commit these files or put their values in the GitHub workflow.

| File | Value |
| --- | --- |
| `discover_token` | Random 24–128 character URL-safe token. Generate with `openssl rand -hex 20` in a secure location. |
| `prowlarr_key` | Prowlarr API key |
| `qbit_user`, `qbit_password` | qBittorrent Web UI credentials |
| `calibre_user`, `calibre_password` | Dedicated account allowed to add books only to the intended library |
| `tls.crt`, `tls.key` | TLS certificate chain and matching private key for the connector |

6. Route your chosen HTTPS hostname's entire `/discover/` prefix (including assets and `/discover/api/`) to the bridge on port 8443 over verified HTTPS, preserving path and Authorization. Use the correct upstream certificate name. Compose binds to loopback by default. If using a proxy in a separate container, use a private network or a restricted LAN bind IP reachable by that proxy. Avoid direct public exposure. Restrict access, limit request rates and set an upstream timeout of at least 90 seconds. All endpoints must use trusted certificates. No login cookies or Calibre credentials are needed by Discover. Restart the connector when rotating its secrets or certificate.
7. Check `docker compose config -q`, then start. If building from source, use `docker compose up -d --build`. The container listens on HTTPS only. If startup fails check permissions, TLS files, UID/GID and environment values. The bundled Calibre CLI must be compatible with the target Content Server version.

## Web dashboard

Open `https://your-connector-host/discover/` after deployment. Node 22 builds the React and Vite frontend during the Docker build. The Python service serves the compiled files and the API on the same port.

Sign in with the administrator token from `secrets/discover_token`. Anyone with that token can see the household request history, submit requests, check integrations and retry imports. The dashboard keeps it in tab memory until sign-out or reload. Keep the dashboard private and configure credentials and endpoints through Unraid.

- **Overview** refreshes every 15 seconds. Counts reflect connector requests only. Calibre remains the source for browsing the full library.
- **Discover** searches eligible releases. Sending a request requires confirmation.
- **Requests** filters by title and status. Before using **Recheck transfer**, inspect the tagged torrent and check whether the book already reached Calibre. Rechecking can retry an import from the existing transfer. It never submits another torrent.
- **Connections** checks enabled Prowlarr indexers, the qBittorrent category and Calibre library read access on demand. A successful check does not certify write permissions or download availability. Results reset on restart.

### Kindle API key

Under **Connections → Generate key**, save the one-time key privately. Only its SHA-256 digest is stored in SQLite. One device key is active at a time. Replacing or revoking it disables future requests with the old key. Queued jobs continue. Restoring an older database backup can restore an old key, so replace it after restoring. Keep the administrator token off the Kindle. Existing clients with the administrator token retain full privileges until you rotate that token and restart the backend.

## Kindle client

Back up the existing plugin first. Copy `kindle/localshelf_hosts.example` to `kindle/localshelf.koplugin/localshelf_hosts.lua` and set both DNS hostnames. Use names only, no scheme, paths or port. Set them to the same hostname if the proxy routes both services. OPDS is at `/opds` and Discover at `/discover/api/`. Hostname configuration is ignored by Git. On the Kindle, **Discover → Change server** overrides the Discover hostname and clears the session key on save. Enter a hostname only. KOReader saves it independently of the Calibre host. Keep checkout defaults for tests.

Copy the configured `localshelf.koplugin` directory into `/mnt/us/koreader/plugins/` and restart KOReader. The code targets the Kindle build of KOReader 2026.03 with its built-in OPDS parser and system curl. It assumes the existing books are in `/mnt/us/calibre` and new Kindle downloads belong in `/mnt/us/CalibreShelf`. It supports Calibre OPDS 1 Atom catalogs with Newest or Title navigation. Other OPDS servers are untested.

**All** uses the separate Calibre login. Remember me stores an unencrypted password-equivalent value in a root-only file outside USB storage. Use a read-only account and turn off passwordless root SSH. Sign out and forget the login before changing hosts or uninstalling. Discover uses its own session-only token. **Disconnect Discover** drops it from the UI session. The legacy automatic download worker remains off unless separately configured and is unnecessary for requests.

## Tests and rollout

- `make test` runs Python 3.11+ and Lua 5.4 tests. No runtime pip dependencies.
- In `web/` with Node 22, run `npm ci`, `npm run build`, then `npm test`. Set `CHROME_PATH` to a Chrome executable or install the Playwright browser with `npx playwright install chromium`. Browser tests intercept all requests with sample data.
- `make image-test` validates Compose, builds a native image and runs the Python tests offline in Docker. It generates a temporary TLS identity for a loopback API test and runs real Calibre CLI import and duplicate checks against an isolated filesystem library. Remote Calibre authentication, physical Kindle interactions, Prowlarr and qBittorrent remain deployment tests.
- First try one authorized small EPUB. Verify the request tag, the completed content path, exactly one import and the same title in OPDS. Verify the original still seeds. Confirm a second request returns the prior job. Only then point the connector at your live library.
- A job in **review** is intentionally not retried automatically. Check qBittorrent, mappings and Calibre before manual intervention. A missing tag or duplicate torrent can cause review after ten minutes. The dashboard can recheck an existing transfer. There is no delete endpoint. A worker restart during import also marks review. The most recent 50 jobs appear on the Kindle.
- For rollback, stop the connector, restore the previous plugin and restart KOReader. Preserve state, books and sidecars. Queued torrents remain in qBittorrent. No imported books are removed.

## GitHub Actions and Docker Hub

Push this repo to your own GitHub repository with default branch `main`. Every push to `main` publishes `latest` and a commit-specific tag to Docker Hub after all tests and the image build pass. Same-repository pull requests publish the tested merge build under a branch tag with a PR number to prevent naming collisions. For example, PR #42 from `feature/book-search` updates `feature-book-search-pr-42` on each successful run. Unsupported characters become hyphens and long names are shortened to fit Docker’s 128-character limit. Fork and Dependabot PRs only test and build. Closing a PR leaves its tag in Docker Hub. Set repository Actions secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` with Docker Hub push permission. The image path is `<username>/localshelf`. The workflow ignores any older `DOCKERHUB_IMAGE` setting. To publish manually from **Actions → Test and publish Local Shelf → Run workflow**, choose `main`, enable **publish**, and choose a tag. On main, the workflow pushes the tested Linux amd64 image and a second immutable-by-convention `sha-<12 characters>` tag. Pin a known working version for rollback. The Docker image includes the connector and built dashboard. Kindle files and deployment settings stay outside the image.

## Interfaces

All API routes accept JSON POST, require `Authorization: Bearer <discover_token>` and respond with JSON. A generated Kindle key also works as the bearer token for search, request and requests only. The bridge never accepts a download URL from the Kindle.

| Route | JSON input | Response |
| --- | --- | --- |
| `/discover/api/kindle-key` | `{"action":"generate"}` or `{"action":"revoke"}` | Admin only. Generation replaces any previous key and returns the new key once. |
| `/discover/api/dashboard` | `{"page":1,"limit":12,"group":"all","query":""}` | Filtered requests, global counts, worker state and check results |
| `/discover/api/check` | `{"service":"calibre"}` | Check result for calibre, qbit or prowlarr |
| `/discover/api/recheck` | `{"id":"job-id"}` | Queued status for a job awaiting review |
| `/discover/api/search` | `{"query":"author or title"}` | `items` with opaque ID, title, bytes and seeders |
| `/discover/api/request` | `{"id":"selection-id"}` | Job ID and status |
| `/discover/api/requests` | `{}` | Latest jobs, progress and review notes |

Upstream references include the [Prowlarr search implementation](https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Search/SearchController.cs), [qBittorrent WebUI API](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29) and [Calibre CLI](https://manual.calibre-ebook.com/generated/en/calibredb.html).
