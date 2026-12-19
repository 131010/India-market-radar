import express from "express";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
const PORT = Number(process.env.PORT) || 3000;
const HOST = "0.0.0.0";

const ALLOWED_STATIC_FILES = new Set([
  "index.html",
  "feed-health.js",
  "data.json",
  "fundamentals_cache.json",
  "history.csv",
  "nifty500.csv",
  "universe.csv",
]);

app.disable("x-powered-by");

app.get("/health", (_req, res) => {
  res.json({ ok: true });
});

app.get("/", (_req, res) => {
  res.sendFile(path.join(__dirname, "index.html"));
});

app.get("/:file", (req, res, next) => {
  const name = req.params.file;
  if (!ALLOWED_STATIC_FILES.has(name)) {
    return next();
  }
  const fullPath = path.join(__dirname, name);
  if (!fs.existsSync(fullPath)) {
    return res.status(404).end();
  }
  if (name === "data.json") {
    res.setHeader("Cache-Control", "no-store");
  }
  return res.sendFile(fullPath);
});

app.use((req, res) => {
  if (req.method === "GET" && req.accepts("html") && !path.extname(req.path)) {
    return res.sendFile(path.join(__dirname, "index.html"));
  }
  return res.status(404).json({ error: "Not found" });
});

app.listen(PORT, HOST, () => {
  console.log(`Market Radar listening on http://${HOST}:${PORT}`);
});
