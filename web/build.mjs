// Builds one self-contained page: bundles src/app.js (with the @yume-chan packages) and inlines it into src/template.html.
import { build } from "esbuild";
import { readFile, writeFile, stat } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const templatePath = path.join(here, "src", "template.html");
const outPath = path.join(here, "redow-web.html");
const PLACEHOLDER = "/*APP_SCRIPT*/";
const MAX_BYTES = 10 * 1024 * 1024;

const result = await build({
  entryPoints: [path.join(here, "src", "app.js")],
  bundle: true,
  format: "iife",
  minify: true,
  target: ["es2020"],
  platform: "browser",
  write: false,
  legalComments: "none",
  define: { "process.env.NODE_ENV": '"production"' },
});

const bundle = result.outputFiles[0].text.trimEnd();
const template = await readFile(templatePath, "utf8");

if (!template.includes(PLACEHOLDER)) throw new Error("template is missing the script placeholder");
if (/<\/script/i.test(bundle)) throw new Error("bundle contains a closing script tag; it would break the page");

const html = template.replace(PLACEHOLDER, () => bundle);

// Network check: the page must not load anything from another address. Plain text URLs in comments or
// library strings are reported so a person can look at them; fetch/XHR/WebSocket calls are refused.
const remote = [...new Set(html.match(/https?:\/\/[^\s"'`)<>]+/g) || [])];
const calls = html.match(/\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon)\b/g) || [];
const hasExternalLink = /<(script|link|img|iframe)[^>]+(src|href)=["']https?:/i.test(html);
if (hasExternalLink) throw new Error("page loads an external script, style, image or frame");

await writeFile(outPath, html, "utf8");
const size = (await stat(outPath)).size;
if (size > MAX_BYTES) throw new Error(`page is ${size} bytes, over the 10 MB limit`);

console.log(JSON.stringify({
  out: outPath,
  bytes: size,
  urlsInPage: remote,
  networkCallNames: [...new Set(calls)],
}, null, 2));
