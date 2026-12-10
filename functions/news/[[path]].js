const HOST = "https://detailz.xyz";
const SKIP = new Set(["media", "static", "article", "articles", "archive"]);

async function hasArticle(context, slug) {
  const assetUrl = new URL(context.request.url);
  assetUrl.pathname = `/news/${slug}/index.html`;
  const asset = await context.env.ASSETS.fetch(new Request(assetUrl.toString()));
  if (!asset.ok) return false;
  const html = await asset.text();
  return html.includes(`/news/${slug}/`) && !/rel="canonical" href="\/"/.test(html);
}

export async function onRequest(context) {
  const path = new URL(context.request.url).pathname;

  const fromArticle = path.match(/^\/news\/article\/([^/]+)\/?$/);
  if (fromArticle) {
    const slug = fromArticle[1];
    if (await hasArticle(context, slug)) {
      return Response.redirect(`${HOST}/news/${slug}/`, 301);
    }
    return new Response("Not found", {
      status: 404,
      headers: { "content-type": "text/plain; charset=utf-8", "x-robots-tag": "noindex" },
    });
  }

  const bare = path.match(/^\/news\/([^/]+)$/);
  if (bare && !SKIP.has(bare[1]) && !bare[1].includes(".")) {
    return Response.redirect(`${HOST}/news/${bare[1]}/`, 301);
  }

  if (path === "/news") {
    return Response.redirect(`${HOST}/news/`, 301);
  }

  return context.next();
}
