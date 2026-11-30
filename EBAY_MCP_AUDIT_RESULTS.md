# eBay MCP and Agent Skills audit: results

**Date:** 2026-11-30
**Branch:** `feature/european-marketplace-research`. Started from `c366593`; this audit added `ff085df`, `06b57d6`, `991bf4e` and the commit with this file. `main` (`2527b25`) and the other 13 branches were read for comparison and not changed.
**Where it ran:** a Claude cloud session. It had no access to the Windows PC, the local `.env` or the database.
**Upstream package:** `@ebay/npm-public-api-mcp` **1.2.0** (latest on npm, published 2026-10-27).

## Summary

- **No live eBay requests were made (0 of the 10 allowed).** This session's network blocks `api.ebay.com`: the proxy refused the connection before it reached eBay. The PC was not connected. Everything below comes from documentation, source code or offline tests. Nothing here is a live observation.
- The MCP package was reviewed and pinned. It is read-only in production for REST (GET only). Its GraphQL mutation guard can be bypassed in principle (§2.3), so the GraphQL tools should be denied in Claude Code. Its own `.env` loading would also pick up this project's DeepSeek and Tradera keys if it started in the project folder. The new launcher handles both the pinning and the `.env` problem.
- **Two bugs were found and fixed with regression tests, based on eBay's documentation:**
  1. The scheduled eBay search never finds auction-only listings. Browse search returns only Buy It Now listings unless the search asks for auctions too.
  2. A `--limit-per-query` above 200 can fail on its second page (error 12515).
- **One compliance item to check:** Marketplace Account Deletion. No branch has a handler, and the app stores seller usernames (§6).
- None of the four endpoints the app uses has a deprecation entry. **The 30 June 2027 email deadline in the handoff could not be found** in eBay's documentation (§5).
- The Agent Skills repository is for migrating off Trading/SOAP APIs, which this app doesn't use. Nothing was installed.

### Evidence labels used below

- **[Docs]**: eBay's documentation, read on 2026-11-30.
- **[Source]**: read in the released package's code.
- **[Mock]**: offline tests with fakes.
- **[Live]**: nothing here has this label.

## 1. Requests made

| Target | Count | Purpose |
| --- | --- | --- |
| eBay APIs (`api.ebay.com`) | **0** | One unauthenticated connection attempt was refused by this session's proxy (HTTP 403 from the proxy). Nothing reached eBay and no credentials were used. |
| npm registry | 2 metadata lookups, 1 tarball download | Review only. Not installed, not executed. |
| GitHub | 2 shallow clones | `eBay/npm-public-api-mcp`, `eBay/public-api-migration-skills`, read only |
| Developer docs | Web reads | See Sources |

## 2. Upstream MCP server: `@ebay/npm-public-api-mcp`

### 2.1 Identity and pinning [Source]

| | |
| --- | --- |
| Versions on npm | 1.0.9 (2026-02-18), 1.1.0 (2026-08-14), **1.2.0 (2026-10-27, latest)** |
| Publisher | npm trusted publishing from GitHub Actions, with SLSA v1 provenance attestation; repository `github.com/eBay/npm-public-api-mcp`, Apache-2.0 |
| Integrity of 1.2.0 | `sha512-5wODVgv0fMqtmtOqlGY1pzHcWXJV7CKW9rMX/l90s7aZTsvOeOZOXY8Psxh90vzm10RmhFqTWMNEpUmzHSQZNw==` (downloaded tarball matches the registry) |
| Release vs. repository | npm `gitHead` = GitHub `main` HEAD `4baa705`; `src/` and README are identical |
| Node.js | README: 22 or higher. `package.json` has no `engines` field. |
| Dependencies | `@modelcontextprotocol/sdk` pinned to 1.26.0. The others use caret ranges (axios, zod, ajv, dotenv, js-yaml, swagger-parser, tsx). No shrinkwrap is published. |

