# SEO Engine Connector Starter Kit

[SEO Expert](https://seoexpert.id/) makes SEO Engine, a dashboard that turns a site's search data into changes you approve before they go live. It connects to WordPress, Ghost, Shopify, Webflow and Wix out of the box. This kit is for [every other site](https://seoexpert.id/docs/connecting-sites/connect-any-site/): a framework, or a CMS of your own.

You add four small routes to your site. SEO Engine reads your pages through them, and writes back what a person approved in [the review queue](https://seoexpert.id/docs/reviewing-changes/the-review-queue/).

| In this kit | What it is |
|---|---|
| [API.md](API.md) | The four routes and the rules for them, on one page |
| [samples/node](samples/node/connector.mjs) | A working connector for Node 20 or newer |
| [samples/php](samples/php/connector.php) | The same for PHP 8.1 or newer, in one file |
| [samples/python](samples/python/connector.py) | The same for Python 3.10 or newer |
| [check.py](check.py) | Tells you whether your connector works, and what is wrong if it doesn't |

None of it needs a package.

## Try It on Your Computer

Start one of the samples with a token of at least 32 characters:

```
export SEO_ENGINE_TOKEN=$(openssl rand -hex 24)

node samples/node/connector.mjs
php -S 127.0.0.1:8787 samples/php/connector.php
python samples/python/connector.py
```

Then check it from a second terminal, with the same token:

```
export SEO_ENGINE_TOKEN=...
python check.py http://127.0.0.1:8787/api/seo-engine --write 4
```

## Build Your Own

1. Copy the sample in your language, or give [API.md](API.md) and a sample to the AI tool that built your site.
2. Change `load()` and `save()` to read and write your own pages. The samples keep theirs in a JSON file, which is fine for a try and wrong for a real site.
3. Put it on your site behind `https://`, with a token of its own.
4. Run `check.py` against it until nothing fails.
5. In SEO Engine, open **Add a site**, choose **Something else**, and paste the connector address and the token.

New pages, images, categories and redirects are optional. The [connector API reference](https://seoexpert.id/docs/connecting-sites/connector-api/) describes those routes and the capability that switches each one on.

## What the Checker Does

```
python check.py https://example.com/api/seo-engine
python check.py https://example.com/api/seo-engine --write 12
```

The first form only reads. It tries your connector without a token, reads the whole list the way a sync does, and compares the answers.

The second form also changes page 12, looks at the result, and puts the page back. Use a draft or a test page: a published page shows the test text for a few seconds. A copy of the page is saved next to you first, and deleted once the page is back as it was. Nothing is written while a reading check fails.

- **FAIL** means SEO Engine wouldn't work, or somebody's text could get lost. The exit code is 1.
- **NOTE** means it works, but could be better.

The checker asks for the token, or reads it from `SEO_ENGINE_TOKEN`. If your firewall lets SEO Engine in by a header secret, put that in `SEO_ENGINE_SECRET`. The token goes to your connector and nowhere else.

It can't see everything. Whether your pages open for visitors, and whether a cache keeps showing the old text there, is worth a look of your own after the first real change.

## Tests

`python tests/run.py` runs the checker against the three samples, and against connectors broken on purpose to prove that it notices.

## Help

Something unclear or wrong in this kit? Open an issue. For a security weakness, please follow [SECURITY.md](SECURITY.md) instead.

The code is under the [MIT license](LICENSE), so you can copy it into a site of any kind.
