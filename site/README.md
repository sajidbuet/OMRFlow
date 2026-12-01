# OMRFlow website

The landing page at `https://sajidlab.org/OMRFlow/` and the code signing
policy (`code-signing-policy/`). Plain HTML/CSS/JS with relative references;
no build step beyond copying.

## How it is served

`sajidlab.org` is proxied by Cloudflare in front of GitHub Pages. The
Cloudflare Worker `omrflow-site` (`wrangler.jsonc`, `worker.js`) is attached
only to the routes `sajidlab.org/OMRFlow*` and `sajidlab.org/omrflow*`; every
other path (the home page, `/mavilera/`, ...) still goes to GitHub Pages.
Static files are served first; `worker.js` runs only when no file matches, to
redirect other spellings of the path to `/OMRFlow/` and to return 404.

Preview: `https://omrflow-site.sajid-b51.workers.dev/OMRFlow/`.

## Deploying

```powershell
npx wrangler login                                  # once; stored in your user profile
$env:CLOUDFLARE_ACCOUNT_ID = '<account id>'         # not committed
.\site\deploy.ps1 -DryRun                           # build site-dist/ and check
.\site\deploy.ps1                                   # deploy
```

`deploy.ps1` copies the pages to `site-dist/OMRFlow/` (git-ignored) so that
asset paths equal URL paths, adds `_headers`, and runs `wrangler deploy`.

**No credentials in the repository.** The account ID comes from the
environment, the login from `wrangler login` (outside the repository), and a
future CI deploy would use a `CLOUDFLARE_API_TOKEN` repository secret.
`.wrangler/`, `.dev.vars*`, `.env*` and `site-dist/` are git-ignored.

Images in `assets/` are copies of `docs/images/` and the branding folder.
