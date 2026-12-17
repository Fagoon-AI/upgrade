// Upgrade's built-in WhatsApp gateway.
//
// Links a WhatsApp account by QR code (as WhatsApp Web does) and relays its
// messages to the Upgrade backend. It speaks the part of Evolution API's HTTP
// interface that the backend uses, so the backend talks to either one:
//
//   POST   /instance/create               {instanceName}
//   POST   /webhook/set/<instance>        {webhook: {url, enabled, headers}}
//   GET    /instance/connect/<instance>   -> {code, base64} (the QR) or {instance: {state: "open"}}
//   GET    /instance/connectionState/<instance>
//   DELETE /instance/logout/<instance>    unlink the phone
//   DELETE /instance/delete/<instance>    forget the instance
//   POST   /message/sendText/<instance>   {number, text}
//   GET    /health
//
// and posts these events to the instance's webhook:
//
//   {event: "qrcode.updated",    instance, data: {qrcode: {code, base64}}}
//   {event: "connection.update", instance, data: {state: "connecting"|"open"|"close", statusReason}, sender}
//   {event: "messages.upsert",   instance, data: {key, pushName, message, messageType}, sender}
//
// It listens on 127.0.0.1 only, and every request but /health needs the
// `apikey` header. Run by the backend (src/services/deployment/whatsapp_bridge.py).

import crypto from 'node:crypto'
import fs from 'node:fs/promises'
import http from 'node:http'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const QR_WAIT_MS = 20_000
const WEBHOOK_TIMEOUT_MS = 10_000
const MAX_BODY = 1_000_000
const NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/

// Why a connection ended, as far as the bridge cares.
export const Close = Object.freeze({
	LOGGED_OUT: 'logged_out', // unlinked from the phone: the saved login is useless
	RESTART: 'restart', // WhatsApp asks for a new connection (normal right after the QR is scanned)
	REPLACED: 'replaced', // the same login was opened somewhere else
	QR_EXPIRED: 'qr_expired', // nobody scanned the code in time
	LOST: 'lost' // the network dropped; try again
})

