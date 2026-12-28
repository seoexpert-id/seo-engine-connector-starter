<?php
/**
 * A small SEO Engine connector for PHP 8.1 or newer, in one file.
 *
 *   SEO_ENGINE_TOKEN=<a long random string> php -S 127.0.0.1:8787 connector.php
 *
 * It keeps its pages in a JSON file so that you can try it on your computer. To use it on your own site, change load()
 * and save() to read and write your own pages. Everything below them is what SEO Engine expects.
 */
declare(strict_types=1);

const JSON = JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR;

// ---- your site: change this part ------------------------------------------------------------------------------------
const FIELDS = ['guide' => ['hero_subtitle' => 'Hero subtitle'], 'page' => []]; // page type -> its editable custom fields

function store(): string
{
    return getenv('CONTENT_FILE') ?: __DIR__ . '/my-content.json';
}

function load(): array
{
    return json_decode(file_get_contents(is_file(store()) ? store() : __DIR__ . '/../content.json'), true, 64, JSON_THROW_ON_ERROR);
}

function save(array $data): void
{
    $aside = store() . '.tmp'; // write aside, then swap: a crash never leaves half a file
    if (file_put_contents($aside, json_encode($data, JSON | JSON_PRETTY_PRINT)) === false || !rename($aside, store())) {
        throw new RuntimeException('The pages could not be saved.');
    }
}
// ---------------------------------------------------------------------------------------------------------------------

final class Refused extends Exception
{
    public function __construct(public int $status, string $message, public string $slug = 'refused')
    {
        parent::__construct($message);
    }
}

/** One page in the shape SEO Engine reads. */
function document(array $page, array $site): array
{
    $url = $site['home_url'] . $page['slug'] . '/';
    $stored = [$page['title'], $page['body'], $page['excerpt'], $page['slug'], $page['status'], $page['seo_title'], $page['seo_description'], $page['fields']];
    $fields = [];
    foreach (FIELDS[$page['type']] as $name => $label) {
        $fields[$name] = ['key' => "field_$name", 'label' => $label, 'type' => 'text', 'value' => $page['fields'][$name] ?? ''];
    }
    return [
        'id' => $page['id'],
        'type' => $page['type'],
        'status' => $page['status'],
        'slug' => $page['slug'],
        'url' => $url,
        'title' => $page['title'],
        'date_gmt' => $page['created'],
        'modified_gmt' => $page['modified'],
        'excerpt' => $page['excerpt'],
        'content' => [
            'raw' => $page['body'],
            'rendered' => $page['body'],
            'word_count' => count(preg_split('/\s+/u', preg_replace('/<[^>]*>/', ' ', $page['body']), -1, PREG_SPLIT_NO_EMPTY)),
        ],
        'seo' => [
            'title' => $page['seo_title'] !== '' ? $page['seo_title'] : "{$page['title']} | {$site['name']}", // what the page shows
            'description' => $page['seo_description'] !== '' ? $page['seo_description'] : $page['excerpt'],
            'canonical' => $url,
            'noindex' => false,
            'raw' => ['title' => $page['seo_title'], 'description' => $page['seo_description']], // what is stored: empty means "the site's default"
        ],
        'fields' => (object) $fields, // an empty PHP array would become [] instead of {}
        'field_groups' => $fields ? ["group_{$page['type']}"] : [],
        'content_hash' => hash('sha256', json_encode($stored, JSON)),
    ];
}

function discovery(array $data): array
{
    $groups = [];
    foreach (array_filter(FIELDS) as $type => $fields) {
        $groups[] = [
            'key' => "group_$type",
            'title' => $type,
            'active' => true,
            'location' => [[['param' => 'post_type', 'operator' => '==', 'value' => $type]]],
            'fields' => array_map(fn ($name, $label) => ['key' => "field_$name", 'name' => $name, 'label' => $label, 'type' => 'text'], array_keys($fields), $fields),
        ];
    }
    return [
        'connector' => ['version' => '1.0.0', 'platform' => 'custom', 'capabilities' => (object) []], // list a capability as true once you support it
        'site' => $data['site'],
        'seo_plugin' => ['slug' => 'custom'],
        'custom_fields' => ['slug' => 'custom'],
        'post_types' => array_map(fn ($type) => ['slug' => $type], array_keys(FIELDS)),
        'field_groups' => $groups,
    ];
}

function param(string $name): string
{
    return is_string($_GET[$name] ?? null) ? $_GET[$name] : '';
}