The README's `npx -y @ebay/npm-public-api-mcp` has no version, and npx resolves the caret ranges again whenever it installs. The launcher therefore uses a one-time local install of exactly 1.2.0. npm's `package-lock.json` then pins the whole tree, and the launcher checks the integrity hash above before every start.

### 2.2 Configuration and OAuth [Source]

These are the environment variables the 1.2.0 code reads:

| Variable | Behaviour |
| --- | --- |
| `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` | Required. Same names as in this project's `.env`. |
| `EBAY_TOKEN_TYPE` | `application` (default) or `user` |
| `EBAY_REFRESH_TOKEN` | Used only in `user` mode |
| `EBAY_REQUIRED_SCOPES` | Application mode only. Defaults to `https://api.ebay.com/oauth/api_scope`. |
| `EBAY_API_ENV` | `production` by default. Any unknown value also means production. **`sandbox` allows every HTTP method and GraphQL mutations.** |
| `EBAY_API_DOC_URL_FILE` | Not in the README table. Replaces `query_ebay_api` with one tool per GET operation from the listed OpenAPI files. |
| `LOG_FILE_PATH` | Optional log file. Without it, only warnings and errors go to stderr. |

- `EBAY_MARKETPLACE_ID` and `EBAY_SHIP_TO_COUNTRY` are **not** read. To get the watcher's context, pass `X-EBAY-C-MARKETPLACE-ID: EBAY_GB` and `X-EBAY-C-ENDUSERCTX: contextualLocation=country%3DNO` as `headers` on each `call_ebay_api` call.
- OAuth uses the client-credentials grant. The token is kept in memory, refreshed 5 minutes before it expires, and refreshed once more after a 401 (one extra token request).
- Logs contain key lengths and error messages, never the secret or the token.
- The server calls `dotenv.config()` at start, which reads `.env` from its working folder. Claude Code normally starts local servers from the folder it was started in. In the project folder, the server would load this project's `.env`, including `DEEPSEEK_API_KEY` and the Tradera keys. Existing variables are not overwritten.

### 2.3 Tools and read-only enforcement [Source]

The tool list below comes from the registration code, not from runtime discovery (§11, step 7).

| Tool or prompt | What it does | Read-only? |
| --- | --- | --- |
| `query_ebay_api` | Natural-language search of eBay's OpenAPI specs. Sends the prompt to `api.ebay.com/developer/mcp/v1/search` with the app token. | Yes |
| `call_ebay_api` | Calls a REST endpoint | In production, only `GET` passes validation. The hostname is forced to `api.ebay.com`, so the token isn't sent to other hosts. The URL scheme is not forced: an `http://` URL would send the token unencrypted to `api.ebay.com:80`. |
| `query_ebay_graphql` | Schema search | Yes |
| `call_ebay_graphql` | Runs a GraphQL document | Production refuses documents that **start with** `mutation`. A document that starts with a query, also contains a mutation and selects it with `operationName` passes this check. Whether eBay would then run it is unverified. The application token with the Browse scope limits the damage, but this project doesn't use GraphQL. **Deny both GraphQL tools** (§11, step 6). |
| Prompts | `interpret_user_request`, `interpret_graphql_request` | No API calls |

Read-only operation therefore depends on three things. The launcher sets all three and tests that it does [Mock]:

- production mode
- an application token with only `api_scope`
- no refresh token

## 3. Agent Skills: `eBay/public-api-migration-skills`

- The current version is 1.0.2 (2026-07-03, HEAD `9fefe41`).
- It has nine skills: account-management, authorization, communication, listing-management, listing-metadata, notification, offers-and-leads, order-management and other-apis. All of them map Trading/SOAP calls to REST or GraphQL.
- This app uses only the REST Browse API and the client-credentials grant, so there is nothing to migrate.
- Installing them takes `npx skills` (the vercel-labs CLI), which is another unreviewed package.
- **Not installed. Recommendation: don't.**
- The only relevant content is the Browse `search` reference in listing-metadata. It confirms the Buy It Now default in §7.

## 4. eBay usage across all 15 branches [Source: this repository]

All branches use the same four endpoints, one scope and two headers.

