// The gateway's HTTP interface, state and webhooks, with WhatsApp itself replaced
// by a socket the tests drive.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

import { Close, createBridge, relayed, textOf, toJid } from '../bridge.mjs'

const KEY = 'test-key'
const quiet = { warn() {}, error() {} }

async function setup({ linked = [] } = {}) {
	const dataDir = await fs.mkdtemp(path.join(os.tmpdir(), 'bridge-'))
	for (const name of linked) {
		await fs.mkdir(path.join(dataDir, name, 'auth'), { recursive: true })
		await fs.writeFile(path.join(dataDir, name, 'auth', 'creds.json'), JSON.stringify({ me: { id: '911234567890:3@s.whatsapp.net' } }))
		await fs.writeFile(path.join(dataDir, name, 'instance.json'), JSON.stringify({ webhook: { url: 'http://hook/saved', enabled: true } }))
	}
	const sockets = [] // every socket the bridge opened, newest last
	const events = [] // every webhook it posted
	const bridge = createBridge({
		dataDir,
		apiKey: KEY,
		log: quiet,
		retryMs: 5,
		qrImage: async code => `data:image/png;base64,${Buffer.from(code).toString('base64')}`,
		post: async (url, body, headers) => void events.push({ url, headers, ...body }),
		openSocket: async handlers => {
			const socket = { ...handlers, sent: [], closed: false, loggedOut: false }
			socket.send = async (jid, text) => (socket.sent.push({ jid, text }), { key: { remoteJid: jid, fromMe: true, id: 'OUT1' } })
			socket.logout = async () => void (socket.loggedOut = true)
			socket.close = async () => void (socket.closed = true)
			sockets.push(socket)
			return socket
		}
	})
	const port = await bridge.listen(0)
	const call = async (method, route, body, key = KEY) => {
		const response = await fetch(`http://127.0.0.1:${port}${route}`, {
			method,
			headers: { apikey: key, 'content-type': 'application/json' },
			body: body ? JSON.stringify(body) : undefined
		})
		return { status: response.status, body: await response.json() }
	}
	const until = async (check, what = 'condition') => {
		for (let i = 0; i < 200; i++) {
			if (check()) return
			await new Promise(resolve => setTimeout(resolve, 5))
		}
		assert.fail(`timed out waiting for ${what}`)
	}
	return { bridge, call, sockets, events, dataDir, until, done: () => bridge.close().then(() => fs.rm(dataDir, { recursive: true, force: true })) }
}

async function created(t, name = 'agent-1') {
	await t.call('POST', '/instance/create', { instanceName: name, qrcode: true, integration: 'WHATSAPP-BAILEYS' })
	await t.call('POST', `/webhook/set/${name}`, { webhook: { enabled: true, url: `http://hook/${name}`, events: ['QRCODE_UPDATED'] } })
}

test('a request without the key is turned away, health is open', async () => {
	const t = await setup()
	assert.equal((await t.call('POST', '/instance/create', { instanceName: 'agent-1' }, 'wrong')).status, 401)
	assert.equal((await t.call('GET', '/health', undefined, '')).status, 200)
	await t.done()
})

test('connecting returns the QR code and posts it to the webhook', async () => {
	const t = await setup()
	await created(t)
	const asked = t.call('GET', '/instance/connect/agent-1?qr=true')
	await t.until(() => t.sockets.length === 1, 'the socket to open')
	t.sockets[0].onQr('2@abc,def')
	const { status, body } = await asked
	assert.equal(status, 200)
	assert.equal(body.code, '2@abc,def')
	assert.match(body.base64, /^data:image\/png;base64,/)
	const posted = t.events.find(e => e.event === 'qrcode.updated')
	assert.equal(posted.url, 'http://hook/agent-1')
	assert.equal(posted.instance, 'agent-1')
	assert.deepEqual(posted.data.qrcode.base64, body.base64)
	// A second look while the code is still valid returns it at once, without a second socket.
	assert.equal((await t.call('GET', '/instance/connect/agent-1')).body.code, '2@abc,def')
	assert.equal(t.sockets.length, 1)
	await t.done()
})

