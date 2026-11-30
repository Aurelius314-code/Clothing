# eBay MCP and Agent Skills evaluation

## Objective
Enable Claude Code to verify API assumptions against official specifications and bounded live read-only requests, reducing manual debugging. Do not replace the existing Python Browse API client.

## Official upstream references
- https://github.com/eBay/npm-public-api-mcp
- https://github.com/eBay/public-api-migration-skills
- https://developer.ebay.com/develop/api-deprecation-status
- https://developer.ebay.com/api-docs/buy/api-browse.html

## Setup instructions for Claude
1. Inspect the current upstream README, package manifest, release version and credential handling. Verify package identity, exact environment variable names, OAuth behavior, supported operations and environment restrictions. Documentation and released implementations may differ, particularly for GraphQL and Sandbox.
2. On the user's Windows PC, check Node.js and npm availability (upstream previously documented Node 22+). If missing, explain the prerequisite and request approval before installation.
3. Review and pin a specific official npm package version before executing it. The previously documented invocation is `npx -y @ebay/npm-public-api-mcp`; verify it before use. Prefer a pinned version and local/user-scoped Claude MCP configuration, not a tracked .mcp.json containing credentials.
4. Reuse the existing local .env, whose keys are EBAY_CLIENT_ID, EBAY_CLIENT_SECRET, EBAY_MARKETPLACE_ID and EBAY_SHIP_TO_COUNTRY. Use a local launcher or equivalent secure environment injection to map these to the exact upstream variable names. Do not pass secrets as command-line arguments, print them, or upload them to GitHub. Do not overwrite .env. Verify git ignores local secrets/configuration.
5. Use application OAuth/client_credentials and the least required scope (existing Browse scope: https://api.ebay.com/oauth/api_scope). Do not request seller/user authorization or write permissions. If the package cannot enforce read-only operation, restrict exposed tools or do not connect it.
6. Register the verified command in Claude Code using the supported local MCP setup mechanism. On Windows, use the documented npx.cmd/cmd wrapper if required. Check tool discovery and report actual supported tools; do not assume GraphQL or Sandbox support.
7. Optionally inspect the official Agent Skills repository and install only relevant reviewed skills (authorization, notification, listing metadata and listing management where applicable). Verify names and installation syntax first. Skills are optional and not runtime dependencies.

## Audit tasks (in order)
- Inventory eBay endpoints, OAuth scopes, fields and notification events across active branches. Compare with current deprecation status and migration guide. The email deadline is 30 June 2027; check earlier field-specific deadlines. Existing main watcher uses identity/v1/oauth2/token, buy/browse/v1/item_summary/search and buy/browse/v1/item/{item_id}. Do not rewrite working REST endpoints without evidence.
- Check Marketplace Account Deletion configuration/handler separately, including any externally hosted handler; report what cannot be inspected.
- Discover supported Browse filters, category taxonomy, item aspects, keyword syntax and pagination. Test representative vintage knitwear, jackets and trousers searches.
- Verify Norway shipping context, destination-dependent fields, unavailable shipping and cost semantics. Do not infer international shipping from domestic rates.
- Compare search-result images and full-item galleries; identify missing images, ordering and URL variants.
- Evaluate token caching, rate limits, pagination and retry behavior. Start with at most ten live read-only requests; request approval for larger experiments. No purchases, bids, seller changes or other writes.
- Create minimal sanitized response fixtures for useful cases, removing seller identifiers, tokens, personal information and unnecessary listing content. Respect eBay data retention and deletion requirements.
- Propose small tested code changes only when findings justify them; keep MCP out of watcher.py runtime dependencies.

## Deliverables and acceptance
Write findings to EBAY_MCP_AUDIT_RESULTS.md with date, branch/commit, upstream package version, documentation links, actual tool capabilities, endpoints tested, request count, sanitized observations, deprecation findings, recommended changes and blockers. Clearly separate documentation claims, mock tests and live observations. Add regression tests for confirmed bugs on a feature branch; preserve existing data and verified measurements. Do not merge main without explicit approval.

## Current status
2026-11-30: Claude reviewed the upstream package, audited the code and added a launcher and two search fixes on this branch, without live eBay access. Results, and the remaining steps on the PC, are in [EBAY_MCP_AUDIT_RESULTS.md](EBAY_MCP_AUDIT_RESULTS.md).

Original handoff note: This is a handoff, not a completed installation. ChatGPT has not accessed the user's local PC or credentials, installed Node/MCP, or made live eBay requests. Claude must verify upstream setup details before execution. If local execution is unavailable, provide the exact remaining user steps and stop rather than claim success.