| Endpoint | Code | Branches |
| --- | --- | --- |
| `POST identity/v1/oauth2/token` (client credentials, scope `https://api.ebay.com/oauth/api_scope`) | `watcher.token()` | all |
| `GET buy/browse/v1/item_summary/search` | `watcher.fetch()` | all |
| `GET buy/browse/v1/item/{item_id}` | `watcher.get_item()`, for photo analysis | all |
| `GET buy/browse/v1/item/get_item_by_legacy_id` | `listing_inspector.inspect()`, for the **🔗 Inspiser eBay** tab in `app.py` | all |

- **Headers:** `X-EBAY-C-MARKETPLACE-ID` (default `EBAY_GB`) and `X-EBAY-C-ENDUSERCTX: contextualLocation=country%3D<EBAY_SHIP_TO_COUNTRY>`.
- **Fields read on `main`:** `itemSummaries`, `itemId`, `title`, `price`, `currentBidPrice`, `bidCount`, `buyingOptions`, `itemWebUrl`, `image`, `thumbnailImages`, `additionalImages` (`imageUrl`), `seller.username`, `shippingOptions[].shippingCost`, `localizedAspects`, `description`, `shortDescription` and `categoryId`. `itemLocation` is also read on `main`, `sok/sendes-fra-land`, `data/*`, `filter/merke-svarteliste` and `analyse/blend-er-ikke-ren-ull`.
- **Notification events:** none on any branch.
- **`main` vs. this branch:** this branch started from the older `feature/tradera`. `main` adds a second eBay search for a Swedish address (`country='SE'`, with its own marketplace) and `itemLocation`. `main` has the same paging loop in `fetch()` and the same `search_prefilter.py`, so both fixes in §8 need porting to `main`. Its `fetch()` also takes `country` and `marketplace`.

## 5. Deprecations [Docs]

- **API Deprecation Status page:** no entry for Browse `search`, `getItem` or `getItemByLegacyId`, for the OAuth client-credentials token endpoint, for username or email fields, or for Marketplace Account Deletion. The Finding and Shopping APIs were decommissioned on 2025-02-04 and point to Browse; this app doesn't use them. The latest deadline listed is 2027-03-15 (`GeteBayDetails`, Trading API, not used).
- **Data-handling update:** from 2025-09-26, usernames of U.S. buyers and sellers are replaced by immutable user IDs. This includes Browse `itemSummaries.seller.username` and `seller.username`. It applies only to developers in China, Russia, North Korea, Cuba, Iran and Venezuela, so it isn't expected to affect this app. If it ever did, the relisting fingerprint would still work, because the IDs are stable.
- **"Email deadline 30 June 2027":** not found on the deprecation page, the data-handling page or the developer newsletters. *Where does this date come from?* Until that is known, it is treated as unverified.
- **Earlier field-specific deadlines for the fields in §4:** none found.

## 6. Marketplace Account Deletion

**Requirement [Docs].** Every application must either:

- subscribe, with a public HTTPS endpoint. It must answer the challenge with the SHA-256 of challenge code + verification token + endpoint, acknowledge notifications with a 2xx status, and delete the user's data; or
- opt out with "Not persisting eBay data".

"Providing incorrect exemption information may result in penalties or account disablement".

**What the code does.**

- No branch has a handler. One couldn't run here anyway, because the watcher runs on a PC with no public endpoint.
- The app does persist eBay data. `listings.seller` holds seller usernames in `wardrobe.sqlite3`. Titles, prices, photo URLs and DeepSeek output are stored too, plus a SHA-256 fingerprint of seller and title.
- So "not persisting eBay data" would not describe the current code.

**What couldn't be inspected.**

- Which option the keyset has in the Developer Portal (Application Keys → Alerts and Notifications)
- Whether a handler is hosted anywhere else

**Options. This is your decision; no code was changed.**

- (a) Subscribe, with a small hosted handler. Deletions would then have to reach the local database.
- (b) Stop storing seller usernames: keep a salted hash for relisting detection, and drop the seller from the report and app. The listing data itself would still be stored.
- (c) Ask eBay developer support which option fits a personal, local tool.

