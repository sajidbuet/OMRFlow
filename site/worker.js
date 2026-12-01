// Runs only when no static file matches the request (static assets are served
// first). Sends any other spelling of the path - /omrflow, /OmrFlow/... - to the
// canonical /OMRFlow/, and answers everything else with a plain 404.
const CANONICAL = "/OMRFlow";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;
    if (path.toLowerCase().startsWith(CANONICAL.toLowerCase()) && !path.startsWith(CANONICAL)) {
      url.pathname = CANONICAL + path.slice(CANONICAL.length);
      return Response.redirect(url.toString(), 301);
    }
    if (path === "/" || path === "") {
      // workers.dev preview: the site lives under /OMRFlow/.
      url.pathname = CANONICAL + "/";
      return Response.redirect(url.toString(), 302);
    }
    const asset = await env.ASSETS.fetch(request);
    if (asset.status !== 404) return asset;
    return new Response("Not found", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });
  },
};