export function createBridge({ dataDir, apiKey, openSocket, qrImage, post = postJson, log = console, retryMs = 2_000 }) {
	const instances = new Map()

	const dirOf = name => path.join(dataDir, name)
	const authDirOf = name => path.join(dirOf(name), 'auth')

	async function save(inst) {
		await fs.mkdir(dirOf(inst.name), { recursive: true })
		await fs.writeFile(path.join(dirOf(inst.name), 'instance.json'), JSON.stringify({ webhook: inst.webhook }, null, 2))
	}

	async function ensure(name) {
		let inst = instances.get(name)
		if (!inst) {
			inst = { name, state: 'close', qr: null, webhook: null, socket: null, owner: null, attempt: 0, timer: null, waiters: [], wanted: false, epoch: 0 }
			try {
				inst.webhook = JSON.parse(await fs.readFile(path.join(dirOf(name), 'instance.json'), 'utf8')).webhook ?? null
			} catch {}
			instances.set(name, inst)
		}
		return inst
	}

	function notify(inst, event, data) {
		if (!inst.webhook?.url || inst.webhook.enabled === false) return
		const body = { event, instance: inst.name, data, sender: inst.owner ?? undefined, date_time: new Date().toISOString() }
		post(inst.webhook.url, body, inst.webhook.headers ?? {}).catch(e => log.warn(`[${inst.name}] webhook ${event} failed: ${e?.message ?? e}`))
	}

	function settle(inst) {
		for (const done of inst.waiters.splice(0)) done()
	}

	function setState(inst, state, statusReason) {
		inst.state = state
		if (state !== 'connecting') inst.qr = null
		notify(inst, 'connection.update', { instance: inst.name, state, statusReason })
		settle(inst)
	}

	async function start(inst) {
		clearTimeout(inst.timer)
		inst.wanted = true
		const epoch = ++inst.epoch // events from an earlier socket are ignored
		const live = () => inst.epoch === epoch
		if (inst.state !== 'connecting') {
			inst.state = 'connecting'
			notify(inst, 'connection.update', { instance: inst.name, state: 'connecting' })
		}
		try {
			inst.socket = await openSocket({
				authDir: authDirOf(inst.name),
				onQr: async code => {
					if (!live()) return
					inst.qr = { code, base64: await qrImage(code) }
					if (!live()) return
					notify(inst, 'qrcode.updated', { qrcode: { instance: inst.name, pairingCode: null, ...inst.qr } })
					settle(inst)
				},
				onOpen: user => {
					if (!live()) return
					// "919876543210:7@s.whatsapp.net" names one device; the account is without the ":7".
					inst.owner = user?.id ? String(user.id).replace(/:\d+@/, '@') : null
					inst.attempt = 0
					setState(inst, 'open', 200)
				},
				onClose: (reason, code) => live() && closed(inst, reason, code),
				onMessage: message => live() && notify(inst, 'messages.upsert', message)
			})
		} catch (e) {
			log.error(`[${inst.name}] could not start: ${e?.message ?? e}`)
			// Keep trying for an account that is linked; give up on one that never was.
			if (live()) closed(inst, (await linked(inst.name)) ? Close.LOST : Close.QR_EXPIRED, 0)
		}
	}

	async function closed(inst, reason, code) {
		inst.socket = null
		inst.qr = null
		if (reason === Close.LOGGED_OUT) {
			inst.wanted = false
			inst.owner = null
			await fs.rm(authDirOf(inst.name), { recursive: true, force: true })
			return setState(inst, 'close', code || 401)
		}
		if (reason === Close.REPLACED || reason === Close.QR_EXPIRED) {
			inst.wanted = false
			return setState(inst, 'close', code)
		}
		if (!inst.wanted) return setState(inst, 'close', code)
		// A restart is immediate; a lost connection backs off, up to a minute.
		const wait = reason === Close.RESTART ? 0 : Math.min(retryMs * 2 ** inst.attempt++, 60_000)
		inst.state = 'connecting'
		inst.timer = setTimeout(() => start(inst), wait)
	}

	/** Stop following the instance's socket and hand it back to be closed. */
	function detach(inst) {
		inst.wanted = false
		inst.epoch++
		clearTimeout(inst.timer)
		const socket = inst.socket
		inst.socket = null
		return socket
	}

	async function stop(inst) {
		await detach(inst)?.close().catch(() => {})
	}

	async function linked(name) {
		try {
			return Boolean(JSON.parse(await fs.readFile(path.join(authDirOf(name), 'creds.json'), 'utf8')).me)
		} catch {
			return false
		}
	}

	// -- the HTTP interface ----------------------------------------------------

	const routes = [
		['GET', /^\/health$/, async () => ({ ok: true, instances: instances.size })],

		['POST', /^\/instance\/create$/, async (_, body) => {
			const name = String(body.instanceName ?? '')
			if (!NAME.test(name)) throw httpError(400, 'instanceName is missing or not a valid name')
			const inst = await ensure(name)
			await save(inst)
			return { instance: { instanceName: name, status: inst.state } }
		}],

		['POST', /^\/webhook\/set\/([^/]+)$/, async ([name], body) => {
			const inst = await known(name)
			const hook = body.webhook ?? body
			if (typeof hook.url !== 'string' || !/^https?:\/\//.test(hook.url)) throw httpError(400, 'webhook.url must be an http(s) address')
			inst.webhook = { url: hook.url, enabled: hook.enabled !== false, headers: webhookHeaders(hook.headers) }
			await save(inst)
			return { webhook: inst.webhook }
		}],

		['GET', /^\/instance\/connect\/([^/]+)$/, async ([name]) => {
			const inst = await known(name)
			if (inst.state === 'open') return { instance: { instanceName: name, state: 'open' } }
			if (!inst.wanted) await start(inst)
			if (!inst.qr && inst.state !== 'open') {
				await new Promise(resolve => {
					const timer = setTimeout(resolve, QR_WAIT_MS)
					inst.waiters.push(() => (clearTimeout(timer), resolve()))
				})
			}
			if (inst.state === 'open') return { instance: { instanceName: name, state: 'open' } }
			if (inst.qr) return { pairingCode: null, ...inst.qr }
			throw httpError(504, 'WhatsApp did not send a QR code. Check the internet connection and try again.')
		}],

		['GET', /^\/instance\/connectionState\/([^/]+)$/, async ([name]) => {
			const inst = await known(name)
			return { instance: { instanceName: name, state: inst.state } }
		}],

		['DELETE', /^\/instance\/logout\/([^/]+)$/, async ([name]) => {
			const inst = await known(name)
			const socket = detach(inst)
			await socket?.logout().catch(() => {}) // tells WhatsApp to remove the linked device
			await socket?.close().catch(() => {})
			await fs.rm(authDirOf(name), { recursive: true, force: true })
			inst.owner = null
			setState(inst, 'close', 401)
			return { status: 'SUCCESS', error: false, response: { message: 'Instance logged out' } }
		}],

		['DELETE', /^\/instance\/delete\/([^/]+)$/, async ([name]) => {
			const inst = await known(name)
			await stop(inst)
			instances.delete(name)
			await fs.rm(dirOf(name), { recursive: true, force: true })
			return { status: 'SUCCESS', error: false, response: { message: 'Instance deleted' } }
		}],

		['POST', /^\/message\/sendText\/([^/]+)$/, async ([name], body) => {
			const inst = await known(name)
			const jid = toJid(body.number)
			const text = typeof body.text === 'string' ? body.text : ''
			if (!jid || !text) throw httpError(400, 'number and text are required')
			if (inst.state !== 'open' || !inst.socket) throw httpError(409, 'This WhatsApp account is not connected.')
			const sent = await inst.socket.send(jid, text)
			return { key: sent?.key ?? { remoteJid: jid, fromMe: true }, status: 'PENDING' }
		}]
	]

	async function known(name) {
		if (!NAME.test(name)) throw httpError(400, 'not a valid instance name')
		if (!instances.has(name)) {
			try {
				await fs.access(dirOf(name))
			} catch {
				throw httpError(404, `The "${name}" instance does not exist`)
			}
		}
		return ensure(name)
	}

	const wanted = Buffer.from(String(apiKey))
	function authorised(req) {
		const given = Buffer.from(String(req.headers.apikey ?? ''))
		return given.length === wanted.length && crypto.timingSafeEqual(given, wanted)
	}

	const server = http.createServer(async (req, res) => {
		const reply = (status, body) => {
			res.writeHead(status, { 'content-type': 'application/json' })
			res.end(JSON.stringify(body))
		}
		try {
			const url = new URL(req.url, 'http://bridge')
			const pathname = decodeURIComponent(url.pathname)
			if (pathname !== '/health' && !authorised(req)) return reply(401, { status: 401, error: 'Unauthorized' })
			for (const [method, pattern, handle] of routes) {
				const match = req.method === method && pattern.exec(pathname)
				if (match) return reply(200, await handle(match.slice(1), await readJson(req)))
			}
			reply(404, { status: 404, error: 'Not Found' })
		} catch (e) {
			if (!e.status) log.error(`${req.method} ${req.url}: ${e?.stack ?? e}`)
			reply(e.status ?? 500, { status: e.status ?? 500, error: e.message ?? 'Internal error' })
		}
	})

	return {
		instances,
		server,
		/** Listen on 127.0.0.1 and reconnect every account that was linked before. */
		async listen(port = 0) {
			await fs.mkdir(dataDir, { recursive: true })
			await new Promise((resolve, reject) => server.once('error', reject).listen(port, '127.0.0.1', resolve))
			for (const entry of await fs.readdir(dataDir, { withFileTypes: true })) {
				if (entry.isDirectory() && NAME.test(entry.name) && (await linked(entry.name))) {
					start(await ensure(entry.name))
				}
			}
			return server.address().port
		},
		async close() {
			for (const inst of instances.values()) {
				await stop(inst)
				settle(inst)
			}
			await new Promise(resolve => {
				server.close(resolve)
				server.closeAllConnections() // kept-alive connections would hold close() open
			})
		}
	}
}

function httpError(status, message) {
	return Object.assign(new Error(message), { status })
}

async function readJson(req) {
	if (req.method === 'GET' || req.method === 'DELETE') return {}
	let size = 0
	const chunks = []
	for await (const chunk of req) {
		size += chunk.length
		if (size > MAX_BODY) throw httpError(413, 'Request body too large')
		chunks.push(chunk)
	}
	if (!chunks.length) return {}
	try {
		const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
		return body && typeof body === 'object' ? body : {}
	} catch {
		throw httpError(400, 'The request body is not JSON')
	}
}

/** "919876543210", "+91 98765 43210" or a full JID -> a JID to send to. */
export function toJid(number) {
	const value = String(number ?? '').trim()
	if (/^[\w.:-]+@(s\.whatsapp\.net|lid|g\.us)$/.test(value)) return value
	const digits = value.replace(/[^\d]/g, '')
	return digits.length >= 7 ? `${digits}@s.whatsapp.net` : null
}

/** Extra headers to send with every webhook call, e.g. the token that proves it is us. */
function webhookHeaders(given) {
	if (given == null) return {}
	if (typeof given !== 'object' || Array.isArray(given)) throw httpError(400, 'webhook.headers must be an object')
	const entries = Object.entries(given)
	if (entries.length > 10) throw httpError(400, 'webhook.headers has too many entries')
	const headers = {}
	for (const [name, value] of entries) {
		if (!/^[A-Za-z0-9-]{1,64}$/.test(name) || typeof value !== 'string' || value.length > 1000 || /[\r\n]/.test(value)) {
			throw httpError(400, `webhook.headers.${String(name).slice(0, 64)} is not a usable header`)
		}
		headers[name.toLowerCase()] = value
	}
	return headers
}

async function postJson(url, body, headers = {}) {
	const response = await fetch(url, {
		method: 'POST',
		headers: { ...headers, 'content-type': 'application/json' },
		body: JSON.stringify(body),
		signal: AbortSignal.timeout(WEBHOOK_TIMEOUT_MS)
	})
	if (!response.ok) throw new Error(`HTTP ${response.status}`)
}

// -- the WhatsApp side (Baileys) ------------------------------------------------

/** The text a person sent, from the many shapes a WhatsApp message has. */
export function textOf(message) {
	let m = message
	for (let i = 0; m && i < 4; i++) {
		const inner = m.ephemeralMessage?.message ?? m.viewOnceMessage?.message ?? m.viewOnceMessageV2?.message ?? m.documentWithCaptionMessage?.message
		if (!inner) break
		m = inner
	}
	if (!m) return ''
	return m.conversation || m.extendedTextMessage?.text || m.imageMessage?.caption || m.videoMessage?.caption || m.documentMessage?.caption || ''
}

/** One received message in the shape the backend reads, or null to skip it. */
export function relayed(msg) {
	const key = msg?.key
	const jid = key?.remoteJid
	// Only a person's direct message: not our own, a group's, a status update or a channel post.
	if (!jid || key.fromMe || /@(g\.us|broadcast|newsletter)$/.test(jid)) return null
	const text = textOf(msg.message)
	if (!text) return null
	return {
		key: { remoteJid: jid, fromMe: false, id: key.id, participant: key.participant ?? undefined, remoteJidAlt: key.remoteJidAlt ?? undefined },
		pushName: msg.pushName ?? undefined,
		message: { conversation: text },
		messageType: 'conversation',
		messageTimestamp: Number(msg.messageTimestamp ?? 0) || undefined,
		source: 'upgrade-bridge'
	}
}

async function baileysSocket({ authDir, onQr, onOpen, onClose, onMessage }) {
	const { makeWASocket, useMultiFileAuthState, DisconnectReason, fetchLatestWaWebVersion } = await import('baileys')
	const { default: pino } = await import('pino')
	const { state, saveCreds } = await useMultiFileAuthState(authDir)

	const options = {
		auth: state,
		logger: pino({ level: process.env.BRIDGE_LOG_LEVEL ?? 'warn' }),
		browser: ['Upgrade', 'Chrome', '1.0.0'],
		markOnlineOnConnect: false, // the phone keeps getting its notifications
		syncFullHistory: false // recent history only; it carries the contact mappings a session needs
	}
	const proxy = process.env.HTTPS_PROXY ?? process.env.https_proxy
	if (proxy) {
		const { HttpsProxyAgent } = await import('https-proxy-agent')
		options.agent = options.fetchAgent = new HttpsProxyAgent(proxy)
	}
	// WhatsApp turns away clients that announce an old web version; ask for the
	// current one, and fall back to the one the library ships with.
	try {
		const latest = await fetchLatestWaWebVersion({ signal: AbortSignal.timeout(5_000) })
		if (!latest.error && latest.version) options.version = latest.version
	} catch {}

	const sock = makeWASocket(options)
	let wasOpen = false
	sock.ev.on('creds.update', saveCreds)
	sock.ev.on('connection.update', ({ connection, lastDisconnect, qr }) => {
		if (qr) onQr(qr)
		if (connection === 'open') {
			wasOpen = true
			onOpen(sock.user)
		}
		if (connection === 'close') {
			const code = lastDisconnect?.error?.output?.statusCode ?? 0
			const paired = Boolean(state.creds?.me)
			let reason = Close.LOST
			if (code === DisconnectReason.loggedOut) reason = Close.LOGGED_OUT
			else if (code === DisconnectReason.restartRequired) reason = Close.RESTART
			else if (code === DisconnectReason.connectionReplaced) reason = Close.REPLACED
			else if (!paired && !wasOpen) reason = Close.QR_EXPIRED
			onClose(reason, code)
		}
	})
	sock.ev.on('messages.upsert', ({ messages, type }) => {
		if (type !== 'notify') return // "append" is old history, not a new message
		for (const msg of messages) {
			const out = relayed(msg)
			if (out) onMessage(out)
		}
	})
	return {
		async send(jid, text) {
			await sock.sendPresenceUpdate('composing', jid).catch(() => {})
			const sent = await sock.sendMessage(jid, { text })
			await sock.sendPresenceUpdate('paused', jid).catch(() => {})
			return sent
		},
		logout: () => sock.logout(),
		close: () => sock.end(undefined)
	}
}

async function qrPng(code) {
	const { default: QRCode } = await import('qrcode')
	return QRCode.toDataURL(code, { margin: 2, width: 512, errorCorrectionLevel: 'L' })
}

// -- started as a program ---------------------------------------------------------

async function main() {
	const apiKey = process.env.BRIDGE_API_KEY
	const dataDir = process.env.BRIDGE_DATA_DIR
	if (!apiKey || !dataDir) {
		console.error('BRIDGE_API_KEY and BRIDGE_DATA_DIR must be set')
		process.exit(2)
	}
	const bridge = createBridge({ dataDir, apiKey, openSocket: baileysSocket, qrImage: qrPng })
	const port = await bridge.listen(Number(process.env.BRIDGE_PORT ?? 0))
	// The backend reads this line to learn the port.
	console.log(JSON.stringify({ listening: port }))

	const quit = async () => {
		await bridge.close().catch(() => {})
		process.exit(0)
	}
	process.on('SIGTERM', quit)
	process.on('SIGINT', quit)
	// Stop when the backend that started this is gone, however it went.
	const parent = Number(process.env.BRIDGE_PARENT_PID ?? 0)
	if (parent) {
		setInterval(() => {
			try {
				process.kill(parent, 0)
			} catch {
				quit()
			}
		}, 5_000).unref()
	}
	// A WhatsApp socket error must not take every linked account down with it.
	process.on('unhandledRejection', e => console.error('unhandled:', e?.stack ?? e))
	process.on('uncaughtException', e => console.error('uncaught:', e?.stack ?? e))
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	main()
}
