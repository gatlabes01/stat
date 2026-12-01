const HOST = "https://detailz.xyz";
const SKIP = new Set(["media", "static", "article", "articles", "archive"]);

export async function onRequest(context) {
  const path = new URL(context.request.url).pathname;

  const fromArticle = path.match(/^\/news\/article\/([^/]+)\/?$/);
  if (fromArticle) {
    return Response.redirect(`${HOST}/news/${fromArticle[1]}/`, 301);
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
