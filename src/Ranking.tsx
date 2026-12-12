import { useRef, useState } from "react"
import { ActionIcon, Button, CloseButton, Table, TextInput, Tooltip } from "@mantine/core"
import { ArrowDown, ArrowUp, ChevronRight, ChevronsUpDown, Flame, Search } from "lucide-react"
import { format, impactShares, judgeSources, playerSources, sourceKeys, sourceLabels, type Column, type Player, type Values, type View } from "./views"

const compactLabels: Record<string, string> = {
  burned: "Кол-во",
  negative: "Негат.", positive: "Позит.", neutral: "Нейтр.",
  self: "Свои", random: "Случ.", chosen: "Вруч.", judgeTargeted: "Вруч.", judgeRandom: "Случ.", judgeUnknown: "Неизв.",
}

function Metric({ col, row }: { col: Column; row: Values }) {
  const value = col.read(row)
  const sign = col.style === "deviation" ? -value : value
  const colored = ["money", "net", "decimal", "deviation"].includes(col.style)
  const color = colored ? (sign > 0 ? "gain" : sign < 0 ? "loss" : "zero") : col.style
  const display = <span className={color + (col.style === "net" ? " balance" : "")}>
    {format(value, col.style)}
  </span>
  return <Table.Td className={col.key}>
    {col.tooltip ? <Tooltip label={col.tooltip(row)} events={{ hover: true, focus: true, touch: true }} withArrow>
      {display}
    </Tooltip> : display}
  </Table.Td>
}

function Breakdown({ row, maximum }: { row: Values; maximum: number }) {
  const hint = sourceKeys.map(key => sourceLabels[key] + " " + row[key]).join(" · ")
  return <Table.Td className="breakdown">
    <div className="track" title={hint} role="img" aria-label={hint}>
      {sourceKeys.map(key => <span key={key} className={key} style={{width: 100 * row[key] / maximum + "%"}}/>)}
    </div>
  </Table.Td>
}

type Props = {
  showSources: boolean; showShares: boolean
  players: Player[]; view: View; title: string; query: string; onQueryChange: (value: string) => void
  onPlayer?: (p: Player) => void
}