## 7. Browse API behaviour compared with the code [Docs] vs [Source]

| Topic | eBay documentation | Code | Status |
| --- | --- | --- | --- |
| Default buying options | Only listings with `FIXED_PRICE` are returned unless `buyingOptions` is filtered. An auction with Buy It Now drops out after its first bid. Several values: `buyingOptions:{FIXED_PRICE\|AUCTION}`. | No `buyingOptions` filter by default. `search_filters.json` doesn't set one and the app has no setting for it. | **Bug, fixed in `06b57d6`** |
| Paging | `limit` up to 200. `offset` must be 0 or a multiple of `limit` (error 12515). At most 10,000 results. | `limit=min(200, limit-offset)`, so for example limit 260 sends offset 200 with limit 60 | **Bug, fixed in `ff085df`** |
| `deliveryCountry:NO` | Only items that can be shipped to that country | Always sent | OK |
| `contextualLocation` | Recommended. Needed for calculated shipping. The postal code must be included where a country uses postal codes. | Country only | **Proposal:** optional `EBAY_SHIP_TO_POSTAL_CODE`. Calculated-shipping listings probably come back without a cost now. Needs a live check. |
| Shipping semantics | `shippingCostType` is FIXED or CALCULATED. getItem also has `shipToLocations` and `shippingOptions.importCharges`. | `_cheapest_shipping` stores `None` when there is no quote [Mock confirms]. It never infers from domestic rates. | OK, but "no quote" mixes "calculated, unknown" with "doesn't ship to NO". The second can happen for listings added by hand. **Proposal:** store a shipping status after live fixtures. |
| Price filter | `price:[..X]` needs `priceCurrency` | Enforced in `ebay_filters` | OK |
| Category and aspects | One `category_ids` per request. `aspect_filter` needs `category_ids`. | Keyword search only | Possible improvement: category IDs for men's clothing from the Taxonomy API (needs live discovery) |
| Keyword syntax | `(a, b)` means OR | Plain terms | OK |
| getItemByLegacyId | Multi-variation listings fail with error 11006 and an `itemGroupHref`, unless `legacy_variation_id` is passed | Inspector shows the HTTP error | Rare for vintage. **Proposal:** a clearer message. |
| Images | Search returns `image`, `thumbnailImages` and `additionalImages`. getItem returns `image` and `additionalImages`. | Merged, deduplicated by image ID, rewritten to `s-l1600` | **Unverified:** that every photo has an `s-l1600` version, and that search and getItem galleries match in order. Live requests 5 to 7 in §11 check this. |
| Call limits | Browse 5,000 calls/day. Client-credentials token 1,000/day. | One token per watcher run. One token per click in the app's eBay inspector. | About 96 searches per run (46 wanted targets, 96 terms in this branch's `wardrobe.json`), plus 1 token, plus up to 100 getItem: about 200 calls. `main`'s Swedish search adds about 100. Fine for a few runs a day. **Proposal:** cache the token in `app.py`. |
| 429 and retries | Honour 429 | No retry. A failed query is printed and the next query is tried. | **Proposal:** stop the eBay search on 429, as Tradera already does. Not changed without live evidence. |

## 8. Changes on this branch

| Commit | Change | Evidence | Tests |
| --- | --- | --- | --- |
| `ff085df` | `watcher.fetch()` asks for the same page size on every page and cuts the last page locally. Capped at 10,000. Default runs (limit 40) send the same single request as before. | [Docs]: error 12515 and the offset rule | `tests/test_ebay_search_paging.py` [Mock]. The old code fails 3 of its cases: limits 260, 330 and the 10,000 cap. |
| `06b57d6` | eBay searches send `buyingOptions:{FIXED_PRICE\|AUCTION}` unless `buying_options` is set to one format in `search_filters.json` | [Docs]: search method note and Browse overview | `tests/test_search_prefilter.py`. One existing expected string was updated. |
| `991bf4e` | `tools/ebay_mcp_launcher.py`, `tools/ebay_fixtures.py`, `.gitignore` entries for `.claude/settings.local.json` and `ebay_raw/` | [Source] §2 | `tests/test_ebay_mcp_launcher.py`, `tests/test_ebay_fixtures.py` [Mock] |

