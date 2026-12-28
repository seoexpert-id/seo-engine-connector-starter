// A small SEO Engine connector for Node 20 or newer, without packages.
//
//   SEO_ENGINE_TOKEN=<a long random string> node connector.mjs
//
// It keeps its pages in a JSON file so that you can try it. To use it on your own site, change load() and save() to read
// and write your own pages. Everything below them is what SEO Engine expects.
import { createHash, timingSafeEqual } from 'node:crypto'
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { fileURLToPath } from 'node:url'

const TOKEN = process.env.SEO_ENGINE_TOKEN || ''
const PORT = Number(process.env.PORT || 8787)
const STORE = process.env.CONTENT_FILE || fileURLToPath(new URL('./my-content.json', import.meta.url))
const SAMPLE = fileURLToPath(new URL('../content.json', import.meta.url))
if (TOKEN.length < 32) throw new Error('Set SEO_ENGINE_TOKEN to a random string of at least 32 characters.')

// ---- your site: change this part -------------------------------------------------------------------------------------
const FIELDS = { guide: { hero_subtitle: 'Hero subtitle' }, page: {} } // page type -> its editable custom fields

function load() {
  return JSON.parse(readFileSync(existsSync(STORE) ? STORE : SAMPLE, 'utf8'))
}

function save(data) {
  writeFileSync(STORE + '.tmp', JSON.stringify(data, null, 2)) // write aside, then swap: a crash never leaves half a file
  renameSync(STORE + '.tmp', STORE)
}
// ----------------------------------------------------------------------------------------------------------------------

class Refused extends Error {
  constructor(status, message, code = 'refused') {
    super(message)
    Object.assign(this, { status, code })
  }
}

const sha = (text) => createHash('sha256').update(text).digest()

/** One page in the shape SEO Engine reads. */
function document(page, site) {
  const url = site.home_url + page.slug + '/'
  const stored = [page.title, page.body, page.excerpt, page.slug, page.status, page.seo_title, page.seo_description, page.fields]
  return {
    id: page.id,
    type: page.type,
    status: page.status,
    slug: page.slug,
    url,
    title: page.title,
    date_gmt: page.created,
    modified_gmt: page.modified,
    excerpt: page.excerpt,
    content: { raw: page.body, rendered: page.body, word_count: page.body.replace(/<[^>]*>/g, ' ').split(/\s+/).filter(Boolean).length },
    seo: {
      title: page.seo_title || `${page.title} | ${site.name}`, // what the page shows
      description: page.seo_description || page.excerpt,
      canonical: url,
      noindex: false,
      raw: { title: page.seo_title, description: page.seo_description }, // what is stored: empty means "the site's default"
    },
    fields: Object.fromEntries(Object.entries(FIELDS[page.type]).map(([name, label]) => [name, { key: `field_${name}`, label, type: 'text', value: page.fields[name] ?? '' }])),
    field_groups: Object.keys(FIELDS[page.type]).length ? [`group_${page.type}`] : [],
    content_hash: sha(JSON.stringify(stored)).toString('hex'),
  }
}

function discovery({ site }) {
  return {
    connector: { version: '1.0.0', platform: 'custom', capabilities: {} }, // list a capability as true once you support it
    site,
    seo_plugin: { slug: 'custom' },
    custom_fields: { slug: 'custom' },
    post_types: Object.keys(FIELDS).map((slug) => ({ slug })),
    field_groups: Object.entries(FIELDS).filter(([, fields]) => Object.keys(fields).length).map(([type, fields]) => ({
      key: `group_${type}`,
      title: type,
      active: true,
      location: [[{ param: 'post_type', operator: '==', value: type }]],
      fields: Object.entries(fields).map(([name, label]) => ({ key: `field_${name}`, name, label, type: 'text' })),
    })),
  }
}

function list(data, query) {
  const types = (query.get('type') || Object.keys(FIELDS).join(',')).split(',')
  const unknown = types.find((type) => !Object.hasOwn(FIELDS, type))
  if (unknown !== undefined) throw new Refused(400, `There is no page type "${unknown}".`)
  let pages = data.pages.filter((page) => types.includes(page.type))
  if (query.get('modified_after')) {
    const after = Date.parse(query.get('modified_after'))
    if (Number.isNaN(after)) throw new Refused(400, 'modified_after is not a date.')
    pages = pages.filter((page) => Date.parse(page.modified) >= after)
  }
  const size = Math.min(100, Math.max(1, Number.parseInt(query.get('per_page'), 10) || 50))
  const from = (Math.max(1, Number.parseInt(query.get('page'), 10) || 1) - 1) * size
  const shown = pages.slice(from, from + size)
  return {
    body: query.get('fields') === 'ids' ? shown.map((page) => page.id) : shown.map((page) => document(page, data.site)),
    headers: { 'X-Total-Pages': String(Math.max(1, Math.ceil(pages.length / size))) },
  }
}