function listing(array $data): array
{
    $types = param('type') !== '' ? explode(',', param('type')) : array_keys(FIELDS);
    foreach ($types as $type) {
        isset(FIELDS[$type]) || throw new Refused(400, "There is no page type \"$type\".");
    }
    $pages = array_filter($data['pages'], fn ($page) => in_array($page['type'], $types, true));
    if (param('modified_after') !== '') {
        $after = strtotime(param('modified_after'));
        $after !== false || throw new Refused(400, 'modified_after is not a date.');
        $pages = array_filter($pages, fn ($page) => strtotime($page['modified']) >= $after);
    }
    $size = min(100, max(1, (int) (param('per_page') ?: 50)));
    $shown = array_slice(array_values($pages), (max(1, (int) param('page')) - 1) * $size, $size);
    header('X-Total-Pages: ' . max(1, (int) ceil(count($pages) / $size)));
    return array_map(fn ($page) => param('fields') === 'ids' ? $page['id'] : document($page, $data['site']), $shown);
}

function text(string $name, mixed $value): string
{
    return is_string($value) ? $value : throw new Refused(400, "$name must be text.");
}

function group(string $name, mixed $value): array
{
    return $value instanceof stdClass ? (array) $value : throw new Refused(400, "$name must be an object.");
}

/** Writes an approved change. Everything is checked before anything is stored, so a refused write changes nothing. */
function write(array $data, int $at, mixed $change): array
{
    $page = $data['pages'][$at];
    $before = document($page, $data['site']);
    $parts = group('The body', $change);
    if (isset($parts['expected_hash']) && $parts['expected_hash'] !== $before['content_hash']) {
        throw new Refused(409, 'This page changed after it was last synced. Sync the site and propose again.', 'sec_stale');
    }
    unset($parts['expected_hash']);
    $parts || throw new Refused(400, 'There is nothing to change.');
    foreach ($parts as $key => $value) {
        if ($key === 'title') {
            $page['title'] = text($key, $value);
            trim($value) !== '' || throw new Refused(400, 'title cannot be empty.');
        } elseif ($key === 'content') {
            $page['body'] = text($key, $value);
        } elseif ($key === 'excerpt') {
            $page['excerpt'] = text($key, $value);
        } elseif ($key === 'seo') {
            foreach (group($key, $value) as $name => $v) {
                in_array($name, ['title', 'description'], true) || throw new Refused(400, "This connector does not store seo.$name.");
                $page["seo_$name"] = text("seo.$name", $v);
            }
        } elseif ($key === 'fields') {
            foreach (group($key, $value) as $name => $v) {
                isset(FIELDS[$page['type']][$name]) || throw new Refused(400, "There is no field \"$name\" on a {$page['type']}.");
                $page['fields'][$name] = text((string) $name, $v);
            }
        } else {
            throw new Refused(400, "This connector does not accept \"$key\".");
        }
    }
    $page['modified'] = gmdate('Y-m-d\TH:i:s\Z');
    $data['pages'][$at] = $page;
    save($data);
    return ['changed' => array_keys($parts), 'revision_id' => null, 'before' => $before, 'after' => document($page, $data['site'])];
}

function answer(): array
{
    $token = (string) getenv('SEO_ENGINE_TOKEN');
    strlen($token) >= 32 || throw new RuntimeException('Set SEO_ENGINE_TOKEN to a random string of at least 32 characters.');
    hash_equals(hash('sha256', $token), hash('sha256', $_SERVER['HTTP_X_SEO_ENGINE_TOKEN'] ?? '')) || throw new Refused(401, 'Invalid site token.');
    $method = $_SERVER['REQUEST_METHOD'];
    preg_match('~/(site|posts)(?:/(\d+))?/?$~', (string) parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH), $found);
    $route = $found[1] ?? '';
    $id = $found[2] ?? '';
    if ($method === 'GET' && $route === 'site' && $id === '') {
        return discovery(load());
    }
    if ($method === 'GET' && $route === 'posts' && $id === '') {
        return listing(load());
    }
    if ($route === 'posts' && $id !== '' && in_array($method, ['GET', 'POST'], true)) {
        $lock = fopen(store() . '.lock', 'c'); // one write at a time; released when the request ends
        flock($lock, LOCK_EX);
        $data = load();
        $at = array_search((int) $id, array_column($data['pages'], 'id'), true);
        $at !== false || throw new Refused(404, 'This page no longer exists.', 'sec_not_found');
        if ($method === 'GET') {
            return document($data['pages'][$at], $data['site']);
        }
        try {
            $change = json_decode((string) file_get_contents('php://input'), false, 64, JSON_THROW_ON_ERROR);
        } catch (JsonException) {
            throw new Refused(400, 'The body is not JSON.');
        }
        return write($data, $at, $change);
    }
    throw new Refused(404, 'This connector has no such route.', 'no_route');
}

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
try {
    echo json_encode(answer(), JSON);
} catch (Refused $refused) {
    http_response_code($refused->status);
    echo json_encode(['code' => $refused->slug, 'message' => $refused->getMessage()], JSON);
} catch (Throwable $error) {
    error_log((string) $error);
    http_response_code(500);
    echo json_encode(['code' => 'error', 'message' => 'The connector failed. Its log says why.'], JSON);
}
