import { Dice5, LayoutGrid, Swords, Scale, Grid3X3, ChartNoAxesColumn } from "lucide-react"

export const sections = {
  summary: { name: "Источники", icon: LayoutGrid },
  luck: { name: "Броски", icon: Dice5 },
  impact: { name: "Последствия", icon: ChartNoAxesColumn },
  matrix: { name: "Атаки игроков", icon: Grid3X3 },
  judge: { name: "Судья", icon: Scale },
  tournaments: { name: "Турниры", icon: Swords },
}
export type Page = keyof typeof sections
export const sourceLabels = {
  self: "Свои кости", random: "Игроки · случайно", chosen: "Игроки · вручную",
  judgeTargeted: "Судья · вручную", judgeRandom: "Судья · случайно",
  judgeGlobal: "Судья · массовые", judgeUnknown: "Судья · выбор цели неизвестен",
}
export const playerSources = ["random", "chosen"] as const
export const judgeSources = ["judgeRandom", "judgeTargeted", "judgeUnknown"] as const
export const sourceKeys = ["self", ...playerSources, ...judgeSources] as const
const sourceHeaders: Record<typeof sourceKeys[number], string> = {
  self: "Свои кости", random: "Случайно", chosen: "Вручную",
  judgeTargeted: "Вручную", judgeRandom: "Случайно", judgeUnknown: "Неизвестно",
}
export const groups = {
  money: "Кроны", difficulty: "Сложность игры", dice: "Кости и лимиты",
  removal: "Снятие эффектов", auction: "Аукцион", bonus: "Отключение бонусов",
  help: "Помощь в игре", protection: "Защита", upgrade: "Усиления и копии",
  challenge: "Мини-игры и задания", global: "Общие события", other: "Прочее",
}
export const statuses = {
  applied: "Сработало", immediate: "Мгновенный эффект", activated: "Активировано", burned: "Сгорело",
  pending: "В ожидании", unknown: "Исход неизвестен",
}
export const impactLabels = { negative: "Негативные", positive: "Позитивные", neutral: "Нейтральные" }
export type Impact = keyof typeof impactLabels
export type Filter = "all" | Exclude<Impact, "neutral">
const allOption = { value: "all", label: "Все" }
const negativeOption = { value: "negative", label: impactLabels.negative }
const positiveOption = { value: "positive", label: impactLabels.positive }
export const filterOptions = [allOption, negativeOption, positiveOption]
export const consequenceOptions = [allOption, positiveOption, negativeOption]
type Effect = {
  impact: Impact; gain: number; name: string; source: keyof typeof sourceLabels; status: keyof typeof statuses; group: keyof typeof groups; n: number; loss: number
}
type Counts = Record<Impact, number>
type Money = { plus: number; minus: number }
type Rolls = Counts & { count: number }
export type Outcome = "played" | "burned" | "pending" | "unknown"
export type UsageEntry = { name: string; outcome: Outcome; reason: string; lost_to?: string; n: number }
export type Player = Counts & {
  id: number; name: string
  effects: Effect[]; protected: number; removals: { cause: Impact; target: Impact; n: number }[]
  usage: Record<keyof Counts, UsageEntry[]>
  duels: Money & { records: number; defended: number; losses: number; protected: number }
  luck: { rolled: Rolls }
}

export type Attack = {
  effect: string; minus: number
  source: number; target: number; pick: "chosen" | "random" | "judge" | "global"
  count: number; blocked: number
}
export type Stats = { updatedAt: string; players: Player[]; attacks: Attack[]; duelCount: number }
export type Values = Record<string, number>
type Style = "count" | "positive" | "negative" | "money" | "net" | "percent" | "decimal" | "deviation"
export type Column = {
  key: string; label: string; style: Style; read: (row: Values) => number; hint?: string
  tooltip?: (row: Values) => string
}
function col(key: string, label: string, style: Style = "count", hint?: string): Column {
  return { key, label, style, read: row => row[key], hint }
}
function ratio(key: string, label: string, numerator: string, denominator: string, style: Style = "percent"): Column {
  return { key, label, style, read: row => row[denominator] ? row[numerator] / row[denominator] : NaN }
}
export const impactShares: Column[] = (["negative", "positive", "neutral"] as const).map(type => ({
  ...ratio(type, impactLabels[type], type, "count"),
  hint: impactLabels[type] + " эффекты, доля от общего числа",
  tooltip: row => impactLabels[type] + " · " + format(row[type], "count") + " из " + format(row.count, "count"),
}))
const crowns = [col("plus", "Кроны +", "money"), col("minus", "Кроны −", "money"), col("net", "Баланс крон", "net")]
const net = (m: Money) => m.plus + m.minus

