# WhatsApp gateway

The part of Upgrade that links an agent to a WhatsApp account by QR code. The
backend starts it when someone deploys an agent to WhatsApp, and stops it when
the backend stops. Nothing has to be installed or configured: the desktop app
ships it together with the Node.js it runs on.

It links the account the way WhatsApp Web does, with the
[Baileys](https://github.com/WhiskeySockets/Baileys) library (MIT licence).
This is not the official WhatsApp Business API. WhatsApp does not endorse
clients like this one and can restrict a number that uses them, above all a
number that sends bulk or unsolicited messages. Use a number you can afford to
lose, and answer people who wrote first.

## What it does

- Shows a QR code, and keeps the login on disk once the phone has scanned it
  (`DATA_DIR/whatsapp/<instance>/auth`), so the link survives a restart.
- Passes each direct text message to the backend, and sends the agent's answer
  back. Group messages, status updates and channel posts are ignored.
- Reconnects by itself after a dropped connection. Being unlinked from the
  phone deletes the saved login.

## How the backend talks to it

It answers the same requests as [Evolution API](https://github.com/EvolutionAPI/evolution-api),
so the backend talks to either one. With `EVOLUTION_API_URL` set, the backend
uses that server; without it, it starts this gateway.

| Request | What it does |
|---|---|
| `POST /instance/create` `{instanceName}` | Makes an instance |
| `POST /webhook/set/<instance>` `{webhook: {url, enabled, headers}}` | Where its events go |
| `GET /instance/connect/<instance>` | Starts linking, answers with the QR code |
| `GET /instance/connectionState/<instance>` | `open`, `connecting` or `close` |
| `POST /message/sendText/<instance>` `{number, text}` | Sends a message |
| `DELETE /instance/logout/<instance>` | Unlinks the phone |
| `DELETE /instance/delete/<instance>` | Unlinks and forgets the instance |
| `GET /health` | Whether it is up |

It listens on `127.0.0.1` only, on a port it picks, and every request but
`/health` needs the `apikey` header. The backend makes a new key each time it
starts the gateway, and the gateway proves itself to the backend's webhook with
a token of its own.

## Running it by hand

```bash
npm ci --omit=dev
BRIDGE_API_KEY=some-long-key BRIDGE_DATA_DIR=./data node bridge.mjs
```

It prints `{"listening": <port>}` once it is up. `BRIDGE_PORT` fixes the port,
`BRIDGE_LOG_LEVEL` (default `warn`) sets how much the WhatsApp library logs, and
`HTTPS_PROXY` is honoured.

## Tests

```bash
npm test
```

They run against a stand-in for WhatsApp, so they need no phone and no network.
