const HOST = "https://detailz.xyz";
const SKIP = new Set(["media", "static", "archive", "articles"]);

export async function onRequest(context) {
  const path = new URL(context.request.url).pathname;

  const fromArchive = path.match(
    /^\/trending\/archive\/\d{4}\/\d{2}\/\d{2}\/([^/]+)\/?$/
  );
  if (fromArchive) {
    return Response.redirect(`${HOST}/trending/${fromArchive[1]}/`, 301);
  }

  const bare = path.match(/^\/trending\/([^/]+)$/);
  if (bare && !SKIP.has(bare[1]) && !bare[1].includes(".")) {
    return Response.redirect(`${HOST}/trending/${bare[1]}/`, 301);
  }

  if (path === "/trending") {
    return Response.redirect(`${HOST}/trending/`, 301);
  }

  return context.next();
}
