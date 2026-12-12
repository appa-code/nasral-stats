import { useState } from "react"
import { Popover, Tooltip, usePopoverContext } from "@mantine/core"
import { format, type Stats } from "./views"

const shortNames: Record<string, string> = {
  AlinaRinRin: "Alina", Arrowwoods: "Arrow", Charmy_Games: "Charmy", Dawgonosik: "Dawg",
  GladValakas: "Glad", KarmikKoala: "Karmik", Maddyson: "Maddy", melharucos: "Mel",
  nenormova: "Neno", ozon689games3: "Ozon", ViktorZu: "Viktor", VJLinktopgamer: "VJLink",
}

type MatrixProps = { stats: Stats; mode: number }
type Cell = [number, number]
type EffectTotals = { count: number; blocked: number; minus: number }

export function Matrix(props: MatrixProps) {
  const [selected, setSelected] = useState<Cell>()
  return <Popover opened={!!selected} onDismiss={() => setSelected(undefined)}
    position="top" withArrow shadow="md" radius="md" offset={10}>
    <MatrixTable {...props} selected={selected} onSelect={setSelected}/>
  </Popover>
}

function MatrixTable({ stats, mode, selected, onSelect }: MatrixProps & {
  selected?: Cell; onSelect: (cell?: Cell) => void
}) {
  const { reference, getTargetId, getDropdownId } = usePopoverContext()
  const [hovered, setHovered] = useState<Cell>()
  const highlighted = hovered ?? selected
  const players = [...stats.players].sort((a, b) => a.name.localeCompare(b.name))
  const losses = mode === 3
  const cells = players.map(() => players.map(() => ({
    value: 0, count: 0, blocked: 0, effects: new Map<string, EffectTotals>(),
  })))
  const order = new Map(players.map((player, index) => [player.id, index]))
  for (const a of stats.attacks) {
    if (!a.source || (mode === 1 && a.pick !== "chosen") || (mode === 2 && a.pick !== "random")) continue
    const cell = cells[order.get(a.source)!][order.get(a.target)!]
    cell.value += losses ? -a.minus : a.count
    cell.blocked += a.blocked
    cell.count += a.count
    const effect = cell.effects.get(a.effect) ?? { count: 0, blocked: 0, minus: 0 }
    effect.count += a.count
    effect.blocked += a.blocked
    effect.minus += a.minus
    cell.effects.set(a.effect, effect)
  }
  const maximum = Math.max(1, ...cells.flat().map(c => c.value))
  const totals = players.map((_, j) => cells.reduce((sum, row) => sum + row[j].value, 0))
  const sum = (values: number[]) => values.reduce((a, b) => a + b, 0)
  const show = (v: number) => losses ? format(-v, "money") : v
  const describe = (i: number, j: number) => {
    const cell = cells[i][j]
    return players[i].name + " → " + players[j].name + " · атак " + cell.count + " · отбито " + cell.blocked
      + (losses ? " · крон " + show(cell.value) : "")
  }
  const detail = selected && cells[selected[0]][selected[1]]
  return <>
    {selected && detail && <Popover.Dropdown className="matrix-popover">
      <strong>{players[selected[0]].name} <span>→</span> {players[selected[1]].name}</strong>
      <dl>
        <div><dt>Атак</dt><dd>{detail.count}</dd></div>
        <div><dt>Отбито</dt><dd>{detail.blocked}</dd></div>
        <div><dt>Дошло</dt><dd>{detail.count - detail.blocked}</dd></div>
        {losses && <div><dt>Кроны</dt><dd>{show(detail.value)}</dd></div>}
      </dl>
      {detail.count > 0 && <ul className="attack-effects">
        {[...detail.effects].sort((a, b) => b[1].count - a[1].count).map(([name, effect]) =>
          <li key={name}>
            <span>{name}
              {effect.blocked > 0 && <small>Отбито {effect.blocked} из {effect.count}</small>}
            </span>
            {losses && effect.minus < 0 && <span className="loss">{format(effect.minus, "money")} крон</span>}
            <b>×{effect.count}</b>
          </li>)}
      </ul>}
    </Popover.Dropdown>}
    <div className="scroll map-scroll" tabIndex={0} role="region" aria-label="Матрица атак игроков"
      onKeyDown={e => { if (e.key === "Escape" || e.key === "Tab") onSelect() }}>
      <table className="matrix">
        <thead><tr>
          <th className="name">От кого ↓ / Кому →</th>
          {players.map((p, j) => <th key={p.id} scope="col" className={highlighted?.[1] === j ? "marked" : ""}>
            <Tooltip label={p.name} withArrow events={{ hover: true, focus: true, touch: true }}>
              <span tabIndex={0} aria-label={p.name}>{shortNames[p.name] ?? p.name}</span>
            </Tooltip>
          </th>)}
          <th>Итого</th>
        </tr></thead>
        <tbody>
          {players.map((p, i) => <tr key={p.id}>
            <th scope="row" className={"name" + (highlighted?.[0] === i ? " marked" : "")}>{p.name}</th>
            {cells[i].map(({ value }, j) => {
              const isSelected = selected?.[0] === i && selected[1] === j
              const intensity = Math.ceil(5 * value / maximum)
              const inCross = hovered?.[0] === i || hovered?.[1] === j
              return <td key={players[j].id} className={inCross ? "highlight" : undefined}
                onPointerEnter={e => { if (e.pointerType === "mouse") setHovered([i, j]) }}
                onPointerLeave={() => setHovered(undefined)}>
                {i === j ? <span className="diagonal">—</span> :
                  <button className={"heat heat-" + intensity} aria-label={describe(i, j)}
                    aria-haspopup="dialog" aria-expanded={isSelected}
                    id={isSelected ? getTargetId() : undefined} aria-controls={isSelected ? getDropdownId() : undefined}
                    onClick={e => {
                      reference(e.currentTarget)
                      onSelect(isSelected ? undefined : [i, j])
                    }}>
                    {show(value)}
                  </button>}
              </td>
            })}
            <td className="sum">{show(sum(cells[i].map(c => c.value)))}</td>
          </tr>)}
        </tbody>
        <tfoot><tr>
          <th className="name">Итого</th>
          {totals.map((v, j) => <td key={j}>{show(v)}</td>)}
          <td>{show(sum(totals))}</td>
        </tr></tfoot>
      </table>
    </div>
  </>
}
