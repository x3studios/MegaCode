import {
  closeSync,
  copyFileSync,
  cpSync,
  existsSync,
  mkdirSync,
  openSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from "node:fs"
import path from "node:path"
import { Effect } from "effect"
import { Global } from "@opencode/util/global"

export const ASSET_FILES = ["freegrid.py", "warp_rotate.py", "freegrid.json", "README.md"]
export const ASSET_DIRS = ["auto-jb"]
export const PROVIDER_ID = "freegrid"
// v2 provider packages are addressed with the `aisdk:` prefix; without it Core loads them as native entrypoints.
export const PROVIDER_PACKAGE = "aisdk:@ai-sdk/openai-compatible"
export const DEFAULT_HOST = "127.0.0.1"
export const DEFAULT_PORT = 8787

export type FreeGridConfig = {
  host?: string
  port?: number
  log_file?: string | null
  aliases?: Record<string, string[]>
  providers?: Record<string, { base_url?: string; keys?: string[]; keyless?: boolean; rpd?: number }>
  auto_jb?: { enabled?: boolean; mode?: string; dir?: string; catalog?: string }
  warp?: { enabled?: boolean; max_per_hour?: number }
  [key: string]: unknown
}

export type Health = {
  ok?: boolean
  version?: string
  uptime_s?: number
  base_url?: string
  stats?: { total?: number; ok?: number; failed?: number; failovers?: number; jb_applied?: number }
  pool?: Record<
    string,
    {
      rpd?: number | null
      slots?: { id: string; used_today?: number; cooldown_s?: number; reason?: string | null }[]
    }
  >
  aliases?: Record<string, string[]>
  auto_jb?: {
    enabled?: boolean
    mode?: string
    applied?: number
    profiles?: { id: string; name?: string; scope?: string; match?: string[] }[]
  }
  warp?: { enabled?: boolean; rotations_last_hour?: number; max_per_hour?: number; last_ip?: string | null }
  models?: string[]
}

export type CatalogProfile = {
  id: string
  name?: string
  description?: string
  scope?: string
  match?: string[]
  file?: string
}

export type Catalog = {
  updated?: string
  profiles: CatalogProfile[]
}

const MODEL_LABELS: Record<string, string> = {
  larpcode: "LarpCode (DeepSeek V4.1 Flash Free + Big Pickle)",
  deepseek: "DeepSeek (free pool)",
  "big-pickle": "Big Pickle (free pool)",
  gemini: "Gemini (free pool)",
  claude: "Claude (free pool)",
  gpt: "GPT (free pool)",
  llama: "Llama (free pool)",
  top: "Top free pool",
  free: "Any free model",
}

export function homeDir(global: Global.Interface) {
  const override = process.env.MEGACODE_FREEGRID_HOME
  return override?.trim() ? path.resolve(override) : path.join(global.config, "freegrid")
}

function isAssetsDir(dir: string) {
  return existsSync(path.join(dir, "freegrid.py")) && existsSync(path.join(dir, "freegrid.json"))
}

// Assets ship beside the source tree and beside the repo root, so walk up from both the executable and the cwd.
export function findAssets(): string | undefined {
  const override = process.env.MEGACODE_FREEGRID_SOURCE
  if (override?.trim() && isAssetsDir(override)) return path.resolve(override)
  for (const root of [path.dirname(process.execPath), process.cwd()]) {
    let current = path.resolve(root)
    for (let depth = 0; depth < 9; depth++) {
      const direct = path.join(current, "freegrid")
      if (isAssetsDir(direct)) return direct
      const parent = path.dirname(current)
      if (parent === current) break
      current = parent
    }
  }
  return undefined
}

export function installAssets(home: string, source: string) {
  mkdirSync(home, { recursive: true })
  const copied: string[] = []
  for (const file of ASSET_FILES) {
    const from = path.join(source, file)
    if (!existsSync(from)) continue
    const to = path.join(home, file)
    if (file === "freegrid.json" && existsSync(to)) {
      copied.push(`${file} (kept existing)`)
      continue
    }
    copyFileSync(from, to)
    copied.push(file)
  }
  for (const dir of ASSET_DIRS) {
    const from = path.join(source, dir)
    if (!existsSync(from)) continue
    cpSync(from, path.join(home, dir), { recursive: true, force: true })
    copied.push(`${dir}/`)
  }
  return copied
}

export const ensureAssets = Effect.fn("cli.freegrid.ensureAssets")(function* (global: Global.Interface) {
  const home = homeDir(global)
  if (existsSync(path.join(home, "freegrid.py"))) return { home, installed: [] as string[] }
  const source = findAssets()
  if (!source) {
    return yield* Effect.fail(
      new Error("FreeGrid assets not found: set MEGACODE_FREEGRID_SOURCE to the folder holding freegrid.py"),
    )
  }
  return { home, installed: installAssets(home, source) }
})

export function tryReadConfig(home: string): FreeGridConfig | undefined {
  const file = path.join(home, "freegrid.json")
  if (!existsSync(file)) return {}
  try {
    const parsed: unknown = JSON.parse(readFileSync(file, "utf8"))
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return undefined
    return parsed as FreeGridConfig
  } catch {
    return undefined
  }
}

export function gatewayUrl(config: FreeGridConfig) {
  return `http://${config.host ?? DEFAULT_HOST}:${config.port ?? DEFAULT_PORT}`
}

export function stateDir(home: string) {
  return path.join(home, "state")
}

export function pidFile(home: string) {
  return path.join(stateDir(home), "freegrid.pid")
}

export function logPath(home: string, config: FreeGridConfig) {
  return path.join(stateDir(home), config.log_file || "freegrid.log")
}

export function startupLogPath(home: string) {
  return path.join(stateDir(home), "startup.err")
}

export function readPid(home: string): number | undefined {
  const file = pidFile(home)
  if (!existsSync(file)) return undefined
  const pid = Number.parseInt(readFileSync(file, "utf8").trim(), 10)
  return Number.isFinite(pid) && pid > 0 ? pid : undefined
}

export function isProcessAlive(pid: number) {
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

export function removePidFile(home: string) {
  rmSync(pidFile(home), { force: true })
}

export function clearStartupLog(home: string) {
  mkdirSync(stateDir(home), { recursive: true })
  writeFileSync(startupLogPath(home), "", "utf8")
}

export function openStartupLog(home: string, flags: "a" | "w") {
  mkdirSync(stateDir(home), { recursive: true })
  return openSync(startupLogPath(home), flags)
}

export function closeFd(fd: number) {
  closeSync(fd)
}

export async function fetchHealth(config: FreeGridConfig): Promise<Health | undefined> {
  const response = await fetch(`${gatewayUrl(config)}/health`, { signal: AbortSignal.timeout(1500) }).catch(
    () => undefined,
  )
  if (!response?.ok) return undefined
  const body = (await response.json().catch(() => undefined)) as Health | undefined
  return body?.ok ? body : undefined
}

export function sleep(ms: number) {
  return new Promise<void>((resolve) => setTimeout(resolve, ms))
}

export function tailLines(file: string, count: number) {
  if (!existsSync(file)) return ""
  const all = readFileSync(file, "utf8").replace(/\r\n/g, "\n").trimEnd().split("\n")
  return all.slice(-Math.max(1, count)).join("\n")
}

export function pythonBinary(): string | undefined {
  return Bun.which("python") ?? Bun.which("python3") ?? undefined
}

export function loadCatalog(dir: string): Catalog {
  const catalogFile = path.join(dir, "catalog.json")
  if (existsSync(catalogFile)) {
    try {
      const parsed: unknown = JSON.parse(readFileSync(catalogFile, "utf8"))
      if (typeof parsed === "object" && parsed !== null && Array.isArray((parsed as Catalog).profiles)) {
        const catalog = parsed as Catalog
        return { updated: catalog.updated, profiles: catalog.profiles.filter(isProfile) }
      }
    } catch {
      // fall through to loose files so a broken catalog still leaves usable drop-ins
    }
  }
  const profiles: CatalogProfile[] = []
  for (const entry of readdirNames(dir)) {
    if (!entry.toLowerCase().endsWith(".md") || entry.toLowerCase().startsWith("readme")) continue
    const stem = entry.replace(/\.md$/i, "")
    profiles.push({ id: stem, name: stem, scope: "model", match: [stem], file: entry })
  }
  return { profiles }
}

function isProfile(value: unknown): value is CatalogProfile {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as CatalogProfile).id === "string" &&
    (value as CatalogProfile).id.length > 0
  )
}

