#!/usr/bin/env node
// Local-only HTTPS stub tile server for the Playwright end-to-end run.
//
// It returns a blank transparent PNG for every /{z}/{x}/{y}.png request using
// a throwaway self-signed certificate. It never proxies or contacts any real
// tile provider. Playwright contexts opt into ignoreHTTPSErrors for this cert.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import https from "node:https";
import os from "node:os";
import path from "node:path";

const port = Number(process.env.STUB_TILE_PORT ?? "3443");
const host = "127.0.0.1";

const BLANK_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "waywise-stub-tiles-"));
const keyPath = path.join(tempDir, "key.pem");
const certPath = path.join(tempDir, "cert.pem");

execFileSync(
  "openssl",
  [
    "req",
    "-x509",
    "-newkey",
    "rsa:2048",
    "-nodes",
    "-keyout",
    keyPath,
    "-out",
    certPath,
    "-days",
    "1",
    "-subj",
    "/CN=127.0.0.1",
    "-addext",
    "subjectAltName=IP:127.0.0.1,DNS:localhost",
  ],
  { stdio: "ignore" },
);

const stats = {
  tileRequests: 0,
  paths: new Set(),
};

function send(res, status, contentType, body, extraHeaders = {}) {
  res.writeHead(status, {
    "Content-Type": contentType,
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": "no-store",
    "Access-Control-Allow-Origin": "*",
    "Cross-Origin-Resource-Policy": "cross-origin",
    ...extraHeaders,
  });
  res.end(body);
}

const server = https.createServer(
  {
    key: fs.readFileSync(keyPath),
    cert: fs.readFileSync(certPath),
  },
  (req, res) => {
    const url = new URL(req.url ?? "/", `https://${host}:${port}`);
    if (url.pathname === "/health") {
      send(res, 200, "text/plain", "ok");
      return;
    }
    if (url.pathname === "/stats") {
      send(
        res,
        200,
        "application/json",
        JSON.stringify({
          tileRequests: stats.tileRequests,
          uniquePaths: stats.paths.size,
        }),
      );
      return;
    }
    if (/^\/\d+\/\d+\/\d+\.png$/.test(url.pathname)) {
      stats.tileRequests += 1;
      stats.paths.add(url.pathname);
      // Inline blank PNG: a real image response, never a redirect or proxy.
      res.writeHead(200, {
        "Content-Type": "image/png",
        "Content-Length": BLANK_PNG.length,
        "Cache-Control": "no-store",
        "Access-Control-Allow-Origin": "*",
        "Cross-Origin-Resource-Policy": "cross-origin",
      });
      res.end(BLANK_PNG);
      return;
    }
    send(res, 404, "text/plain", "not found");
  },
);

function shutdown() {
  server.close(() => {
    try {
      fs.rmSync(tempDir, { recursive: true, force: true });
    } finally {
      process.exit(0);
    }
  });
}

process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);

server.listen(port, host, () => {
  console.log(
    `[stub-tiles] listening on https://${host}:${port} (blank PNG tiles only)`,
  );
});
