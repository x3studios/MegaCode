import { EOL } from "node:os"
import { existsSync, readFileSync } from "node:fs"
import path from "node:path"
import { Effect, Option } from "effect"
import { Global } from "@opencode/util/global"
import { Commands } from "../../commands"
import { Runtime } from "../../../framework/runtime"
import { errorMessage } from "../../../util/error"
import { findAssets, homeDir, loadCatalog, tryReadConfig, type CatalogProfile } from "./shared"

function profileDir(home: string) {
  const installed = path.join(home, "auto-jb")
  if (existsSync(installed)) return installed
  const source = findAssets()
  return source ? path.join(source, "auto-jb") : undefined
}

function renderList(dir: string, profiles: CatalogProfile[], updated: string | undefined, configMode: string) {
  const lines = [
    `Auto JB catalog: ${dir}` +
      (updated ? ` (updated ${updated})` : "") +
      ` — mode ${configMode}, ${profiles.length} profile(s)`,
  ]
  for (const profile of profiles) {
    const match = profile.match?.length ? ` match=[${profile.match.join(", ")}]` : ""
    lines.push(`  ${(profile.id ?? "").padEnd(28)} ${(profile.scope ?? "model").padEnd(9)} file=${profile.file ?? "?"}${match}`)
    if (profile.name) lines.push(`      ${profile.name}${profile.description ? ` — ${profile.description}` : ""}`)
  }
  if (profiles.length === 0) lines.push("  (no profiles found)")
  lines.push("Print one profile with: megacode freegrid jb <id>")
  return lines.join(EOL)
}

const handler = Effect.fn("cli.freegrid.jb")(function* (
  input: Runtime.Input<typeof Commands.commands.freegrid.commands.jb>,
) {
  const global = yield* Global.Service
  const home = homeDir(global)
  const dir = profileDir(home)
  if (!dir) return yield* Effect.fail(new Error("Auto JB catalog not found; run: megacode freegrid install"))
  const catalog = loadCatalog(dir)
  const config = tryReadConfig(home) ?? {}
  const mode = config.auto_jb?.enabled === false ? "off" : (config.auto_jb?.mode ?? "auto")

  const requested = Option.getOrUndefined(input.id)
  if (requested === undefined) {
    process.stdout.write(renderList(dir, catalog.profiles, catalog.updated, mode) + EOL)
    return
  }

  const key = requested.toLowerCase().replace(/\.md$/i, "")
  const profile = catalog.profiles.find((item) => {
    const id = item.id.toLowerCase()
    const file = (item.file ?? "").toLowerCase().replace(/\.md$/i, "")
    return id === key || file === key || (item.name ?? "").toLowerCase() === key
  })
  const fileName = profile?.file ?? (existsSync(path.join(dir, `${key}.md`)) ? `${key}.md` : undefined)
  if (!profile && !fileName) {
    const available = catalog.profiles.map((item) => item.id).join(", ") || "(none)"
    return yield* Effect.fail(new Error(`Auto JB profile "${requested}" not found. Available: ${available}`))
  }
  const file = path.join(dir, fileName ?? `${profile?.id}.md`)
  if (!existsSync(file)) return yield* Effect.fail(new Error(`Auto JB profile file is missing: ${file}`))
  const text = readFileSync(file, "utf8")
  process.stdout.write(text.endsWith("\n") ? text : text + EOL)
})

export default Runtime.handler(Commands.commands.freegrid.commands.jb, (input) =>
  handler(input).pipe(
    Effect.catch((error) =>
      Effect.sync(() => {
        process.stderr.write(errorMessage(error) + EOL)
        process.exitCode = 1
      }),
    ),
  ),
)