export const modes = {
  summary: ["Получено", "Сработало"],
  luck: [],
  impact: [],
  matrix: ["Все", "Вручную", "Случайно", "Потери крон"],
  judge: [],
  tournaments: [],
}
export const titles = {
  summary: "Эффекты по источникам", luck: "Результаты обычных бросков",
  impact: "Последствия эффектов", matrix: "Атаки между игроками",
  judge: "Личные эффекты судьи", tournaments: "Рыцарские турниры",
} satisfies Record<Page, string>

function burned(p: Player, type: Impact) {
  return p.usage[type].reduce((n, item) => n + (item.outcome === "burned" ? item.n : 0), 0)
}
export function overviewEntries(p: Player, filter: Filter, confirmed = false) {
  return p.effects.filter(e => e.source !== "judgeGlobal" && (filter === "all" || e.impact === filter)
    && (!confirmed || e.status === "applied"))
}

function sources(entries: Effect[]) {
  const values: Values = { count: 0, self: 0, random: 0, chosen: 0, judgeRandom: 0, judgeTargeted: 0, judgeUnknown: 0,
    negative: 0, positive: 0, neutral: 0 }
  for (const e of entries) {
    values[e.source] += e.n
    values[e.impact] += e.n
    values.count += e.n
  }
  return values
}

export function judgeEntries(p: Player) {
  return p.effects.filter(e => judgeSources.some(key => key === e.source))
}

function judgeView(): View {
  return {
    columns: [
      col("count", "Всего"),
      ...judgeSources.map(key => col(key, sourceHeaders[key], "count", sourceLabels[key])),
      col("positive", "Позитивных", "positive"), col("negative", "Негативных", "negative"),
      { ...ratio("negRate", "% негатива", "negative", "count"),
        tooltip: row => row.count ? `Негативных — ${row.negative} из ${row.count}` : "Нет полученных эффектов" },
    ],
    sort: "count",
    row: p => sources(judgeEntries(p)),
    note: "В «Всего» входят и нейтральные эффекты. Долю негатива считаем от всех личных эффектов судьи в строке. Нажмите на имя игрока, чтобы увидеть список.",
  }
}

export function consequenceEntries(p: Player, filter: Filter) {
  return filter === "all" ? p.effects : p.effects.filter(e => e.impact === filter)
}

function consequences(p: Player, filter: Filter) {
  const values = {
    plus: 0, minus: 0, net: 0, easiest: 0, difficulty: 0, dice: 0, removed: 0, cleansed: 0,
    auction: 0, bonus: 0, help: 0, upgrade: 0, protected: filter === "negative" ? 0 : p.protected,
  }
  for (const e of consequenceEntries(p, filter)) {
    values.plus += e.gain
    values.minus += e.loss
    const applied = e.status === "applied"
    const activated = applied || e.status === "activated"
    if (e.group === "difficulty" && activated) {
      if (e.impact === "positive") values.easiest += e.n
      if (e.impact === "negative") values.difficulty += e.n
    }
    if (e.group === "auction" && (e.impact === "negative" || activated)) values.auction += e.n
    if (e.group === "dice" && (applied || e.status === "immediate")) values.dice += e.n
    if (e.group === "help" && activated) values.help += e.n
    if ((e.group === "bonus" || e.group === "upgrade") && applied) values[e.group] += e.n
  }
  for (const r of p.removals) {
    if (filter !== "all" && r.cause !== filter) continue
    if (r.target === "positive") values.removed += r.n
    if (r.target === "negative") values.cleansed += r.n
  }
  values.net = net(values)
  return values
}

function consequenceView(filter: Filter): View {
  const row = (p: Player) => consequences(p, filter)
  const easiest = col("easiest", "Мин. сложность", "count", "Активации «Грома»")
  const difficulty = col("difficulty", "Макс. сложность", "count", "Активации «Интоксикации»")
  const removed = col("removed", "Снято плюсов", "negative", "Удалённые позитивные эффекты")
  const cleansed = col("cleansed", "Снято минусов", "positive", "Удалённые негативные эффекты")
  const blocked = col("protected", "Отбито", "positive", "Сколько входящих эффектов заблокировала защита")
  const dice = col("dice", "Кости и лимиты", "count", "Изменения бросков и лимита гнусностей")
  if (filter === "positive") return {
    columns: [crowns[0], easiest, col("help", "Помощь", "count", "Активации подсказок и совместной игры"),
      col("auction", "Аукцион", "count", "Активации «Аарда» и билета на просмотровый аукцион"),
      dice, cleansed, blocked, col("upgrade", "Усиления", "count", "Срабатывания «Продвинутой алхимии»")],
    sort: "plus", row,
    note: "Кроны — прямые начисления. Для сложности, помощи и аукциона считаем активации. Защита может снять эффект или заблокировать его при получении.",
  }
  if (filter === "negative") return {
    columns: [crowns[1], difficulty, dice, removed,
      col("auction", "Аукцион", "count", "Сколько раз получен «Хламовник»"),
      col("bonus", "Блокировки бонусов", "count", "Срабатывания эффектов, мешающих применить бонус")],
    sort: "minus", row,
    note: "Кроны — прямые списания. Для сложности учитываем активации «Интоксикации», для аукциона — количество полученных эффектов «Хламовник».",
  }
  return {
    columns: [...crowns, easiest, difficulty, removed, cleansed, blocked],
    sort: "net", row,
    note: "Все типы эффектов, включая нейтральные. Кроны считаем у получателя. В столбцах сложности указано число активаций.",
  }
}

