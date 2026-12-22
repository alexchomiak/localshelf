# Connect Local Shelf to ChatGPT via Keycloak

Skydive, configure the **existing** Local Shelf container on Unraid for one owner's ChatGPT account. Use the existing Cloudflare → Nginx → Local Shelf route. Stop after read-only verification. Never submit a book request during setup.

## 1. Check prerequisites

- Record the running image digest and current proxy rules for rollback. Preserve the state volume, existing ports, dashboard, Kindle access and provider settings. Keep secrets out of logs, chat, screenshots and files in Git.
- Verify that a published `alexchomiak/localshelf` image contains `/app/server/mcp_api.py` and the Python `jwt` and `cryptography` modules. Pin that verified image by digest. If unavailable, stop and report that the MCP build needs publishing.
- Identify the public HTTPS Keycloak realm and the owner's account. If either is uncertain, ask the owner. Read the realm's public `<issuer>/.well-known/openid-configuration`. Use its exact `issuer` below. Verify discovery advertises S256 and that Local Shelf can reach `<issuer>/protocol/openid-connect/certs` with TLS verification enabled.

## 2. Register ChatGPT in Keycloak

1. In the existing realm, create a dedicated OpenID Connect client named `localshelf-chatgpt`. Enable client authentication and Standard Flow (authorization code). Require PKCE S256. Disable implicit flow, direct access grants and service accounts. Keep anonymous client registration disabled. Leave issuer identification enabled.
2. In ChatGPT, open **Plugins → + → Add custom MCP server**. Use **Local Shelf**, `https://localshelf.chom.es/mcp`, and OAuth with the predefined client. Have the owner enter the client ID and secret directly in ChatGPT. If workspace policy blocks custom servers or write tools, report that limitation.
3. Copy the **exact production redirect URI** from ChatGPT's server management page into Keycloak's Valid Redirect URIs. If setup must be saved first, leave sign-in pending until the URI is registered. Never use a wildcard. The callback can vary by client and issuer.
4. Create an OIDC client scope named `localshelf`. Enable **Include in token scope** and assign it as a **default** scope only on this client. Add an **Audience** mapper to that scope with **Included Custom Audience** set to `https://localshelf.chom.es/mcp`. Add it to the access token only. Use RS256 access tokens.
5. Use Keycloak's client scope evaluation for the owner to verify the access token claims privately. Expect `typ=Bearer`, `azp=localshelf-chatgpt`, the exact realm issuer, the MCP URL in `aud`, and `localshelf` in `scope`. Use the owner's exact `sub` for the allowlist. Never paste a token into a decoder or chat.

See [OpenAI OAuth and callbacks](https://developers.openai.com/plugins/build/auth), [ChatGPT setup](https://developers.openai.com/plugins/deploy/connect-chatgpt), [Keycloak OIDC endpoints](https://www.keycloak.org/securing-apps/oidc-layers) and [Keycloak audience mapping](https://www.keycloak.org/docs/latest/server_admin/index.html#_audience).

## 3. Edit the existing Unraid container

Add all four variables together. Replace both placeholders before applying. Partial configuration prevents startup.

```dotenv
MCP_PUBLIC_URL=https://localshelf.chom.es/mcp
MCP_KEYCLOAK_ISSUER=https://<keycloak-host>/realms/<realm>
MCP_CLIENT_ID=localshelf-chatgpt
MCP_ALLOWED_SUB=<owner-sub>
```

Keep `TLS_ENABLED=false` on the existing private Nginx hop. The public URL must use HTTPS and end in `/mcp` without a trailing slash. Local Shelf verifies signed access tokens with Keycloak's public keys. It needs no OAuth client secret, dashboard password change or Kindle key for MCP.

## 4. Check Cloudflare and Nginx

Forward the following paths unchanged to Local Shelf. Keep TLS validation enabled on public connections. Preserve Authorization, WWW-Authenticate, MCP-Protocol-Version, response status and JSON bodies. Buffer incoming POST bodies so the backend receives Content-Length. Disable caching, interactive sign-in redirects and browser challenges only for these routes. Never log authorization headers or request bodies.

- `/mcp` handles [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) with JSON POST responses.
- `/.well-known/oauth-protected-resource/mcp` serves public OAuth discovery.
- `/.well-known/oauth-protected-resource` serves the same discovery for clients using the root fallback. Preserve any other service's existing metadata and report conflicts.

## 5. Verify without downloading

Run these public checks without cookies, tokens or redirect following.

```sh
base=https://localshelf.chom.es
curl -fsS "$base/.well-known/oauth-protected-resource/mcp"
curl -fsS "$base/.well-known/oauth-protected-resource"
curl -sS -D - -o /dev/null -H 'Content-Type: application/json' \
  --data '{"jsonrpc":"2.0","id":1,"method":"ping"}' "$base/mcp"
```

Both metadata responses should return JSON with the exact resource URL, realm issuer and `localshelf` scope. The unauthenticated POST should return **401** with a Bearer WWW-Authenticate challenge pointing to the path-specific metadata. HTML or redirects indicate proxy interception. A 404 suggests an older image, disabled MCP or a path mismatch.

Have the owner sign in through Keycloak and refresh ChatGPT's tool list. Check for all five tools. If authenticated calls still return 401, check the claims in step 2, server time and Keycloak certificate endpoint reachability.

| Tool | Expected behavior |
| --- | --- |
| `search_library` | Find a known Calibre EPUB by title or author, up to 30 matches. |
| `search_books` | Discover Open Library titles. Metadata alone does not establish availability. |
| `list_book_options` | Search configured providers by query. Follow each cursor while `more` is true, even after an empty batch. Only show EPUB options. |
| `request_book` | **Write action. Verify registration only.** Requires a temporary option ID from MCP. |
| `get_request` | Read progress for an existing request ID if available. |

Suggested read-only check for ChatGPT:

> Search my library for Pride and Prejudice, then list available EPUB options for the title. Do not request or download anything.

The same OAuth scope permits reads and writes. Keep ChatGPT write confirmations enabled. The server checks the option ID and format but cannot verify conversational approval. Search cursors expire after 90 seconds of inactivity and options after 15 minutes. A provider may mislabel a transfer. A non-EPUB torrent file goes to review before import.

Report the image digest, discovery and authentication outcomes, visible tool names and remaining blockers. Omit secrets and personal identifiers.

## Rollback

Disconnect the ChatGPT integration, disable its dedicated Keycloak client and clear all four MCP variables together. Apply the Unraid template and verify that /mcp returns 404 and existing dashboard and Kindle access still work. Restore the previous image digest and proxy rules if needed. Keep the state volume and Calibre library intact.
