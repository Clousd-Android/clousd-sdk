# clousd

Python client for [CLOUSD](https://clousd.com/agents/): Android phones in the cloud on the Android version you pick,
for scripts and AI agents. Create a phone in the country you need, give it internet, drive its screen, install apps, open ADB.

```bash
pip install clousd
export CLOUSD_API_KEY=cl_live_...        # dashboard: Settings → Connections → API keys
```

## From a key to a working phone

```python
from clousd import Clousd

c = Clousd()                                             # key from CLOUSD_API_KEY
print(c.balance()["balance"], c.android_versions(), c.network_options()["types"])

phone = c.create_device(android="14", network={"type": "residential", "country": "US"}, label="Shop US")
print(phone.name, phone.state, phone.network())          # running  {'type': 'residential', 'country': 'US', 'ip': ...}

o = phone.observe()                                      # screenshot + every element of the screen
phone.open_app("com.android.vending")
phone.tap_text("Search")
phone.type("maps")

phone.set_network("byo", url="socks5://user:pass@host:1080")   # your own proxy; or ("mobile", country="DE")
phone.rotate_ip()                                        # a new address on the same exit
adb = phone.adb_enable(["203.0.113.7"])                  # your public IP → adb["connect"], adb["login"]
phone.stop()                                             # apps and data are kept, minutes stop
```

Creating a cloud phone is free; a running phone is billed by the minute from the balance, a Clousd exit by the GB, your
own proxy costs nothing. `ClousdError` with status 402 means the balance is not enough: `c.balance()["top_up"]` is the link.

## Give a phone a task

Tasks in plain words are done by Clousd's own agent. **It is coming soon**: until then `c.run(...)` is refused or fails,
and you drive the screen yourself (above), or with your own model and the bundled `clousd.agent.Agent` (below).

```python
from clousd import Clousd

c = Clousd()                                             # key from CLOUSD_API_KEY

run = c.run("Open Settings and tell me the Android version", device="dev_04f2", wait=True)
print(run.status, run.answer)                            # completed  Android 15

# the same task on several phones at once (up to 32): one run per phone under one parent
run = c.run("Open the Example Shop app and tell me what the first screen shows", devices=["dev_01", "dev_02"], wait=True)
for r in run.children:
    print(r.device, r.status, r.answer)

# a saved login is typed on the phone without you or the model seeing it (add logins in the dashboard or below)
login = c.credentials("com.example.shop")[0]
run = c.run("Sign in and tell me how many orders are on the Orders page", device="dev_01", credentials=[login],
            output_schema={"type": "object", "properties": {"orders": {"type": "integer"}}}, wait=True)
print(run.structured_output)                             # {"orders": 3}
```

Follow a run live and answer it when it asks:

```python
run = c.run("Book the earliest table for two tonight", device="dev_01", mode="ask")
for ev in run.events():                                  # status | step | plan | card | answer | message | end
    if ev["event"] == "step":
        print(ev["data"]["n"], ev["data"]["tool"], ev["data"]["result"])
    if ev["event"] == "card":                            # a question, or permission for a risky step: a person decides
        card = ev["data"]
        print(card.get("question") or card.get("action"))
        if card.get("kind") == "question":
            run.reply(input("Your answer: "))
        else:
            run.reply(allow=input("Allow this step? y/N ").strip().lower() == "y")
print(run.refresh().answer)
for s in run.trajectory():                               # every step: what it did and what happened
    print(s["n"], s["tool"], s["result"])
```

Repeat a task on a schedule, and get a webhook when it ends:

```python
c.add_schedule("Open the Orders page and report new orders", devices=["dev_01"], at="09:00", days=[1, 2, 3, 4, 5],
               tz="Europe/Berlin")
hook = c.add_webhook("https://example.com/clousd", events=["run.completed", "run.failed"])
print(hook["secret"])                                    # shown once: verify X-Clousd-Signature with it
```

| Tasks | Logins | Schedules and webhooks |
|---|---|---|
| `c.run(task, device=… / devices=[…], credentials, output_schema, mode, max_steps, timeout, wait)` | `c.credentials(package)` | `c.schedules()`, `c.add_schedule(...)` |
| `run.wait()`, `run.events()`, `run.trajectory()`, `run.step_image(n)` | `c.add_credential(package, name, fields)` | `c.toggle_schedule(id)`, `c.delete_schedule(id)` |
| `run.reply(answer / allow=)`, `run.message(text)`, `run.cancel()` | `c.set_credential_field(id, type, value)` | `c.webhooks()`, `c.add_webhook(url, events)` |
| `c.runs(status=, device=)`, `c.get_run(id)`, `device.run(task)` | `c.delete_credential(id)` | `c.test_webhook(id)`, `c.webhook_deliveries(id)` |

## Drive the screen yourself

```python
phone = c.device("dev_04f2")

phone.reset()                                  # fresh phone: apps and data wiped

phone.open_app("com.android.chrome")
phone.tap_text("Search")
phone.type("weather in Berlin")
phone.key("enter")
phone.wait_text("Berlin", timeout=30)

obs = phone.observe(width=540)                 # screenshot + UI tree + seq
phone.act("tap", seq=obs["seq"], x=540, y=1200, settle=True)
```

| Look | Act | State |
|---|---|---|
| `screenshot(width=None)`, `observe(width, ui)` | `tap(x, y)`, `swipe(...)`, `scroll("down")`, `long_press(...)` | `start()`, `stop()`, `restart()` |
| `screen_text()`, `find_text(text)`, `size()` | `type(text)`, `key("back")`, `tap_text(text)`, `wait_text(text)` | `reset()` (any state) |
| | | `delete()` → Trash 14 days, `delete(forever=True)` |
| | | `c.trash()`, `c.restore(device)` |
| `installed()`, `notifications()`, `clipboard_get()` | `open_app(pkg)`, `close_app(pkg)`, `open_url(url)`, `intent(...)`, `settings("wifi")` | `c.job(id).wait()` |
| `app_info(pkg)`, `crashes(pkg)`, `health()`, `screenrecord(seconds)` | `act(op, settle, seq, ...)`, `clipboard_set(text)` | |
| `c.devices()`, `c.find("Phone #3")`, `c.balance()` | `device.rename(...)`, `c.create_device(...)` | `device.network()`, `c.proxies()`, `c.bind_proxy(id, phones)` |
| `c.android_versions()`, `c.network_options()` | `device.set_network(...)`, `device.rotate_ip()` | `device.adb_enable(ips)`, `adb_status()`, `adb_disable()` |
| `device.always_on()`, `always_on(True / False)` | `device.transfer("email")` | every device has `data["url"]` - its page in the dashboard |
| `device.stream_ticket(control=False)` → `embed_url` | the live screen in your own page: [docs/embed](https://clousd.com/docs/embed/) | |
| `device.logs(lines)` | `device.shell(...)`, `device.push(...)` (ADB open for your IP) | `c.add_proxy(...)`, `c.check_proxy(id)` |

A device has a `kind`: `"cloud"` or `"physical"`. Where the account has physical phones,
`c.create_device(kind="physical", country="US")` rents one for a period from the balance. A physical phone stays on
(no `stop()` or ADB); `reset()` erases everything on it and keeps the rental, and `delete()` returns it and erases
everything on it.

Coordinates are device pixels (`size()` gives the screen). Long device operations return a `Job`; they wait by default,
pass `wait=False` to poll yourself. Errors raise `ClousdError` with the HTTP status, a short code and a message. The API
allows 60 requests a minute per key; the client waits and retries on 429. After a dropped connection a request is sent
again only when that cannot do the work twice (tasks carry an idempotency key of their own).

## Show a picture to the phone's camera

```python
pic = c.upload_media("qr.png")                 # once, into your Library
c.camera_picture("Phone #1", pic["id"])        # the camera of the phone now sees the picture (mode="scan" | "fit" | "fill")
c.camera_picture("Phone #1", off=True)         # back to the usual scene
```

An app on the phone that opens the camera - a QR scanner, a photo picker - gets this picture.

## Your own model, step by step

`clousd.agent` runs the loop "look at the screen, decide, act, check" on your machine with any OpenAI-compatible chat
model (llama.cpp, vLLM, Ollama, a hosted API): each step the model gets the screenshot with a number on every element
and calls one tool.

```python
from clousd import Clousd
from clousd.agent import Agent, Model

phone = Clousd().device("dev_04f2")
res = Agent(phone, Model("http://127.0.0.1:8080/v1"), trace_path="run.jsonl").run("Open Settings and tell me the Android version")
print(res.status, res.answer)
```

## Retries

Reads (screenshots, the screen tree, lists) are retried by the client after a dropped connection or a busy answer (429),
for up to `retry_wait` seconds in total (60 by default: `Clousd(retry_wait=180)` waits longer). Actions on the phone
(tap, type, swipe, start, new IP) are sent once: if the connection drops after the request left, the client raises
instead of risking a second tap. Retry an action yourself only when a repeat is harmless, or pass an idempotency key
where the method takes one.

## Command line

```bash
clousd devices
clousd run "Open Settings and tell me the Android version" --device dev_04f2        # Clousd's agent, steps live
clousd run "Open the app and report the first screen" --device dev_01 --device dev_02
clousd runs --status failed
clousd agent "Turn on Dark theme" --device dev_04f2 --model-url http://127.0.0.1:8080/v1   # your own model
clousd bench --device dev_04f2 --model-url http://127.0.0.1:8080/v1      # 12 everyday tasks with automatic checks
clousd explore com.android.settings --device dev_04f2                   # map of the app's screens
```

[`clousd-mcp`](../mcp) exposes the same as MCP tools for any MCP-capable agent. MIT license.