export type View = {
  burnGroup?: { label: string; columns: Column[] }
  columns: Column[]; sort: string; row: (p: Player) => Values; note: string
}

export function buildView(page: Exclude<Page, "matrix">, mode: number, stats: Stats, filter: Filter): View {
  switch (page) {
    case "summary":
      return {
        columns: [col("count", "Всего"), ...sourceKeys.map(key => col(key, sourceHeaders[key], "count", sourceLabels[key]))],
        sort: "count", row: p => sources(overviewEntries(p, filter, mode === 1)),
        note: (mode ? "Каждый эффект с подтверждённым срабатыванием учитываем один раз." : "Заблокированные атаки исключены.")
          + " Массовые события не учитываем. Нажмите на имя игрока, чтобы увидеть подробности.",
      }
    case "luck": {
      const type = filter === "negative" ? "негативных" : "позитивных"
      const tooltip = (row: Values) => `Сгорело ${row.burned} из ${row.received} ${type} эффектов`
      const burnGroup = {
        label: "Сгорело " + type,
        columns: [
          { ...col("burned", "Количество"), tooltip },
          { ...ratio("burnRate", "Доля", "burned", "received"), tooltip, hint: "Доля от всех полученных " + type + " эффектов" },
        ],
      }
      if (filter !== "all") return {
        columns: [col("count", "Броски"), col(filter, impactLabels[filter], filter),
          ratio("share", "Доля в бросках", filter, "count"), col("received", "Получено")],
        burnGroup,
        sort: "share",
        row: p => ({ count: p.luck.rolled.count, [filter]: p.luck.rolled[filter], received: p[filter],
          burned: burned(p, filter) }),
        note: "Учитываем броски без модификаторов. Долю сгоревших считаем среди эффектов выбранного типа из всех источников.",
      }
      const rolls = stats.players.reduce((n, p) => n + p.luck.rolled.count, 0)
      const negative = stats.players.reduce((n, p) => n + p.luck.rolled.negative, 0)
      const average = rolls ? " Доля негативных эффектов по всем игрокам — " + percent.format(negative / rolls) + "." : ""
      return {
        columns: [col("count", "Броски"), ratio("posRate", "% позитива", "positive", "count"),
          ratio("negRate", "% негатива", "negative", "count")],
        burnGroup,
        sort: "negRate",
        row: p => ({ ...p.luck.rolled, received: p.positive, burned: burned(p, "positive") }),
        note: "Учитываем броски без модификаторов." + average + " Долю сгоревших считаем среди позитивных эффектов из всех источников.",
      }
    }
    case "impact":
      return consequenceView(filter)
    case "judge":
      return judgeView()
    case "tournaments":
      return {
        columns: [col("count", "Дуэли"), col("wins", "Победы", "positive"), col("losses", "Поражения", "negative"),
          ratio("winrate", "Доля побед", "wins", "count"), col("records", "Рекорды"), col("defended", "Защиты"),
          col("protected", "Без крон"), ...crowns],
        sort: "wins", row: p => {
          const d = p.duels, wins = d.records + d.defended
          return { ...d, wins, count: wins + d.losses, net: net(d) }
        },
        note: "Всего дуэлей — " + stats.duelCount + ". Победой считаем новый рекорд или его защиту. В итогах учитываем обоих участников каждой дуэли.",
      }
  }
}

const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 })
const signed = new Intl.NumberFormat("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 2 })
export function format(value: number, style: Style) {
  if (!Number.isFinite(value)) return "—"
  if (style === "percent") return percent.format(value)
  if (style === "deviation") return signed.format(Math.round(value * 10) / 10).replace("-", "−")
  if (["net", "money", "decimal"].includes(style)) return signed.format(value).replace("-", "−")
  return value.toLocaleString("ru-RU")
}