export function Ranking({ players, view, title, query, onQueryChange, onPlayer, showSources, showShares }: Props) {
  const [sort, setSort] = useState({ key: view.sort, asc: view.sort === "minus" })
  const search = useRef<HTMLInputElement>(null)
  function clear() {
    onQueryChange("")
    search.current?.focus()
  }
  const byName = sort.key === "name"
  const NameDirection = byName ? (sort.asc ? ArrowUp : ArrowDown) : ChevronsUpDown
  const shares = showShares ? impactShares : []
  const { burnGroup } = view
  const field = view.columns.find(c => c.key === sort.key)
    ?? burnGroup?.columns.find(c => c.key === sort.key)
    ?? shares.find(c => c.key === sort.key)
  const sorted = players.map(p => ({ player: p, row: view.row(p) })).sort((a, b) => {
    let diff = a.player.name.localeCompare(b.player.name)
    if (field) {
      const x = field.read(a.row), y = field.read(b.row)
      if (Number.isFinite(x) !== Number.isFinite(y)) return Number.isFinite(x) ? -1 : 1
      diff = x - y
    }
    return (sort.asc ? diff : -diff) || a.player.name.localeCompare(b.player.name)
  })
  const maximum = showSources ? Math.max(1, ...sorted.map(item => item.row.count)) : 1
  const rows = sorted.filter(r => r.player.name.toLowerCase().includes(query.trim().toLowerCase()))
  const sums: Values = {}
  for (const { row } of rows) {
    for (const [k, v] of Object.entries(row)) sums[k] = (sums[k] ?? 0) + v
  }
  function metrics(row: Values, scale: number) {
    return <>
      {showSources && <>
        <Metric col={view.columns[0]} row={row}/>
        {showShares ? shares.map(col => <Metric key={col.key} col={col} row={row}/>)
          : <Breakdown row={row} maximum={scale}/>}
      </>}
      {view.columns.slice(showSources ? 1 : 0).map(col => <Metric key={col.key} col={col} row={row}/>)}
      {burnGroup?.columns.map(col => <Metric key={col.key} col={col} row={row}/>)}
    </>
  }
  const span = showSources || burnGroup ? 2 : 1
  function toggleSort(key: string) {
    setSort({ key, asc: sort.key === key ? !sort.asc : ["minus", "incoming"].includes(key) })
  }
  function header({ key, label, hint }: Column) {
    const active = sort.key === key
    const Direction = active ? (sort.asc ? ArrowUp : ArrowDown) : ChevronsUpDown
    const spansRows = burnGroup ? view.columns.some(col => col.key === key) : key === "count" || key === "self"
    const compact = compactLabels[key]
    return <Table.Th key={key} className={key} rowSpan={spansRows ? span : 1}
      scope="col" aria-sort={active ? (sort.asc ? "ascending" : "descending") : "none"}>
      <button onClick={() => toggleSort(key)}
        aria-label={compact && hint ? hint : label} title={hint || label}>
        {compact ? <><span className="full-label">{label}</span><span className="short-label">{compact}</span></> : label}
        <Direction className="direction" size={14} strokeWidth={active ? 2.6 : 1.8}/>
      </button>
    </Table.Th>
  }
  return <>
    <div className="scroll" role="region" tabIndex={0} aria-label={title}>
      <Table className={showSources ? "stats source-ranking" + (showShares ? " with-shares" : "") : "stats"} tabularNums withRowBorders={false} aria-label={title}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th rowSpan={span} className="rank">#</Table.Th>
            <Table.Th rowSpan={span} className="name" aria-label="Игрок" aria-sort={byName ? (sort.asc ? "ascending" : "descending") : "none"}>
              <div className="name-tools">
                <TextInput ref={search} className="search" size="xs" radius="md" placeholder="Игрок"
                  aria-label={"Поиск игрока · " + title} value={query} onChange={e => onQueryChange(e.currentTarget.value)}
                  onKeyDown={e => { if (e.key === "Escape") clear() }}
                  leftSectionWidth={25} leftSectionPointerEvents="none" leftSection={!query && <Search size={14}/>}
                  rightSectionWidth={24} rightSection={query && <CloseButton size="xs" aria-label="Очистить" onClick={clear}/>}/>
                <ActionIcon size={24} variant="subtle" color="gray" aria-label="Сортировать по имени" title="Сортировать по имени"
                  onClick={() => setSort({ key: "name", asc: !byName || !sort.asc })}>
                  <NameDirection size={15}/>
                </ActionIcon>
              </div>
            </Table.Th>
            {showSources ? <>
              {header(view.columns[0])}
              {showShares
                ? <Table.Th className="share-group" scope="colgroup" colSpan={shares.length}>Доли эффектов</Table.Th>
                : <Table.Th className="breakdown" rowSpan={2}>Источники</Table.Th>}
              {header(view.columns[1])}
              <Table.Th className="player-group" scope="colgroup" colSpan={playerSources.length}>Игроки</Table.Th>
              <Table.Th className="judge-group" scope="colgroup" colSpan={judgeSources.length}>Судья</Table.Th>
            </> : view.columns.map(header)}
            {burnGroup && <Table.Th className="burn-group" scope="colgroup" colSpan={burnGroup.columns.length}>
              <span><Flame size={15} aria-hidden/>{burnGroup.label}</span>
            </Table.Th>}
          </Table.Tr>
          {burnGroup && <Table.Tr>{burnGroup.columns.map(header)}</Table.Tr>}
          {showSources && <Table.Tr>{shares.map(header)}{view.columns.slice(2).map(header)}</Table.Tr>}
        </Table.Thead>
        <Table.Tbody>
          {rows.map(item => <Table.Tr key={item.player.id}>
            <Table.Td className="rank">{sorted.indexOf(item) + 1}</Table.Td>
            <Table.Td className="name">
              {onPlayer ? <button className="player-details" onClick={() => onPlayer(item.player)}>
                {item.player.name}<ChevronRight size={14} aria-hidden/>
              </button> : item.player.name}
            </Table.Td>
            {metrics(item.row, maximum)}
          </Table.Tr>)}
        </Table.Tbody>
        {rows.length > 0 && <Table.Tfoot><Table.Tr>
          <Table.Td className="rank"/>
          <Table.Td className="name">Итого</Table.Td>
          {metrics(sums, Math.max(1, sums.count))}
        </Table.Tr></Table.Tfoot>}
      </Table>
    </div>
    {!rows.length && <div className="notice" role="status">Игрок не найден
      <Button variant="light" onClick={clear}>Сбросить поиск</Button>
    </div>}
  </>
}
