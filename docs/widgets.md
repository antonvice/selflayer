# Selflayer widgets

Type `widget: show weather, CPU and my next meetings` in Punk Bar, then press Return. You can also open Widgets and enter a description or start with Local weather, Morning briefing or Mac load. The examples and simple weather shortcut work without starting an LLM. A forecast still needs internet access.

1. Review the preview. For a named city, confirm the lookup and select a match. For local weather, allow Location Services or use a named city instead.
2. Describe a change such as “replace Calendar with CPU and RAM”. You can also add, move or remove sections directly. Combine up to five distinct sections.
3. Name the widget and save. **Show on island hover** replaces the current hover view. Live approvals still take priority.
4. Search by the saved name in Punk Bar to reopen it. Uncheck the hover option and save to return to Weather, or choose a different view under Widgets → Camera island.

## Connect an API

Try these in Punk Bar. Press Return to open the editor.

| Prompt | What to review |
| --- | --- |
| `widget: ETH-EUR price` | A [Coinbase spot quote](https://docs.cdp.coinbase.com/coinbase-app/track-apis/prices). Check the pair before allowing it. |
| `widget: track flight BAW117` | An [ADS-B callsign lookup](https://www.adsb.lol/docs/open-data/free-adsb-api). Use an ICAO callsign. A flight outside receiver coverage or off the air can have zero matches. This is aircraft telemetry, without booking details or arrival predictions. |
| `widget: api: Wikimedia` | A keyword ready to search the [APIs.guru directory](https://apis.guru/api-doc/). |
| `widget: https://metrics.example.org/v2/sales` | An example address. Replace it with the read-only JSON endpoint for your dashboard. Keep secrets out of the address and prompt. |

1. **Choose a source.** Open Widgets → API connections, or Connect API in the editor. Search downloads public directory metadata and filters it locally. Selecting a result reads its public [OpenAPI](https://spec.openapis.org/oas/v3.1.0.html) or Swagger JSON definition once. You can also paste your own definition URL and choose Read OpenAPI, or use a JSON endpoint directly.
2. **Review the request.** Choose a GET and replace any placeholders in the address. Check the domain, path and query. A directory listing does not guarantee a service is trustworthy, free, current or read-only. Only use trusted read endpoints. For a business API, use a limited read-only Bearer or X-API-Key credential in its own field. Allow once & preview sends a single GET to that destination. Closing the preview grants no ongoing access.
3. **Choose fields.** Select one to five values, edit their labels, name the connection and choose a refresh interval. Connect & add grants the exact GET until revoked. Save widget separately to keep the layout. Each section displays selected values, the source host and the last sample time.
4. **Reuse or revoke.** In another widget, choose Connect API and Add next to the saved source, or enter its exact name as a prompt. Deleting a widget preserves connections used elsewhere. Widgets → API connections → Revoke → Confirm revoke removes permission and the local Keychain credential for all widgets using it. It cannot undo a request already sent or invalidate a token at the provider.

For example, search Wikimedia, select its definition, filter for “most viewed articles” and fill in `en.wikipedia/all-access/2025/01/01` after `/pageviews/top/`. Choose the first article and its view count. This path shows a fixed historical date. Changing any request parameter requires a fresh approval.

## Implementation

The [Composer gallery](https://a2ui-composer.ag-ui.com/gallery) shows Weather Current and Calendar Day. Its [custom catalog](https://a2ui-composer.ag-ui.com/custom-catalog) demonstrates reusing app-defined components. The same approach appears in [AI2UI](https://par2labs.com/resources/ai2ui-generative-interfaces). Selflayer uses the existing Tauri bridge for transport. A separate [AG-UI stream](https://docs.ag-ui.com/introduction) would be useful for a remote or streaming agent later.

The local Qwen model proposes a small layout or a change set via `scripts/studio_api.py`. It sees the description and prior layout, without any live readings or event data. The webview validates the proposal, then compiles it to a read-only subset of [A2UI 1.0](https://a2ui.org/specification/v1.0-a2ui/). The private catalog is `urn:selflayer:widgets:1`. A `createSurface` contains a root Column and ordered children bound with `@path`. Each source updates its own binding using `updateDataModel`. No external catalog, code, markup, RPC or arbitrary URL is accepted from the model. Composer exports cannot be imported directly.

| Sections | Source | Refresh while shown |
| --- | --- | --- |
| Weather, Hourly | Open-Meteo via the existing native forecast cache | 15 minutes |
| Calendar | macOS Calendar, read-only, up to three events | 1 minute |
| CPU, Memory, GPU, Disk, Processes | Shared Punk Bar monitor sample | 5 seconds |
| Clock | Mac time | 15 seconds |
| Connector | Approved GET and selected JSON fields | 1, 5, 15 or 60 minutes |

Only the layout, title, units, chosen city and island preference persist in the local webview store. Current location uses the existing rounded-coordinate weather request. The gallery displays saved definitions without starting polling for every card.

The local model can suggest a directory keyword. It cannot authorize requests. The widget editor manages permissions and the camera island can only read an existing connection ID. The native bridge keeps the approved URL, name, field paths, labels, auth type and interval in a local permissions file. Credentials go into macOS Keychain bound to the ID and URL. Dashboard responses stay in memory. The editor samples up to 120 scalar fields across nine levels, the first five entries in each array and 240 characters per string. A preview expires after five minutes. Source refreshes share a cache and run only for mounted widgets. Array references follow positions, so use stable endpoints for tracking specific records.

Only public IPv4 HTTPS services on port 443 are supported. The bridge pins resolved public addresses, rejects redirects, skips proxy settings, and limits data responses to 1 MiB and JSON definitions to 6 MiB. Discovery supports inline GET operations, with editable addresses for custom parameters. OAuth flows, external schema references, arbitrary scripts, private hosts and write operations are out of scope.

Run `node --test tests/widgets.test.cjs` and `node scripts/check-widget-connectors.cjs` for local examples and the synthetic browser flow. Run `cargo test --manifest-path src-tauri/Cargo.toml connectors::` for native checks. Adding `-- --include-ignored` contacts public APIs and creates and deletes a temporary synthetic Keychain entry on macOS.
