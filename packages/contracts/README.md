# packages/contracts

Generated contract types and schemas derived from the FastAPI API.

- `schema/openapi.json`: FastAPI OpenAPI schema.
- `schema/realtime.json`: JSON Schema for every realtime WebSocket message
  from `apps/api/app/route_control/schemas.py` and the control messages in
  `apps/api/app/realtime_schemas.py`.
- `generated/openapi.d.ts`: TypeScript types from `openapi-typescript`.
- `generated/realtime.d.ts`: TypeScript types from `json-schema-to-typescript`.

Regenerate everything from `apps/web`:

```bash
npm run contracts
```

This runs `apps/api`'s `python -m scripts.export_contracts` and then the
TypeScript generators. The generated files are committed; CI regenerates them
and fails if `git status` shows any drift.
