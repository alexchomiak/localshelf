# Local Shelf

Request one ebook at a time from KOReader or the web dashboard. The standalone connector uses Prowlarr, qBittorrent and Calibre. No Readarr, author monitoring or RSS scans are required. Search includes configured Prowlarr indexers and an optional Z-Library connector. This is a single-household pilot, not a public multi-user service.

## Startup and covers

Local Shelf opens over the file browser once per launch. Use **⋮ → Open Local Shelf on startup** to turn this off. Starting directly in a book is still supported. Use **⋮ → Restart KOReader** and confirm to restart through KOReader. With startup enabled, dismiss **KOReader Restarted** to return to your shelf. The notice uses a one-time restart timestamp that expires after five minutes.

Downloaded covers are cached as you browse. **⋮ → Cache covers for All** also saves covers of remote Calibre books and defaults to off. Disabling that option or signing out of Calibre clears remote thumbnails. Search thumbnails remain temporary. The shared JPEG cache is limited to 512 MiB in KOReader's `cache/localshelf` directory. Cover images are unencrypted. Remote catalog access still requires a Calibre connection.

## Managing downloaded books

Long-press a downloaded cover or list row. **Clear progress** resets the local reading position and shows the book as unread in Local Shelf. Bookmarks, notes, highlights and reading statistics stay in place. **Offload** removes the local book file after confirmation and leaves Calibre and KOReader sidecars alone. Close the book first if it is open in the reader. Check that you have another copy before offloading a sideloaded book.

For Local Shelf downloads, automatic sync skips offloaded IDs until you manually download them from **All**. Restoring the same file path and format allows KOReader to reuse its sidecar. The library footer displays used and total storage for `/mnt/us` in decimal GB.

## How it works

