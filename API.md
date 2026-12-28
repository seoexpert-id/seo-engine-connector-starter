# The Connector API in Short

This page covers the four routes every connector needs. The [connector API reference](https://seoexpert.id/docs/connecting-sites/connector-api/) also covers the optional ones: new pages, images, categories, redirects and the 404 log.

SEO Engine calls your connector from its server, never from a browser. Everything is JSON in UTF-8. Each route below is added to one address of your choice, the connector address:

```
https://example.com/api/seo-engine          the connector address
https://example.com/api/seo-engine/site     GET /site
https://example.com/api/seo-engine/posts/12 GET or POST /posts/12
```

Use `https://` and a public address, without a redirect on the way.

## The Token

Every request carries `X-SEO-Engine-Token: <token>`. You choose the token: a long random string.

- Answer **401** with `{"message": "Invalid site token."}` when it is missing or wrong, on every route.
- Compare it in constant time (`timingSafeEqual`, `hash_equals`, `hmac.compare_digest`).
- Keep it out of your code, and store only its hash where you can.

SEO Engine shows the `message` of any refusal to the person who pressed the button, so write it for them.

## GET /site

What the site is made of. SEO Engine asks for it when the site is added and at the start of every sync.

```json
{
  "connector": { "version": "1.0.0", "platform": "custom", "capabilities": {} },
  "site": { "name": "Example Docs", "home_url": "https://example.com/docs/" },
  "seo_plugin": { "slug": "custom" },
  "custom_fields": { "slug": "custom" },
  "post_types": [{ "slug": "guide" }, { "slug": "page" }],
  "field_groups": [
    {
      "key": "group_guide",
      "title": "guide",
      "active": true,
      "location": [[{ "param": "post_type", "operator": "==", "value": "guide" }]],
      "fields": [{ "key": "field_hero_subtitle", "name": "hero_subtitle", "label": "Hero subtitle", "type": "text" }]
    }
  ]
}
```

- `platform` is always `"custom"`, and so is `seo_plugin.slug`: SEO titles are then read as plain text.
- `capabilities` lists the optional features you support as `true`. A key you leave out counts as `false`, so `{}` is a good start.
- `field_groups` declares the custom fields people may edit, and the page types they belong to. Leave it out if you have none.
- A field that holds JSON needs a name that ends in `_json`.

## GET /posts

The list of pages.

| Parameter | Meaning |
|---|---|
| `fields` | `full` for page documents, `ids` for a plain list of ids |
| `type` | page types, separated by commas |
| `page`, `per_page` | which part of the list, from 1. SEO Engine asks for 50 documents or 100 ids at a time |
| `modified_after` | only pages changed at or after this moment, such as `2026-11-08T09:50:00+00:00` |

Send `X-Total-Pages` with the number of parts. Without it, SEO Engine reads the first part only.

`fields=ids` and `fields=full` have to list the same pages. A page that is missing from the ids is marked as deleted in SEO Engine. Whether drafts are in both is up to you.

## GET /posts/{id}

One page. SEO Engine reads it before every write, to see whether somebody edited it in the meantime. Answer **404** when it doesn't exist.

```json
{
  "id": 12,
  "type": "guide",
  "status": "publish",
  "slug": "set-up-a-webhook",
  "url": "https://example.com/docs/set-up-a-webhook/",
  "title": "Set Up a Webhook",
  "date_gmt": "2026-03-10T08:30:00Z",
  "modified_gmt": "2026-10-21T14:05:00Z",
  "excerpt": "Create, test and secure a webhook.",
  "content": { "raw": "<h2>Create the Webhook</h2>", "rendered": "<h2>Create the Webhook</h2>", "word_count": 3 },
  "seo": {
    "title": "Set Up a Webhook | Example Docs",
    "description": "Create, test and secure a webhook.",
    "raw": { "title": "", "description": "" }
  },
  "fields": {
    "hero_subtitle": { "key": "field_hero_subtitle", "label": "Hero subtitle", "type": "text", "value": "In five steps" }
  },
  "field_groups": ["group_guide"],
  "content_hash": "9f2c0b7d4e1a"
}
```

- `id` is a whole number that never changes. If your pages have text ids, give each one a number.
- `status` is `publish`, `draft`, `pending`, `private` or `future`.
- `content.raw` is the body as you store it. SEO Engine edits this text and sends it back.
- `seo.title` and `seo.description` are what the page shows. `seo.raw` is what is stored for this page, empty when your site builds the value itself.
- `content_hash` changes whenever the title, body, excerpt, slug, status, an SEO value or a custom field changes, and never otherwise. Hash what is stored, not what is rendered.

## POST /posts/{id}

One change that a person approved. Undoing it is the same call with the earlier value.

```json
{
  "title": "Set Up a Webhook in Five Steps",
  "seo": { "description": "Create, test and secure a webhook in five steps." },
  "fields": { "hero_subtitle": "From zero to signed events" },
  "expected_hash": "9f2c0b7d4e1a"
}
```

| Key | Value |
|---|---|
| `title` | plain text |
| `content` | the whole new body, as HTML |
| `excerpt` | plain text |
| `seo` | `title`, `description` or both. An empty string removes the stored value |
| `fields` | custom fields by name |
| `expected_hash` | the `content_hash` the change was based on |

The rules that keep people's text safe:

1. **Check everything first, then save.** One wrong part means nothing is saved.
2. **Refuse what you don't know.** Any other key, and any custom field you didn't declare, gets a **400**. If you ignore it, SEO Engine records a change that never happened.
3. **Refuse a change based on an old page.** When `expected_hash` isn't the current `content_hash`, answer **409** and save nothing.
4. **Leave out means leave alone.** Only the keys in the change are touched.
5. **Keep the text as it is.** No trimming, escaping or cleaning. A backslash comes back as a backslash.
6. **Never touch status, address or publish date.**
7. **Show the change at once**, with a new `modified_gmt`. Mind your page cache.
8. **The same change sent twice does no harm.** That happens when an answer gets lost.

Answer with the page before and after:

```json
{ "changed": ["title", "seo"], "revision_id": null, "before": { "id": 12 }, "after": { "id": 12 } }
```

`before` and `after` are whole page documents. They are cut short here.
