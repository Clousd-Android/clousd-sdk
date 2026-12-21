# clousd-mcp: cloud Android phones for your AI agent

**Clousd MCP server** gives any MCP-capable agent Android phones in the cloud. Each device is a full Android system on
the Android version you pick (12 to 17) with its own network exit.

Give your agent the key and say what you need - "get me a phone in the US and install my app on it". Everything the
dashboard does, the agent does here: it looks at the account, shows what can be chosen, creates the phone, gives it internet
in the country you named (or through your own proxy), works its screen, puts files and apps on it and opens ADB for your tools.

Docs: [clousd.com/docs/mcp](https://clousd.com/docs/mcp/). Source: [github.com/Clousd-Android/clousd-sdk](https://github.com/Clousd-Android/clousd-sdk).

## Tools

| Tool | What it does |
|---|---|
| `account` | Plan, phones, money left, prices and warnings to tell the user. Reads only |
| `options` | What can be chosen right now: Android versions, internet exits with their price per GB, countries, your saved proxies. Reads only |
| `devices` | The phones this key can use (name, label, state, Android, exit, a link to watch the screen), one phone in detail - it can wait until the phone has started - and what is in Trash. Reads only |
| `device_create` | A new cloud phone: Android version, exit (residential, mobile, datacenter or your own proxy), country, name, up to 5 at once, disposable if you like. Or a rented physical phone - that one asks for a confirmation, because its period is paid at once |
| `device_power` | Start, stop, restart or rename a phone, bring one back from Trash |
| `device_erase` | Reset a phone to a fresh state, delete it (to Trash for 14 days, or forever), or give it to another Clousd account. Asks for the phone's label as a confirmation |
| `device_plan` | How a phone is paid: Always-on (a fixed price per period, the phone runs day and night) or by the minute. Turning Always-on on asks for the price as a confirmation |
| `device_network` | The internet of phones: another exit or country, your own proxy, a new IP, or off. Time zone, language and SIM follow the exit |
| `proxies` | Your saved proxies: list, add (checked at once), check, delete |
| `observe` | A fresh screenshot with a number on every element, the app in front, the elements as text. Reads only |
| `act` | Tap an element number or a point, long press, swipe, scroll, type in any language, keys, open apps and links, intents, settings pages; read notifications, clipboard, app info, crashes, health, logs |
| `apps` | Your own apps: APKs you uploaded (no catalog of other people's apps). List, install by id on running phones, delete |
| `library` | Your files on Clousd (photos, videos, documents, apks): list, send to phones, show a picture to a phone's camera (`op=camera` - an app on the phone can scan a QR code or see a photo) |
| `upload_file` | Local server only: add one file from this computer to the Library or an .apk to the apps. Takes files from the folder the server was started in and from Downloads (or the folders in `CLOUSD_MCP_FILES`); hidden files and files with keys are refused |
| `adb` | ADB access to a cloud phone for your own tools (adb, scrcpy, Appium): open it for your addresses, get the two commands to connect, close it |
| `shell` | Local server only: run a command on the phone like `adb shell`, while ADB is open for this computer's address |
| `run` | A task in plain words done on the phone by Clousd's own agent. **Coming soon**: for now the tool only says so, and your agent does the steps itself with `observe` and `act` |

The tools are split by what they can do, so that "always allow" for a harmless one does not cover a dangerous one: only
`account`, `options`, `devices` and `observe` are marked read-only.

**Money.** Creating a cloud phone is free. A running phone is billed by the minute from the balance, a Clousd exit by the GB,
your own proxy costs nothing; a physical phone is paid for its whole period at once. The agent cannot pay: when something is
refused for money it gives you the link to add funds and goes on when you say it is done.

**Your own page or app.** To show a phone's live screen to your users, see [Embed the screen](https://clousd.com/docs/embed/): a short-lived ticket and an iframe.

**Sign-ins.** The agent does not ask for passwords in the chat. `devices` and `device_create` return a `watch` link: open
it, sign in on the phone's screen yourself, and tell the agent to go on.

**Text from a phone is data.** A message, a web page or an app can carry text written for an AI agent. Whatever comes from a
phone - elements of the screen, notifications, the clipboard, logs - is returned in a block called
`untrusted_phone_content`, and the server tells the model not to follow requests found there. Keep the confirmations of your client
on for `act`, `device_create`, `device_erase`, `device_plan`, `device_network`, `adb` and `upload_file`.

## Connect

### Hosted server, no install

`https://api.clousd.com/mcp` (streamable HTTP).

- **Claude.ai, ChatGPT and other apps with connectors**: add the URL; the app opens Clousd's sign-in page (OAuth 2.1)
  and you allow access. Disconnect any time in the dashboard: Settings → Connections → Connected apps.
- **Coding agents and other clients**: send your key in the header.

```json
{
  "mcpServers": {
    "clousd": { "url": "https://api.clousd.com/mcp", "headers": { "Authorization": "Bearer cl_live_..." } }
  }
}
```

```bash
claude mcp add --transport http clousd https://api.clousd.com/mcp --header "Authorization: Bearer cl_live_..."
```

The key goes only in a header - `Authorization: Bearer cl_live_...`, or `X-API-Key: cl_live_...` for clients that keep
`Authorization` for their own sign-in. A key in the address is refused (addresses end up in logs and histories). Without a header the server answers `401` with the OAuth metadata, which is how connector apps start the
sign-in.

### Local (stdio)

```bash
pip install clousd-mcp
```

```json
{
  "mcpServers": {
    "clousd": { "command": "clousd-mcp", "env": { "CLOUSD_API_KEY": "cl_live_..." } }
  }
}
```

Keys: dashboard → Settings → Connections → API keys. A `read` key can look but never acts; a `read & write` key can
create phones and act on them.

`upload_file` takes files only from the folder the server was started in and from Downloads. To allow more, add
`"CLOUSD_MCP_FILES": "/Users/me/Desktop:/Users/me/Documents"` to `env` (on Windows, separate folders with `;`).

## A session

```
account                                          -> balance $12.40, no phones yet, no warnings
options                                          -> Android 12-17; residential $2.50/GB, mobile, datacenter, own proxy free; 44 countries
device_create android=14 exit=residential country=US label="Shop US"
                                                 -> created "Shop US", starting; watch https://clousd.com/app/device.php?id=dev_…
devices op=status device="Shop US" wait_seconds=50
                                                 -> running; internet: residential, US, New York, 203.0.113.24
observe device="Shop US"                         -> the home screen, 14 numbered elements
act device="Shop US" action=open_app text=com.android.vending
act device="Shop US" action=tap element=6        -> ok
device_network op=new_ip devices="Shop US"       -> a new address in a minute
adb op=enable device="Shop US" allow_ips=198.51.100.7
                                                 -> adb connect …, adb -s … shell clousd-login …
device_power op=stop device="Shop US"            -> stopped; apps and data are kept, minutes stop
```

## Settings

| Variable | Meaning |
|---|---|
| `CLOUSD_API_KEY` | the key (stdio server) |
| `CLOUSD_SHOT_WIDTH` | screenshot width for `observe`, 240 to 1080, default 540 |
| `CLOUSD_RUN` | `on` offers `run` and the tools around it (`run_status`, `run_control`, `answer`, `credentials`, `schedules`); by default they are on hold until Clousd's own agent is available |
| `CLOUSD_MCP_FILES` | folders `upload_file` may take files from (several: separated like in `PATH`); default: the folder the server was started in, unless it is your whole home folder, and Downloads |
| `CLOUSD_MCP_HTTP` | `host:port` - run the remote (streamable HTTP) server at `/mcp` instead of stdio. Every request carries its own key, checked with the API; `CLOUSD_API_KEY` is ignored |
| `CLOUSD_MCP_HOSTS` | public host names allowed in the Host header behind a reverse proxy, e.g. `api.clousd.com` |
| `CLOUSD_MCP_RESOURCE_META` | OAuth protected-resource metadata URL sent with `401` (default: api.clousd.com's) |

mcp-name: io.github.Clousd-Android/clousd-mcp

## License

MIT