test('scanning the code: WhatsApp asks for a restart, then the account is open', async () => {
	const t = await setup()
	await created(t)
	const asked = t.call('GET', '/instance/connect/agent-1')
	await t.until(() => t.sockets.length === 1)
	t.sockets[0].onQr('first')
	await asked
	t.sockets[0].onClose(Close.RESTART, 515)
	await t.until(() => t.sockets.length === 2, 'the reconnect')
	t.sockets[1].onOpen({ id: '919876543210:7@s.whatsapp.net' })
	assert.deepEqual((await t.call('GET', '/instance/connectionState/agent-1')).body, { instance: { instanceName: 'agent-1', state: 'open' } })
	const open = t.events.findLast(e => e.event === 'connection.update')
	assert.equal(open.data.state, 'open')
	assert.equal(open.sender, '919876543210@s.whatsapp.net') // the account, not the device
	assert.deepEqual((await t.call('GET', '/instance/connect/agent-1')).body, { instance: { instanceName: 'agent-1', state: 'open' } })
	await t.done()
})

test('a message is relayed, and the answer is sent back', async () => {
	const t = await setup()
	await created(t)
	const asked = t.call('GET', '/instance/connect/agent-1')
	await t.until(() => t.sockets.length === 1)
	t.sockets[0].onOpen({ id: '919876543210:7@s.whatsapp.net' })
	await asked
	t.sockets[0].onMessage(relayed({ key: { remoteJid: '4477@s.whatsapp.net', fromMe: false, id: 'IN1' }, pushName: 'Sam', message: { conversation: 'Hello?' } }))
	const got = t.events.find(e => e.event === 'messages.upsert')
	assert.equal(got.data.key.remoteJid, '4477@s.whatsapp.net')
	assert.equal(got.data.message.conversation, 'Hello?')
	assert.equal(got.sender, '919876543210@s.whatsapp.net')

	const sent = await t.call('POST', '/message/sendText/agent-1', { number: '4477@s.whatsapp.net', text: 'Hi Sam' })
	assert.equal(sent.status, 200)
	assert.deepEqual(t.sockets[0].sent, [{ jid: '4477@s.whatsapp.net', text: 'Hi Sam' }])
	assert.equal((await t.call('POST', '/message/sendText/agent-1', { number: '4477', text: '' })).status, 400)
	await t.done()
})

test('webhook calls carry the headers they were registered with', async () => {
	const t = await setup()
	await t.call('POST', '/instance/create', { instanceName: 'agent-1' })
	const set = await t.call('POST', '/webhook/set/agent-1', { webhook: { url: 'http://hook/agent-1', headers: { 'X-Upgrade-Token': 'secret' } } })
	assert.deepEqual(set.body.webhook.headers, { 'x-upgrade-token': 'secret' })
	const asked = t.call('GET', '/instance/connect/agent-1')
	await t.until(() => t.sockets.length === 1, 'the socket to open')
	t.sockets[0].onQr('2@abc,def')
	await asked
	assert.ok(t.events.length > 0)
	for (const event of t.events) assert.deepEqual(event.headers, { 'x-upgrade-token': 'secret' })

	// A header that could smuggle a second one in is refused.
	for (const headers of [{ 'x-a': 'ok\r\nx-b: no' }, { 'bad name': 'x' }, ['x'], { 'x-a': 7 }]) {
		assert.equal((await t.call('POST', '/webhook/set/agent-1', { webhook: { url: 'http://hook/agent-1', headers } })).status, 400)
	}
	await t.done()
})

test('sending needs a connected account', async () => {
	const t = await setup()
	await created(t)
	assert.equal((await t.call('POST', '/message/sendText/agent-1', { number: '447700900000', text: 'Hi' })).status, 409)
	assert.equal((await t.call('POST', '/message/sendText/nobody', { number: '447700900000', text: 'Hi' })).status, 404)
	await t.done()
})

test('a lost connection is retried; a QR nobody scanned is not', async () => {
	const t = await setup()
	await created(t)
	t.call('GET', '/instance/connect/agent-1').catch(() => {})
	await t.until(() => t.sockets.length === 1)
	t.sockets[0].onOpen({ id: '91@s.whatsapp.net' })
	t.sockets[0].onClose(Close.LOST, 428)
	await t.until(() => t.sockets.length === 2, 'the retry')
	t.sockets[1].onClose(Close.QR_EXPIRED, 408)
	await new Promise(resolve => setTimeout(resolve, 40))
	assert.equal(t.sockets.length, 2)
	assert.equal((await t.call('GET', '/instance/connectionState/agent-1')).body.instance.state, 'close')
	assert.equal(t.events.findLast(e => e.event === 'connection.update').data.state, 'close')
	await t.done()
})