/** Writes an approved change. Everything is checked before anything is stored, so a refused write changes nothing. */
function write(data, page, change) {
  const before = document(page, data.site)
  if (change === null || typeof change !== 'object' || Array.isArray(change)) throw new Refused(400, 'Send a JSON object.')
  const { expected_hash: expected, ...parts } = change
  if (expected !== undefined && expected !== before.content_hash) {
    throw new Refused(409, 'This page changed after it was last synced. Sync the site and propose again.', 'sec_stale')
  }
  if (!Object.keys(parts).length) throw new Refused(400, 'There is nothing to change.')
  const next = { ...page, fields: { ...page.fields } }
  const text = (name, value) => {
    if (typeof value !== 'string') throw new Refused(400, `${name} must be text.`)
    return value
  }
  const group = (name, value) => {
    if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Refused(400, `${name} must be an object.`)
    return Object.entries(value)
  }
  for (const [key, value] of Object.entries(parts)) {
    if (key === 'title') {
      next.title = text(key, value)
      if (!next.title.trim()) throw new Refused(400, 'title cannot be empty.')
    } else if (key === 'content') next.body = text(key, value)
    else if (key === 'excerpt') next.excerpt = text(key, value)
    else if (key === 'seo') {
      for (const [name, v] of group(key, value)) {
        if (name !== 'title' && name !== 'description') throw new Refused(400, `This connector does not store seo.${name}.`)
        next[`seo_${name}`] = text(`seo.${name}`, v)
      }
    } else if (key === 'fields') {
      for (const [name, v] of group(key, value)) {
        if (!Object.hasOwn(FIELDS[page.type], name)) throw new Refused(400, `There is no field "${name}" on a ${page.type}.`)
        next.fields[name] = text(name, v)
      }
    } else throw new Refused(400, `This connector does not accept "${key}".`)
  }
  next.modified = new Date().toISOString().replace(/\.\d+Z$/, 'Z')
  data.pages[data.pages.indexOf(page)] = next
  save(data)
  return { changed: Object.keys(parts), revision_id: null, before, after: document(next, data.site) }
}

async function bodyOf(request) {
  const chunks = []
  let size = 0
  for await (const chunk of request) {
    size += chunk.length
    if (size > 5_000_000) throw new Refused(413, 'That change is too large.')
    chunks.push(chunk)
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'))
  } catch {
    throw new Refused(400, 'The body is not JSON.')
  }
}

async function answer(request) {
  if (!timingSafeEqual(sha(String(request.headers['x-seo-engine-token'] || '')), sha(TOKEN))) throw new Refused(401, 'Invalid site token.')
  const url = new URL(request.url, 'http://localhost')
  const [, route, id] = url.pathname.match(/\/(site|posts)(?:\/(\d+))?\/?$/) || []
  if (route === 'site' && !id && request.method === 'GET') return { body: discovery(load()) }
  if (route === 'posts' && !id && request.method === 'GET') return list(load(), url.searchParams)
  if (route === 'posts' && id) {
    const change = request.method === 'POST' ? await bodyOf(request) : null
    const data = load()
    const page = data.pages.find((p) => p.id === Number(id))
    if (!page) throw new Refused(404, 'This page no longer exists.', 'sec_not_found')
    if (request.method === 'GET') return { body: document(page, data.site) }
    if (request.method === 'POST') return { body: write(data, page, change) }
  }
  throw new Refused(404, 'This connector has no such route.', 'no_route')
}

createServer(async (request, response) => {
  let status = 200
  let out
  try {
    out = await answer(request)
  } catch (error) {
    if (!(error instanceof Refused)) console.error(error)
    status = error.status || 500
    out = { body: { code: error.code || 'error', message: error instanceof Refused ? error.message : 'The connector failed. Its log says why.' } }
  }
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...out.headers })
  response.end(JSON.stringify(out.body))
}).listen(PORT, '127.0.0.1', () => console.log(`Connector address: http://127.0.0.1:${PORT}/api/seo-engine`))
