#!/usr/bin/env node
// Regenerate packages/contracts from the FastAPI app and Pydantic realtime models.
// Run from apps/web with `npm run contracts`.

import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { compile } from "json-schema-to-typescript";
import openapiTS, { astToString } from "openapi-typescript";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(scriptDir, "..");
const repoRoot = path.resolve(webRoot, "../..");
const apiRoot = path.join(repoRoot, "apps/api");
const contractsRoot = path.join(repoRoot, "packages/contracts");
const schemaDir = path.join(contractsRoot, "schema");
const generatedDir = path.join(contractsRoot, "generated");

const venvPython = path.join(apiRoot, ".venv/bin/python");
const python =
  process.env.PYTHON || (existsSync(venvPython) ? venvPython : "python3");

const exported = spawnSync(python, ["-m", "scripts.export_contracts"], {
  cwd: apiRoot,
  stdio: "inherit",
});
if (exported.error) {
  console.error(exported.error);
  process.exit(1);
}
if (exported.status !== 0) {
  process.exit(exported.status ?? 1);
}

mkdirSync(generatedDir, { recursive: true });

const openapiPath = path.join(schemaDir, "openapi.json");
const openapiAst = await openapiTS(pathToFileURL(openapiPath));
writeFileSync(
  path.join(generatedDir, "openapi.d.ts"),
  astToString(openapiAst),
  "utf8",
);

const realtimeSchemaPath = path.join(schemaDir, "realtime.json");
const realtimeSchema = JSON.parse(readFileSync(realtimeSchemaPath, "utf8"));
const realtimeTypes = await compile(
  realtimeSchema,
  "WaywiseRealtimeMessages",
  {
    bannerComment:
      "/* eslint-disable */\n/**\n * Generated from packages/contracts/schema/realtime.json.\n * Do not edit by hand. Run `npm run contracts` in apps/web.\n */",
  },
);
writeFileSync(
  path.join(generatedDir, "realtime.d.ts"),
  realtimeTypes,
  "utf8",
);

console.log(
  "wrote packages/contracts/generated/openapi.d.ts and realtime.d.ts",
);
