---
description: Run a web performance audit via a web-performance-auditor persona subagent
disable-model-invocation: true
---

`/webperf` targets web applications specifically. Do not use it for utility libraries, CLIs, or server-only code with no browser-facing output.

## Determine the mode

**Deep mode** — activate when any of these is available:
- A Lighthouse JSON report file (e.g. `npx lighthouse <url> --output json --output-path ./report.json`)
- A PageSpeed Insights JSON response (includes Lighthouse + CrUX)
- A CrUX API response (requires `CRUX_API_KEY` or `GOOGLE_API_KEY`)
- A DevTools performance trace
- A live URL plus a configured browser MCP server (use its tools if present; this command does not assume one is installed)
- A locally installed `lighthouse` or `chrome-devtools` CLI that can capture the metrics

**Quick mode** — default when none of the above are available. Scan source code for structural anti-patterns and label every finding as `potential impact`.

## Run the audit

Spawn a `general` subagent with the `subagent` tool (`Task` in older opencode builds) using the `web-performance-auditor` persona. Pass it explicitly:

- The files, components, or diff under review
- Any artifact paths (Lighthouse JSON, PSI JSON, CrUX response, trace) or pasted JSON content
- The target URL or page name when known
- A note on which mode you expect (Quick or Deep), so the agent surfaces missing inputs if Deep was intended

The subagent returns a scorecard (only populated with sourced values), a ranked list of findings, positive observations, and proactive recommendations.

## Output

Return the full audit report to the user. No synthesis or merge step is needed — this is a single-persona command.