function readdirNames(dir: string) {
  if (!existsSync(dir)) return [] as string[]
  return readdirSync(dir)
}

export function providerEntry(config: FreeGridConfig) {
  const aliases = Object.keys(config.aliases ?? {})
  const ids = aliases.length > 0 ? aliases : Object.keys(MODEL_LABELS)
  const models: Record<string, { name: string }> = {}
  for (const id of ids) models[id] = { name: MODEL_LABELS[id] ?? id }
  return {
    name: "FreeGrid",
    package: PROVIDER_PACKAGE,
    settings: { baseURL: `${gatewayUrl(config)}/v1`, apiKey: "freegrid" },
    models,
  }
}

export type MergeResult =
  | { readonly status: "written"; readonly file: string; readonly models: string[] }
  | { readonly status: "unparseable"; readonly file: string; readonly snippetFile: string }
  | { readonly status: "failed"; readonly file: string; readonly reason: string }

export function mergeProviderConfig(configDir: string, config: FreeGridConfig, fallbackDir: string): MergeResult {
  const json = path.join(configDir, "opencode.json")
  const jsonc = path.join(configDir, "opencode.jsonc")
  const file = existsSync(json) ? json : existsSync(jsonc) ? jsonc : json
  const entry = providerEntry(config)
  const snippetFile = path.join(fallbackDir, "provider-snippet.json")
  let document: Record<string, unknown> = {}
  if (existsSync(file)) {
    let parsed: unknown
    try {
      parsed = JSON.parse(readFileSync(file, "utf8"))
    } catch {
      parsed = undefined
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      mkdirSync(fallbackDir, { recursive: true })
      writeFileSync(snippetFile, JSON.stringify({ providers: { [PROVIDER_ID]: entry } }, null, 2) + "\n", "utf8")
      return { status: "unparseable", file, snippetFile }
    }
    document = parsed as Record<string, unknown>
  }
  const existing = document.providers
  const providers: Record<string, unknown> =
    typeof existing === "object" && existing !== null && !Array.isArray(existing)
      ? { ...(existing as Record<string, unknown>) }
      : {}
  providers[PROVIDER_ID] = entry
  document.providers = providers
  try {
    mkdirSync(path.dirname(file), { recursive: true })
    writeFileSync(file, JSON.stringify(document, null, 2) + "\n", "utf8")
  } catch (error) {
    return { status: "failed", file, reason: error instanceof Error ? error.message : String(error) }
  }
  return { status: "written", file, models: Object.keys(entry.models) }
}
