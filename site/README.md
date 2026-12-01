# OMRFlow website

Static landing page for `https://sajidlab.org/OMRFlow/` (GitHub Pages project
site of this repository, behind the `sajidlab.org` Cloudflare proxy) and the
code signing policy SignPath Foundation requires (`code-signing-policy/`).

No build step: plain HTML/CSS/JS, every reference relative, so the same files
work at `/OMRFlow/` and at the root of a Cloudflare Pages preview.

- Stage (preview): `npx wrangler pages deploy site --project-name omrflow-site --branch staging`
- Live: publish the contents of `site/` to the `gh-pages` branch and set
  Settings → Pages → source `gh-pages` / root. Leave the custom domain empty
  (it belongs to the `sajidbuet.github.io` user site).

Images in `assets/` are copies of `docs/images/` and the branding folder.
