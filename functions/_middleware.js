/**
 * Stop missing URLs from returning the homepage (soft 200), and force absolute 301s.
 * Relative 308s and homepage-canonical duplicates are what Search Console reports
 * as redirect errors, alternate canonicals, and fake 404s.
 */
const HOST = "https://detailz.xyz";

function notFound() {
  const html = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Page not found | Detailz</title>
<meta name="robots" content="noindex">
</head>
<body>
<h1>Page not found</h1>
<p>That URL is not on Detailz.</p>
<p><a href="${HOST}/">Home</a> · <a href="${HOST}/news/">News</a> · <a href="${HOST}/trending/">Trending</a></p>
</body>
</html>`;
  return new Response(html, {
    status: 404,
    headers: {
      "content-type": "text/html; charset=utf-8",
      "x-robots-tag": "noindex",
      "cache-control": "public, max-age=300",
    },
  });
}

function earlyRedirect(pathname) {
  if (pathname.endsWith("/index.html")) {
    const dest = pathname.slice(0, -"index.html".length) || "/";
    return Response.redirect(HOST + dest, 301);
  }
  if (pathname !== "/" && !pathname.endsWith("/") && !pathname.split("/").pop().includes(".")) {
    return Response.redirect(`${HOST}${pathname}/`, 301);
  }
  return null;
}

function absolutizeRedirect(response) {
  if (response.status < 300 || response.status >= 400) return null;
  const loc = response.headers.get("Location") || "";
  if (!loc.startsWith("/")) return null;
  const headers = new Headers(response.headers);
  headers.set("Location", HOST + loc);
  return new Response(null, { status: 301, headers });
}

function isHomepageCanonical(canon, pathname) {
  if (pathname === "/" || pathname === "/index.html") return false;
  if (!canon) return false;
  return canon === "/" || canon === HOST || canon === `${HOST}/`;
}

function absolutizeSeo(html) {
  return html
    .replace(/rel="canonical" href="\/(?!\/)/g, `rel="canonical" href="${HOST}/`)
    .replace(/property="og:url" content="\/(?!\/)/g, `property="og:url" content="${HOST}/`)
    .replace(/property="og:image" content="\/(?!\/)/g, `property="og:image" content="${HOST}/`)
    .replace(/http:\/\/detailz\.xyz/g, HOST)
    .replace(/http:\\\/\\\/detailz\.xyz/g, "https:\\/\\/detailz.xyz");
}

function isSitemapOrFeed(pathname) {
  return (
    /\.(xml|xsl)$/i.test(pathname) ||
    pathname === "/robots.txt" ||
    pathname.endsWith("/feed.xml")
  );
}

export async function onRequest(context) {
  const pathname = new URL(context.request.url).pathname;
  if (isSitemapOrFeed(pathname)) {
    const response = await context.next();
    return absolutizeRedirect(response) || response;
  }
  const early = earlyRedirect(pathname);
  if (early) return early;

  const response = await context.next();
  const fixed = absolutizeRedirect(response);
  if (fixed) return fixed;

  const type = response.headers.get("content-type") || "";
  if (response.status === 404) return notFound();
  if (response.status !== 200 || !type.includes("text/html")) return response;

  const html = absolutizeSeo(await response.text());
  const match = html.match(/rel="canonical" href="([^"]+)"/);
  const canon = match ? match[1] : "";
  if (isHomepageCanonical(canon, pathname)) return notFound();

  const headers = new Headers(response.headers);
  headers.delete("content-length");
  return new Response(html, { status: 200, headers });
}