**What the auction change means.**

- eBay searches will now return auction listings too. That means more listings to review and more DeepSeek analyses, still capped by `--analyze-limit`.
- To go back, drop `06b57d6`, or set `"enabled": true` and `"buying_options": "FIXED_PRICE"` in `search_filters.json`.
- It is a separate commit so it can be dropped on its own.

**Not changed:**

- `watcher.py` and `app.py` have no MCP or Node dependency.
- No database schema, data, measurements or `wardrobe.json` changed.

**Launcher, as tested:**

- It passes only `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`, in the environment and never as arguments.
- It forces `EBAY_TOKEN_TYPE=application`, `EBAY_REQUIRED_SCOPES=https://api.ebay.com/oauth/api_scope` and `EBAY_API_ENV=production`.
- It removes every other `EBAY_*` variable and every other `.env` key.
- It refuses a package whose version or integrity hash differs, and refuses to start if its install folder contains a `.env`.
- It starts the server in the install folder.
- `--check` validates everything without starting the server. All messages go to stderr, because stdout is the MCP channel.

## 9. Tests

- Command: `python -m pytest -q tests eval/tests`. Before: 44 passed, 1 skipped. **After: 82 passed, 1 skipped.** All tests are offline [Mock].
- The launcher was also smoke-tested in the cloud session with a fake `node` on Linux. stdio passed through, the working folder was the install folder, no secret appeared in argv, `EBAY_API_ENV=sandbox` in the parent was overridden and `DEEPSEEK_API_KEY` was absent.
- **Not run:** the real MCP server, anything on Windows, anything against eBay.

## 10. Fixtures

No eBay responses were available, so **no fixtures were created**. The test input in `tests/test_ebay_fixtures.py` is hand-made in the documented shape and labelled as such.

`tools/ebay_fixtures.py` makes fixtures from real responses:

- keeps only the fields the watcher reads
- replaces item numbers, links, image IDs and sellers with stable placeholders
- keeps only the country of locations
- drops description text

Raw responses go in `ebay_raw/` (ignored by git). Sanitized ones go in `tests/fixtures/ebay/`.

## 11. Remaining steps on the Windows PC

1. **Get the branch.** In PyCharm: Git → Pull on `feature/european-marketplace-research`. Then run `python -m pytest -q tests eval/tests`. Nothing here touches `wardrobe.sqlite3`, `.env` or the venv.
2. **Check Node.js** with `node --version`. Version 22 or newer is needed. If it is missing or older, install Node.js 22 LTS from nodejs.org. Nothing was installed for you.
3. **Install the pinned server outside the project.** Run `python tools/ebay_mcp_launcher.py --install-help` and run the PowerShell lines it prints. It uses `npm install --prefix $env:LOCALAPPDATA\ebay-mcp\1.2.0 --ignore-scripts --save-exact @ebay/npm-public-api-mcp@1.2.0`.
4. **Check the setup** with `python tools/ebay_mcp_launcher.py --check`. It should print `OK`, and never prints a key.
5. **Register it in Claude Code, local scope.** This stores it in `%USERPROFILE%\.claude.json` for this project only, with no keys. Run in the PyCharm terminal with the project venv active:
   ```powershell
   $py = (Get-Command python).Source
   claude mcp add --scope local ebay-api -- $py "$PWD\tools\ebay_mcp_launcher.py"
   ```
   No `cmd /c` is needed, because the command is `python.exe`, not `npx`.
6. **Deny the GraphQL tools.** Put this in `.claude/settings.local.json` in the project; it is ignored by git:
   ```json
   {"permissions": {"deny": ["mcp__ebay-api__call_ebay_graphql", "mcp__ebay-api__query_ebay_graphql"]}}
   ```
