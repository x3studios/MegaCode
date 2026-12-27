import { EOL } from "node:os"
import { Effect } from "effect"
import { Global } from "@opencode/util/global"
import { Commands } from "../../commands"
import { Runtime } from "../../../framework/runtime"
import { errorMessage } from "../../../util/error"
import { fetchHealth, gatewayUrl, homeDir, tryReadConfig, type Health } from "./shared"

const handler = Effect.fn("cli.freegrid.status")(function* () {
  const global = yield* Global.Service
  const home = homeDir(global)
  const config = tryReadConfig(home) ?? {}
  const url = `${gatewayUrl(config)}/v1`
  const health = yield* Effect.promise(() => fetchHealth(config))
  if (!health?.ok) {
    process.stdout.write(`FreeGrid is not running (${url})${EOL}`)
    return
  }
  process.stdout.write(renderHealth(health, url) + EOL)
})

export function renderHealth(health: Health, url: string) {
  const lines: string[] = []
  lines.push(
    `FreeGrid ${health.version ?? "?"} at ${health.base_url ?? url} (up ${formatUptime(health.uptime_s ?? 0)})`,
  )
  const stats = health.stats ?? {}
  lines.push(
    `requests: ${stats.total ?? 0} total, ${stats.ok ?? 0} ok, ${stats.failed ?? 0} failed, ` +
      `${stats.failovers ?? 0} failovers, ${stats.jb_applied ?? 0} auto-jb applied`,
  )
  const jb = health.auto_jb
  const profiles = jb?.profiles ?? []
  lines.push(
    `auto-jb: ${jb?.enabled && jb.mode !== "off" ? jb.mode ?? "auto" : "off"} — ${profiles.length} profile(s): ` +
      (profiles.map((profile) => profile.id).join(", ") || "(none)"),
  )
  const warp = health.warp
  lines.push(
    `warp: ${warp?.enabled ? "on" : "off"} — ${warp?.rotations_last_hour ?? 0}/${warp?.max_per_hour ?? 30} rotations last hour` +
      (warp?.last_ip ? `, last ip ${warp.last_ip}` : ""),
  )
  lines.push("pool:")
  for (const [name, pool] of Object.entries(health.pool ?? {})) {
    const slots = pool.slots ?? []
    const summary =
      slots
        .map((slot) => {
          const used = `${slot.id} ${slot.used_today ?? 0}${pool.rpd ? `/${pool.rpd}` : ""}`
          if (!slot.cooldown_s) return used
          return `${used} (cooling ${slot.cooldown_s}s${slot.reason ? `, ${slot.reason}` : ""})`
        })
        .join("; ") || "no slots"
    lines.push(`  ${name.padEnd(14)} ${summary}`)
  }
  lines.push(`aliases: ${Object.keys(health.aliases ?? {}).join(", ") || "(none)"}`)
  return lines.join(EOL)
}

function formatUptime(seconds: number) {
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m${seconds % 60}s`
  return `${Math.floor(seconds / 3600)}h${Math.floor((seconds % 3600) / 60)}m`
}

export default Runtime.handler(Commands.commands.freegrid.commands.status, () =>
  handler().pipe(
    Effect.catch((error) =>
      Effect.sync(() => {
        process.stderr.write(errorMessage(error) + EOL)
        process.exitCode = 1
      }),
    ),
  ),
)