test('being unlinked from the phone forgets the saved login', async () => {
	const t = await setup({ linked: ['agent-9'] })
	await t.until(() => t.sockets.length === 1, 'the saved account to reconnect on start')
	t.sockets[0].onOpen({ id: '911234567890:3@s.whatsapp.net' })
	assert.equal(t.events.at(-1).url, 'http://hook/saved') // the webhook survived the restart too
	t.sockets[0].onClose(Close.LOGGED_OUT, 401)
	await t.until(() => t.events.at(-1).data.state === 'close')
	await assert.rejects(fs.access(path.join(t.dataDir, 'agent-9', 'auth')))
	await new Promise(resolve => setTimeout(resolve, 30))
	assert.equal(t.sockets.length, 1, 'it does not reconnect')
	await t.done()
})

test('logout unlinks the phone and delete forgets the instance', async () => {
	const t = await setup()
	await created(t)
	const asked = t.call('GET', '/instance/connect/agent-1')
	await t.until(() => t.sockets.length === 1)
	t.sockets[0].onOpen({ id: '91@s.whatsapp.net' })
	await asked
	assert.equal((await t.call('DELETE', '/instance/logout/agent-1')).status, 200)
	assert.ok(t.sockets[0].loggedOut && t.sockets[0].closed)
	// What the old socket says afterwards changes nothing.
	t.sockets[0].onClose(Close.LOST, 428)
	await new Promise(resolve => setTimeout(resolve, 30))
	assert.equal(t.sockets.length, 1)
	assert.equal((await t.call('DELETE', '/instance/delete/agent-1')).status, 200)
	await assert.rejects(fs.access(path.join(t.dataDir, 'agent-1')))
	assert.equal((await t.call('GET', '/instance/connect/agent-1')).status, 404)
	await t.done()
})

test('names cannot reach outside the data folder', async () => {
	const t = await setup()
	assert.equal((await t.call('POST', '/instance/create', { instanceName: '../evil' })).status, 400)
	assert.equal((await t.call('GET', '/instance/connect/..%2F..%2Fetc')).status, 404) // no such route
	assert.equal((await t.call('GET', '/instance/connect/.hidden')).status, 400)
	assert.equal((await t.call('POST', '/webhook/set/agent-1', { webhook: { url: 'file:///etc/passwd' } })).status, 404)
	await created(t)
	assert.equal((await t.call('POST', '/webhook/set/agent-1', { webhook: { url: 'file:///etc/passwd' } })).status, 400)
	await t.done()
})

test('only direct text messages from other people are relayed', () => {
	const direct = { key: { remoteJid: '4477@lid', fromMe: false, id: 'A' }, message: { extendedTextMessage: { text: 'hi' } } }
	assert.equal(relayed(direct).message.conversation, 'hi')
	assert.equal(relayed({ ...direct, key: { ...direct.key, fromMe: true } }), null)
	assert.equal(relayed({ ...direct, key: { ...direct.key, remoteJid: '1203@g.us' } }), null)
	assert.equal(relayed({ ...direct, key: { ...direct.key, remoteJid: 'status@broadcast' } }), null)
	assert.equal(relayed({ ...direct, message: { imageMessage: {} } }), null)
	assert.equal(textOf({ ephemeralMessage: { message: { conversation: 'gone soon' } } }), 'gone soon')
	assert.equal(textOf({ imageMessage: { caption: 'look' } }), 'look')
	assert.equal(textOf(undefined), '')
})

test('numbers become addresses', () => {
	assert.equal(toJid('+91 98765 43210'), '919876543210@s.whatsapp.net')
	assert.equal(toJid('4477@s.whatsapp.net'), '4477@s.whatsapp.net')
	assert.equal(toJid('1234@lid'), '1234@lid')
	assert.equal(toJid('hello'), null)
})
