# Timetable Viewer

A web app where students upload a university timetable PDF and instantly see a beautiful interactive weekly schedule grid.

## Run & Operate

- `pnpm --filter @workspace/api-server run dev` — run the API server (port 8080)
- `pnpm --filter @workspace/timetable-app run dev` — run the frontend (port 23512)
- `pnpm run typecheck` — full typecheck across all packages
- `pnpm run build` — typecheck + build all packages
- `pnpm --filter @workspace/api-spec run codegen` — regenerate API hooks and Zod schemas from the OpenAPI spec
- Required env: none (no database needed — stateless PDF extraction)

## Stack

- pnpm workspaces, Node.js 24, TypeScript 5.9
- API: Express 5 + multer (file uploads)
- Frontend: React + Vite, Tailwind CSS, shadcn/ui, Framer Motion, wouter
- PDF extraction: Python 3 + pdfplumber + pandas (spawned as subprocess)
- API codegen: Orval (from OpenAPI spec)
- Build: esbuild (CJS bundle for API)

## Where things live

- `lib/api-spec/openapi.yaml` — OpenAPI contract (source of truth)
- `scripts/extract_timetable.py` — Python PDF extraction script
- `artifacts/api-server/src/routes/timetable.ts` — upload route (spawns Python)
- `artifacts/timetable-app/src/pages/home.tsx` — upload + results page
- `artifacts/timetable-app/src/components/timetable-grid.tsx` — weekly grid UI

## Architecture decisions

- PDF extraction is done in Python (pdfplumber) spawned as a child process from the Node.js API server — Python's table extraction ecosystem is far superior for this use case
- No database needed — the app is stateless; PDF is processed and discarded immediately
- The upload route uses multer for multipart handling and writes the PDF to a temp file, then cleans it up after extraction
- The OpenAPI spec defines only the response schema (not the multipart body) to avoid Orval generating browser-only `File`/`Blob` types in the server-side Zod bundle
- api-zod barrel (`src/index.ts`) exports only from `generated/api` to avoid duplicate name conflicts with the generated types barrel

## Product

- Drag-and-drop or click-to-upload a timetable PDF
- Python extracts class entries (unit code, title, venue, lecturer, day, time slot)
- Results displayed as a color-coded weekly grid organized by day and time
- Shows total classes found and duplicates removed
- Reset to upload another file

## User preferences

_Populate as you build — explicit user instructions worth remembering across sessions._

## Gotchas

- After changing `openapi.yaml`, always run `pnpm --filter @workspace/api-spec run codegen` before building
- The codegen overwrites `lib/api-zod/src/index.ts` on each run — do not edit it manually
- Do not add `format: binary` fields to the OpenAPI spec (causes `File`/`Blob` TS errors in the Zod bundle)
- Python script path is resolved using `path.dirname(fileURLToPath(import.meta.url))` (NOT `process.cwd()`), because `cwd` differs between dev and production. In prod the server runs from `/home/`, so `import.meta.url` → `dist/` → `../../../scripts` is the only reliable approach.

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
