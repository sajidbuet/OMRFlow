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

## The SAJID Lab menu

The "Developed by SAJID Lab" menu in the home page's header is a component of
the MAVILERA source repository, `site/lab-menu/`. This prints it as one
fragment (style, markup, script):

```powershell
node site/lab-menu/lab-menu.mjs omrflow             # in the MAVILERA source repository
```

To update it, replace the three generated parts of `index.html`, each marked by
a comment: the component's rules in the page's `<style>`, the `<details>` at the
end of the header row, and the last `<script>`. The rules after the component's
map its colours to this page's and place it in the header; keep those. The logos
are written into the markup, so the menu needs no other file or request.
The code signing policy page has a header of its own and does not carry the menu.

**Logos.** The logos of SAJID Lab, OMRFlow, MAVILERA, SIMILERA, DE-FLA and
AbsenteeFlow are the author's marks. They are shown to link the lab's website
and its tools and are not covered by this repository's MIT License. The SIMILERA
icon carries its own notice: Copyright (c) 2026 Sajid Muhaimin Choudhury, all
rights reserved. The menu's style and script carry their own notice (Apache
License, Version 2.0).