1. Tap **Add Book** in Local Shelf. Enter the hostname on first use and a Kindle API key. Select **Remember me on this Kindle** to retain it after restarting KOReader. Search opens a cover grid with up to 30 [Open Library](https://openlibrary.org/dev/docs/api/search) matches. Select a cover to search both providers. An exact title match keeps your original search words. For other matches the search uses the selected title and author. Tap **All files** to search both providers with your original words even if a book is missing from Open Library. If there are no catalog matches, this happens automatically. The Kindle fetches public cover thumbnails from Open Library for visible matches, without sending account credentials. The selected cover represents the title, not a specific file. File cards show format, size and source. A missing format is inferred from the filename or release title when possible. Tap for full details. Web Discover goes straight to release options.
2. The backend concurrently queries enabled sources for the selected title and author. Each Prowlarr indexer gets its own Books/EBook (7020) query. Options appear in arrival order with source, filename when available, release title otherwise, format or seeds and size when known. Pick a file and confirm **Request**. Only use sources and books you have permission to download. Prowlarr magnets and same-origin torrent responses go to the dedicated qBittorrent category with a unique tag. Z-Library downloads go directly to a temporary file for validation and Calibre import. No torrent is created for them.
3. A single worker polls qBittorrent every 30 seconds by default while requests are pending. It accepts one completed EPUB or PDF up to 256 MiB, checks the file, and stages a temporary copy. It leaves qBittorrent's original in place for seeding and never asks qBittorrent to delete it. Multi-book packs and ambiguous files require manual review. The book size filter uses the indexer's estimate and does not enforce actual download traffic. Use a dedicated share with a quota.
4. The bridge runs `calibredb add` against your authenticated Content Server. The server manages its own library. No Calibre filesystem mount, direct database edit or .calnotes mapping is involved. Calibre checks title/author duplicates on import. The bridge suppresses repeated requests for the same release. Different releases of the same book can still download.
5. After a request from either provider, the Kindle shows the download, Calibre import and catalog refresh stages. Prowlarr requests also show qBittorrent confirmation and the latest download percentage. While tracking a torrent on screen, the Kindle and server check every five seconds. The server returns to its normal interval after ten seconds without a foreground check. Older servers still report progress at their usual 30-second interval. Tap an active book in **My Requests** to resume tracking. It returns to **All** and jumps to the imported book’s page when Calibre supplies a matching ID. This refreshes the catalog only. Tap **Continue in background** to leave early. Local Shelf watches background requests made in this Kindle session every 12 seconds while open. After an import or duplicate it automatically refreshes **All** using your separate Calibre login. Tap the book to download and open it. Closing the shelf pauses polling. Reopening in the same session resumes it. After a restart use **⋮ → LocalShelf → My Requests** and tap an imported row to refresh. Queued jobs continue on Unraid while the Kindle sleeps.

### Import a file you already have

Use **Import book** in the dashboard to send one EPUB or PDF up to 256 MiB to Calibre. The dashboard requires an admin session. If your proxy has a smaller upload limit, use the inbox instead.

For automatic imports, map a dedicated Unraid folder to **/inbox** in the Local Shelf container with **Read Only** access. Save finished books directly inside it. The worker checks every 30 seconds and waits for two unchanged scans before importing up to four files per pass. For slow copies, write to a temporary extension and rename when complete. Hidden files, subfolders, symlinks, empty files and oversized books are skipped. Leave this mount absent to disable the watcher.

Both paths leave originals untouched and remember identical files by content across restarts. Check **Requests** before retrying any failed import through **Import book**. On Kindle, open **⋮ → LocalShelf → My Requests** and tap the imported row to refresh **All**. These files have their own request history and are not matched to torrent requests. Removing the mount stops future scans and leaves imported books in Calibre.

### Optional Z-Library source

Set `ZLIBRARY_URL` to an HTTPS base URL you trust and recreate the container. Leave it blank to disable the source. Anonymous mode parses HTML book cards that identify the format. For authenticated API search, set both `ZLIBRARY_EMAIL` and `ZLIBRARY_PASSWORD` privately. This adaptation of [ShelfBridge's Z-Library connector](https://github.com/selmant/shelfbridge/blob/main/internal/sources/zlib/search.go) uses a single configured origin and verified TLS. See [MIT notice](server/SHELFBRIDGE-LICENSE). It does not switch mirrors, forward credentials across hosts or bypass login challenges. Authenticated downloads resolve the file using the book ID and hash. External file hosts require public HTTPS on port 443 and receive no account headers or cookies. Anonymous downloads stay on the configured origin. Direct downloads require one valid EPUB or PDF up to 256 MiB. The source may impose additional limits.

The clients use cursor-based long polling. Batches contain up to 60 items, waiting up to 1.5 seconds when empty. An idle cursor expires after 90 seconds. A selection is valid for up to 15 minutes, subject to cache eviction or restart. Results are deduplicated by release fingerprint and limited to 3,000 eligible options per search, up to 30 pages of 100 per indexer and 100 Z-Library pages. A provider can return fewer or ignore pagination. The web dashboard and Kindle can still show successful sources if another fails.

## Unraid setup

Use one connector instance, a test Calibre library and a dedicated qBittorrent category first. Existing Readarr jobs should use a different category. Nothing here changes your existing applications' configuration.

1. In Unraid **Docker → Add Container**, set Name to `localshelf`, Repository to `alexchomiak/localshelf:latest`, and choose the private proxy network. Use the [variable list](unraid-variables.example) as a reference when adding individual variables. Replace example values with verified ones. Suggested Extra Parameters are `--user=10001:10001 --read-only --tmpfs=/tmp:rw,nosuid,nodev,size=512m --cap-drop=ALL --security-opt=no-new-privileges:true`.
2. Set `PROWLARR_URL`, `QBIT_URL` and `CALIBRE_URL` to their base URLs without API suffixes. All three accept HTTPS, or HTTP with a literal private IP (RFC 1918 IPv4, IPv6 ULA or loopback). For example, `http://192.168.0.37:9696` works if Prowlarr is mapped to port 9696. Verify host ports from Unraid. Inside a container, loopback refers to that container. HTTP sends credentials in cleartext, so restrict these endpoints to trusted private paths. Web redirects are rejected. Prowlarr magnet redirects are passed to qBittorrent without forwarding the API key. Use the Content Server URL without `/opds`, and the actual Calibre server library ID, which can differ from the display name. Omit `INDEXER_IDS` or leave it blank to search all currently enabled Prowlarr torrent indexers. Local Shelf checks the list on each new search. To restrict searches, set a comma-separated list of IDs such as `1,2`. Disabled and Usenet indexers are excluded. Check that the chosen indexers actually return eligible links. Do not expose these admin UIs to the internet.
3. Create the `localshelf` category in qBittorrent and configure its dedicated save path. Set `QBIT_DOWNLOAD_ROOT` to the absolute directory **as reported inside qBittorrent**. Map the same folder on Unraid to `/downloads` read-only. For example, if `QBIT_DOWNLOAD_ROOT` is `/data/downloads/localshelf` and the corresponding host path is `/mnt/user/data/downloads/localshelf`, use the latter as the host path. Do not mount your whole media share.
4. Map a persistent private appdata folder to `/state` read/write. Set ownership to the container UID/GID and mode 0700. Back up the SQLite ledger and Kindle key digest. Never point a new container at another running instance's state.
5. Set the credentials below in masked Unraid variables. Enter values directly in Unraid and restrict Docker access, template files and backups. Masking hides values on screen but a Docker administrator can still access them. Keep values out of Git and logs.

| Variable | Use |
| --- | --- |
| `ADMIN_PASSWORD` | Unique 12–256 character password for the web dashboard. Generate the separate Kindle key after signing in. |
| `PROWLARR_API_KEY` | Prowlarr API key |
| `QBIT_API_KEY` | Preferred for [qBittorrent 5.2.0+](https://github.com/qbittorrent/qBittorrent/wiki/API-Key-Authentication-%28%E2%89%A5v5.2.0%29). Under Preferences → WebUI → API Key, reuse the existing key privately if available. Rotating invalidates the previous key for all clients. |
| `QBIT_USERNAME` and `QBIT_PASSWORD` | Only needed if no qBittorrent key is configured. An invalid configured key fails without retrying the password. |
| `CALIBRE_USERNAME` and `CALIBRE_PASSWORD` | Dedicated [Content Server account](https://manual.calibre-ebook.com/generated/en/calibredb.html) with add access limited to the desired library. |

Existing installs can keep their read-only `/run/secrets` mount. Nonempty variables take precedence over the matching files `discover_token`, `prowlarr_key`, `qbit_api_key`, `qbit_user`, `qbit_password`, `calibre_user`, `calibre_password`, `zlibrary_email` and `zlibrary_password`. A configured qBittorrent API key always takes priority over password authentication. New private-proxy deployments need no secret files.

6. For a private Nginx deployment, set `TLS_ENABLED=false`. Connect only Local Shelf and Nginx to a dedicated Docker bridge with outbound access. Leave port 8080 unpublished. Terminate HTTPS at Nginx and preserve the entire `/discover/` prefix and Authorization header. Use [Cloudflare Full (strict)](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/full-strict/) when Cloudflare connects to Nginx over HTTPS.
7. If `TLS_ENABLED` is unset or true, the server uses HTTPS on 8443 and requires `/run/secrets/tls.crt` and `/run/secrets/tls.key`. A missing certificate never triggers a plaintext fallback. Browser, Kindle and external book sources still require HTTPS. The listener setting is independent of the service URLs. Click **Apply** and enable Autostart. Restart the connector after changing secret files.

In the HTTPS Nginx virtual host, use the following [proxy settings](https://nginx.org/en/docs/http/ngx_http_proxy_module.html) for private HTTP mode.

```nginx
location /discover/ {
    proxy_pass http://localshelf:8080;
    proxy_set_header Host $host;
    proxy_set_header Authorization $http_authorization;
    proxy_read_timeout 100s;
    proxy_cache off;
}
```

## Web dashboard

Open `https://your-connector-host/discover/` after deployment. Node 22 builds the React and Vite frontend during the Docker build. The Python service serves the compiled files and the API on the same port.

Sign in with `ADMIN_PASSWORD`. The dashboard exchanges it for a Secure, HttpOnly, SameSite=Strict session cookie. Refresh keeps you on the current dashboard page. Sign-out revokes the session across tabs. Server sessions expire after 12 hours or a restart. Keep the dashboard private and rate-limit login attempts at the proxy.

When upgrading, the old dashboard token still works as the password and an administrator bearer credential until you configure `ADMIN_PASSWORD` and recreate the container. This disables legacy administrator bearer access. Existing device keys remain valid with the same `/state` mount.

- **Overview** refreshes every 15 seconds. Counts reflect connector requests only. Calibre remains the source for browsing the full library.
- **Discover** searches eligible releases. Sending a request requires confirmation.
- **Requests** filters by title and status. Before using **Recheck transfer**, inspect the tagged torrent and check whether the book already reached Calibre. Rechecking a torrent retries import from the existing transfer. For a missing transfer, find the same release again in Discover, click **Request book**, then confirm **Retry missing transfer**. Local Shelf checks the old tag before resubmitting. **Retry download** for a direct job fetches the book again and may consume a download allowance.
- **Connections** checks enabled Prowlarr indexers, the qBittorrent category and Calibre library read access on demand. A successful check does not certify write permissions or download availability. Results reset on restart.

### Kindle API key

Under **Connections → Generate key**, save the one-time key privately. Only its SHA-256 digest is stored in SQLite. One device key is active at a time. Replacing or revoking it disables future requests with the old key. Queued jobs continue. Restoring an older database backup can restore an old key, so replace it after restoring. Keep the administrator password off the Kindle.

## Kindle client

Back up the existing plugin first. Copy `kindle/localshelf_hosts.example` to `kindle/localshelf.koplugin/localshelf_hosts.lua` and set both DNS hostnames. Use names only, no scheme, paths or port. Set them to the same hostname if the proxy routes both services. OPDS is at `/opds` and Discover at `/discover/api/`. Hostname configuration is ignored by Git. On the Kindle, **⋮ → LocalShelf → Change Server** overrides the Discover hostname and clears the session key on save. Enter a hostname only. KOReader saves it independently of the Calibre host. Keep checkout defaults for tests.

Copy the configured `localshelf.koplugin` directory into `/mnt/us/koreader/plugins/` and restart KOReader. The code targets the Kindle build of KOReader 2026.03 with its built-in OPDS parser and system curl. It assumes the existing books are in `/mnt/us/calibre` and new Kindle downloads belong in `/mnt/us/CalibreShelf`. It supports Calibre OPDS 1 Atom catalogs with Newest or Title navigation. Other OPDS servers are untested.

**All** uses the separate Calibre login. Remember me stores an unencrypted password-equivalent value in a root-only file outside USB storage. Use a read-only account and turn off passwordless root SSH. Sign out and forget the login before changing hosts or uninstalling. Discover uses a separate key. By default it lasts for one session. **Remember me on this Kindle** saves a verified key in an unencrypted, root-only file outside USB storage, bound to the Discover hostname. Anyone with root access can read it. **Sign out and forget key**, changing servers or a 401 response removes it from this device. To revoke the key on the server, use **Connections → Revoke key**. The legacy automatic download worker remains off unless separately configured and is unnecessary for requests.

## Tests and rollout

- `make test` runs Python 3.11+ and Lua 5.4 tests. No runtime pip dependencies.
- In `web/` with Node 22, run `npm ci`, `npm run build`, then `npm test`. Set `CHROME_PATH` to a Chrome executable or install the Playwright browser with `npx playwright install chromium`. Browser tests intercept all requests with sample data.
- `make image-test` builds a native image and runs the Python tests offline in Docker. It generates a temporary TLS identity for a loopback API test and runs real Calibre CLI import and duplicate checks against an isolated filesystem library. Remote Calibre authentication, physical Kindle interactions, Prowlarr and qBittorrent remain deployment tests.
- First try one authorized small EPUB. Verify the request tag, the completed content path, exactly one import and the same title in OPDS. Verify the original still seeds. Confirm a second request returns the prior job. Only then point the connector at your live library.
- To remove an imported, duplicate or review entry, open **Requests → request details → Delete request** and confirm. Deletion clears Local Shelf history for that request across devices. It leaves files, Calibre books and qBittorrent transfers alone. A new request can submit the same release again. Local file hashes are retained to prevent automatic inbox reimport. Active requests cannot be deleted.
- A job in **review** is intentionally not retried automatically. Check qBittorrent, mappings and Calibre before manual intervention. A missing tag or duplicate torrent can cause review after ten minutes. The dashboard can recheck an existing transfer. A worker restart during import also marks review. The most recent 50 jobs appear on the Kindle.
- For rollback, stop the connector, restore the previous plugin and restart KOReader. Preserve state, books and sidecars. Queued torrents remain in qBittorrent. No imported books are removed.

## Image layout and updates

The dashboard build, Debian Calibre CLI extraction and runtime packages use separate stages. Node and the Calibre desktop stack stay in build stages or are omitted entirely. The installed CLI subset supports Local Shelf's remote list and add operations. Keep your full Calibre Content Server running separately for metadata processing and cover rendering. Recheck EPUB and PDF imports after changing the Debian release or CLI dependency list.

The dependency layers precede the compiled dashboard and Python files. Unraid can reuse unchanged layers on subsequent pulls. The first slim release requires a new runtime layer. A base-image update, package change or cache miss can also increase the transfer size.

GitHub Actions uses the [BuildKit GitHub Actions cache](https://docs.docker.com/build/cache/backends/gha/) for intermediate stages and loads one amd64 image into Docker. `make test-built-image` tests that image before Docker tags and pushes it. For a clean local dependency refresh, run `docker build --pull --no-cache -t localshelf:local-test .` followed by `make test-built-image`.

## GitHub Actions and Docker Hub

Push this repo to your own GitHub repository with default branch `main`. Every push to `main` publishes `latest` and a commit-specific tag to Docker Hub after all tests and the image build pass. Same-repository pull requests publish the tested merge build under a branch tag with a PR number to prevent naming collisions. For example, PR #42 from `feature/book-search` updates `feature-book-search-pr-42` on each successful run. Unsupported characters become hyphens and long names are shortened to fit Docker’s 128-character limit. Fork and Dependabot PRs only test and build. Closing a PR leaves its tag in Docker Hub. Set repository Actions secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` with Docker Hub push permission. The image path is `<username>/localshelf`. The workflow ignores any older `DOCKERHUB_IMAGE` setting. To publish manually from **Actions → Test and publish Local Shelf → Run workflow**, choose `main`, enable **publish**, and choose a tag. On main, the workflow pushes the tested Linux amd64 image and a second immutable-by-convention `sha-<12 characters>` tag. Pin a known working version for rollback. The Docker image includes the connector and built dashboard. Kindle files and deployment settings stay outside the image.

## Interfaces

All API routes accept JSON POST and return JSON. Except for login, use `Authorization: Bearer <session-token>`. A generated Kindle key also works as the bearer token for search, request and requests only. The bridge never accepts a download URL from the Kindle.

| Route | JSON input | Response |
| --- | --- | --- |
| `/discover/api/login` | `{"password":"<admin-password>"}` | Returns a temporary dashboard session token |
| `/discover/api/logout` | `{}` | Invalidates the current dashboard session |
| `/discover/api/kindle-key` | `{"action":"generate"}` or `{"action":"revoke"}` | Admin only. Generation replaces any previous key and returns the new key once. |
| `/discover/api/dashboard` | `{"page":1,"limit":12,"group":"all","query":""}` | Filtered requests, global counts, worker state and check results |
| `/discover/api/check` | `{"service":"calibre"}` | Check result for calibre, qbit or prowlarr |
| `/discover/api/delete` | `{"id":"job-id"}` | Admin only. Removes one inactive request from history |
| `/discover/api/recheck` | `{"id":"job-id"}` | Queued status for a job awaiting review |
| `/discover/api/search` | `{"mode":"books","query":"author or title"}` | Title matches with a query per option |
| `/discover/api/search` | `{"mode":"options","query":"selected title and author"}` | First batch of options, source labels, selection IDs, pending and failed sources |
| `/discover/api/search` | `{"mode":"options","cursor":"previous-cursor"}` | Continue while `more` is true. Append returned items once. |
| `/discover/api/search` | `{"query":"author or title"}` | Legacy synchronous Prowlarr search, up to 40 items |
| `/discover/api/request` | `{"id":"selection-id"}` | Job ID and status |
| `/discover/api/requests` | `{}` | Latest jobs, progress and review notes |

Upstream references include the [Prowlarr search implementation](https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Search/SearchController.cs), [qBittorrent WebUI API](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29) and [Calibre CLI](https://manual.calibre-ebook.com/generated/en/calibredb.html).

### Troubleshooting a missing torrent

In Unraid, open the Local Shelf container logs and filter for `localshelf.transfer` and the `ls-…` tag in request details. Events show category verification, Prowlarr release retrieval, qBittorrent submission and tag verification. A failure before `add` means no add request went out. A timeout during `add` leaves the outcome uncertain. Check qBittorrent before retrying. Logs omit titles, URLs, credentials and raw service responses.

Recheck looks for a transfer already in qBittorrent. To resubmit a missing transfer, search for the same release again and confirm **Retry missing transfer**. Local Shelf checks the tag first and skips submission if it finds it.
