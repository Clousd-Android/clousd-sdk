# Clousd: cloud Android phones for AI agents

[![tests](https://github.com/Clousd-Android/clousd-sdk/actions/workflows/tests.yml/badge.svg)](https://github.com/Clousd-Android/clousd-sdk/actions/workflows/tests.yml)
[![PyPI clousd](https://img.shields.io/pypi/v/clousd?label=clousd)](https://pypi.org/project/clousd/)
[![PyPI clousd-mcp](https://img.shields.io/pypi/v/clousd-mcp?label=clousd-mcp)](https://pypi.org/project/clousd-mcp/)
[![MCP registry](https://img.shields.io/badge/MCP%20registry-io.github.Clousd--Android%2Fclousd--mcp-6366f1)](https://registry.modelcontextprotocol.io)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Clousd-Android/clousd-sdk MCP server](https://glama.ai/mcp/servers/Clousd-Android/clousd-sdk/badges/score.svg)](https://glama.ai/mcp/servers/Clousd-Android/clousd-sdk)

Every agent framework can tap a phone. Almost none has a phone worth tapping.

**Clousd is the phone.** Each device is a full Android system in the cloud, on the Android version you pick (12 to 17),
with its own network exit in the country you choose. Hand your agent an API key and it does the rest: creates the phone,
gives it internet, drives the screen step by step, installs your apps and opens ADB.

This repository is the public side of it: the OpenAPI description, the Python client, the MCP server and the skill for
coding agents.

## What an agent does with a key

**Sets the phone up.** `options` shows what can be chosen (Android versions, exits with prices, countries),
`device_create` makes the phone, `device_network` changes its country, puts it on your own proxy or asks for a new IP.
The phone's time zone, language and SIM follow its exit by themselves.

**Drives it.** `observe` returns a fresh screenshot with a number on every element; `act` taps an element, types,
swipes, opens apps and links, and waits until the screen settles. Reset returns a phone to a fresh state.

**Hands it to your tools.** `adb` opens ADB for your addresses; `apps` and `library` put your APKs and files on phones.

**Shows it in your own product.** A short-lived ticket and an iframe put a phone's live screen, with touch and
keyboard, into your page or app: [clousd.com/docs/embed](https://clousd.com/docs/embed/).

**Coming soon: give it the goal.** `POST /v1/runs`, `c.run(...)`, the `run` tool - a task in plain words done by
Clousd's own phone agent. Until it is available the `run` tool only says so, and your agent does the steps itself.

## Quick start

### MCP

Hosted, nothing to install: `https://api.clousd.com/mcp`. Apps with connectors (Claude.ai, ChatGPT…) sign in with
OAuth - just add the URL. Other clients send the key in the header:

```json
{
  "mcpServers": {
    "clousd": { "url": "https://api.clousd.com/mcp", "headers": { "Authorization": "Bearer cl_live_..." } }
  }
}
```

Local: `pip install clousd-mcp`, then `{"command": "clousd-mcp", "env": {"CLOUSD_API_KEY": "cl_live_..."}}`.

Tools: `account`, `options`, `devices`, `device_create`, `device_power`, `device_erase`, `device_network`, `proxies`,
`observe`, `act`, `apps`, `library`, `upload_file`, `adb`, `shell`, `run` ([mcp/](mcp)).

Coding agents learn the workflow from the skill:

```bash
npx skills add https://github.com/Clousd-Android/clousd-sdk --skill clousd
```

### Python

```bash
pip install clousd
export CLOUSD_API_KEY=cl_live_...
```

```python
from clousd import Clousd

c = Clousd()
phone = c.create_device(android="14", network={"type": "residential", "country": "US"}, label="Shop US")
print(phone.name, phone.network())                # running, with its exit: country, city, ip

phone.open_app("com.android.chrome")              # step by step
phone.tap_text("Search")
phone.type("weather in Berlin")
phone.key("enter")
phone.wait_text("Berlin", timeout=30)
```

More in [python/](python).

### Plain HTTPS

```bash
curl -H "Authorization: Bearer cl_live_..." https://api.clousd.com/v1/devices
curl -H "Authorization: Bearer cl_live_..." -H "Content-Type: application/json" \
     -d '{"task":"Open Settings and tell me the Android version","device":"dev_04f2"}' https://api.clousd.com/v1/runs
curl -N -H "Authorization: Bearer cl_live_..." https://api.clousd.com/v1/runs/r_8f2c/events      # live steps (SSE)
curl -H "Authorization: Bearer cl_live_..." "https://api.clousd.com/v1/devices/dev_04f2/observe?w=540"
```

## API in one table

| Route | Purpose |
|---|---|
| `POST /runs` | a task in plain words on `device` or `devices[]` (up to 32): `{task, device, credentials:[{package,name}], options:{output_schema, mode, max_steps, timeout}}`; `Idempotency-Key` header |
| `GET /runs`, `GET /runs/{id}` | runs of the key; status, answer, structured_output, the card it waits on |
| `GET /runs/{id}/events` | live events (Server-Sent Events): status, step, plan, card, answer, end |
| `GET /runs/{id}/trajectory`, `/steps/{n}.jpg` | every step with its screen |
| `POST /runs/{id}/answer`, `/message`, `/cancel` | answer a question or permission, talk to the running agent, stop it |
| `GET`/`POST /schedules`, `POST /schedules/{id}/toggle`, `/delete` | tasks at a time on days of the week |
| `GET`/`POST /credentials`, `POST /credentials/{id}/fields`, `DELETE …` | saved logins; values are never returned |
| `GET`/`POST /webhooks`, `…/{id}/rotate`, `/toggle`, `/test`, `GET …/deliveries` | events to your server, signed with your secret |
| `GET /android`, `GET /devices`, `GET /devices/{name}`, `POST /devices {android}`, `start`/`stop`/`restart`/`reset` | phones of the key and their lifecycle; a phone is created by Android version; `reset` wipes apps and data |
| `DELETE /devices/{name}` (`?forever=1`), `GET /trash`, `POST /trash/{name}/restore` | delete moves the phone to Trash for 14 days (stopped, not billed, restorable); `forever=1` wipes it at once |
| `GET /devices/{name}/observe`, `POST /devices/{name}/act`, `/screenshot`, `/screenrecord` | the screen, step by step |
| `GET`/`POST /devices/{name}/network`, `GET`/`POST /proxies` | the phone's network exit |
| `GET`/`POST`/`DELETE /devices/{name}/adb` | ADB over a relay: one-time code, IP allow-list, expiry |
| `GET /balance` | plan, phones, money left and warnings to show the user |

Keys have a scope (`read` or `read & write`) and an explicit list of phones; keys travel only in the `Authorization`
header. Limits: 120 requests a minute per key and device, 600 a minute per key across devices, 60 a minute for
everything else; `429` comes with `Retry-After`. Errors are JSON: `{"error": "short_code", "message": "what happened"}`.
Full description: [`openapi.yaml`](openapi.yaml); reference: [clousd.com/docs/reference](https://clousd.com/docs/reference/).

## What is in this repository

| Part | What it is |
|---|---|
| [`openapi.yaml`](openapi.yaml) | OpenAPI 3.1 description of the public API v1 (`https://api.clousd.com/v1`) |
| [`python/`](python) | `clousd`: Python client (runs, schedules, logins, webhooks, devices, observe/act, reset), `clousd.agent` (a step-by-step loop on your own model), `clousd.bench`, the `clousd` CLI |
| [`mcp/`](mcp) | `clousd-mcp`: the MCP server, local or hosted |
| [`skills/clousd`](skills/clousd/SKILL.md) | skill for coding agents: how to work with Clousd phones |
| [`docs/agent-loop.md`](docs/agent-loop.md) | driving a phone yourself: the observe → act → verify loop |
| [`server.json`](server.json), [`smithery.yaml`](smithery.yaml) | registry metadata |

## Building from this repository

```bash
pip install -e python
pip install -e mcp
python -m unittest discover -s python/tests     # offline: a fake server and a scripted model, no key needed
```

## Links

- Phones for AI agents: https://clousd.com/agents/
- Docs: https://clousd.com/docs/ · API reference: https://clousd.com/docs/reference/
- Pricing: https://clousd.com/pricing/
- Packages: https://pypi.org/project/clousd/ · https://pypi.org/project/clousd-mcp/
- MCP registry entry: `io.github.Clousd-Android/clousd-mcp` · hosted endpoint: `https://api.clousd.com/mcp`

## License

MIT. See [LICENSE](LICENSE).