7. **Start `claude` in the project folder.** In `/mcp`, check that `ebay-api` is connected and note the tools it actually lists.
8. **Live check, at most 10 requests to `api.ebay.com`.** Spec searches with `query_ebay_api` count too. Use headers `X-EBAY-C-MARKETPLACE-ID: EBAY_GB` and `X-EBAY-C-ENDUSERCTX: contextualLocation=country%3DNO`. Save raw output to `ebay_raw/`, then run `python tools/ebay_fixtures.py ebay_raw/<file>.json tests/fixtures/ebay/<file>.json`.
   1. Token: the first call mints it.
   2. `search` with `q=harris tweed jacket`, `filter=deliveryCountry:NO`, `limit=50`. Note `total` and the `buyingOptions` counts.
   3. The same with `filter=deliveryCountry:NO,buyingOptions:{FIXED_PRICE|AUCTION}`. A larger `total` with `AUCTION`-only items confirms §8 `06b57d6`.
   4. `search` with `q=lambswool jumper`, `fieldgroups=CATEGORY_REFINEMENTS`, to see the category IDs for men's knitwear.
   5. `search` with `q=pleated wool trousers`. Note the shipping cost types for NO.
   6. `getItem` for one fixed-price result: compare its images and order with the search result, and check `shipToLocations` and `importCharges`.
   7. `getItem` for one auction result: check `price` vs `currentBidPrice`, and `minimumPriceToBid`.
   8. `get_item_by_legacy_id` for the item from step 6: the inspector's path.
   9. `GET developer/analytics/v1_beta/rate_limit/?api_name=browse`: actual quota and usage.
   10. Spare.
9. **Check the Marketplace Account Deletion setting** in the Developer Portal against §6.
10. **Port to `main`.** After review, port `ff085df` and `06b57d6` to `main` with your approval. Its `fetch()` has the same loop with extra arguments.

## 12. Blockers and open questions

- **No live access from this session.** `api.ebay.com` is blocked here and the PC was offline. All [Docs] claims in §7 still need the live check in §11.8.
- **Runtime tool discovery** of the MCP server is not done. The tool list is from source only.
- **The launcher is untested on Windows.** That includes stdio pass-through through `subprocess` and whether `node` exits when Claude Code closes the connection.
- **The source of the "30 June 2027" email deadline is unknown.**
- **The Marketplace Account Deletion choice** (subscribed or exempt) is unknown, and the current code stores seller usernames.
- **The auction change is a product decision.** It is kept as a separate commit.

## Sources

eBay MCP server: https://github.com/eBay/npm-public-api-mcp. Migration skills: https://github.com/eBay/public-api-migration-skills. API deprecation status: https://developer.ebay.com/develop/api-deprecation-status. Data handling update: https://www.developer.ebay.com/api-docs/static/data-handling-update.html. Marketplace user account deletion: https://developer.ebay.com/develop/guides/marketplace-user-account-deletion.md. Browse search: https://www.edp.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search. Browse overview: https://www.developer.ebay.com/api-docs/buy/browse/static/overview.html. Buy API field filters: https://developer.ebay.com/api-docs/buy/ref-buy-browse-filters.html. searchByImage paging notes: https://www.developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/searchByImage. Browse release notes (error 12515): https://developer.ebay.com/api-docs/buy/browse/release-notes-archive.html. getItemByLegacyId: https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItemByLegacyId. API call limits: https://developer.ebay.com/develop/get-started/api-call-limits. OAuth rate limits: https://developer.ebay.com/api-docs/static/oauth-rate-limits.html. Developer Analytics getRateLimits: https://developer.ebay.com/api-docs/developer/analytics/resources/rate_limit/methods/getRateLimits. Claude Code MCP: https://docs.anthropic.com/en/docs/claude-code/mcp. Claude Code MCP quickstart: https://code.claude.com/docs/en/mcp-quickstart.md. Claude Code permissions: https://code.claude.com/docs/en/permissions.
