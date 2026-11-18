import { NextResponse, type NextRequest } from "next/server";

/*
  Content-Security-Policy with a per-request nonce (fixes ZAP 10038 and, via
  frame-ancestors, 10020). Next.js reads the CSP from the request headers and puts
  the nonce on its own inline scripts; layout.tsx puts it on the theme script.
  A nonce rather than 'unsafe-inline', which ZAP rates as Medium in its own right.
*/
export function middleware(req: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const dev = process.env.NODE_ENV === "development";
  const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
  const csp = [
    "default-src 'self'",
    // Dev only: React Refresh needs eval, and dev CSS arrives as <style> tags.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    dev ? "style-src 'self' 'unsafe-inline'" : `style-src 'self' 'nonce-${nonce}'`,
    // Framer Motion and the charts set style="" attributes; attributes cannot run code.
    "style-src-attr 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src 'self' ${api}${dev ? " ws:" : ""}`,
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
  ].join("; ");

  const headers = new Headers(req.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  const res = NextResponse.next({ request: { headers } });
  res.headers.set("Content-Security-Policy", csp);
  return res;
}

// Pages only; static assets get the plain headers from next.config.mjs.
export const config = { matcher: "/((?!_next/static|_next/image|favicon.ico).*)" };
