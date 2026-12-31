// Keep the lecture's input and output volumes fixed when comparing model rates.
export function priceFor(volume, candidate) {
  if (!volume.calls) return 0
  if (volume.missing) return null
  if (!candidate) return volume.cost
  if (candidate.input_price == null || candidate.output_price == null) return null
  return (
    (volume.input_tokens * candidate.input_price + volume.output_tokens * candidate.output_price) /
    1e6
  )
}

export function selection(report, key, counts) {
  if (!report.workload) return report.choices[key]
  const calls = counts[key] ?? report.workload.rows[key]?.calls ?? 0
  if (!calls) return null
  return report.choices[key] ?? report.unused?.[key]?.choice
}

export function estimate(report, counts, minutes, saved, models) {
  const { rows, seconds } = report.workload
  const scale = (minutes * 60) / seconds
  const candidates = report.settings.candidates.map(
    (c) => models.find((m) => m.model === c.model) ?? c,
  )
  const result = { current: 0, suggested: 0, rows: {}, totals: candidates.map(() => 0) }
  const add = (a, b) => (a == null || b == null ? null : a + b)
  for (const key of new Set([...Object.keys(saved), ...Object.keys(rows)])) {
    const volume = rows[key] ?? report.unused?.[key]?.sample
    const calls = counts[key] ?? rows[key]?.calls ?? 0
    const factor = calls && volume ? calls / volume.calls : 0
    const next = candidates[selection(report, key, counts)] ?? saved[key]
    const projected = (candidate) => {
      if (!calls) return 0
      const base = volume && priceFor(volume, candidate)
      return base == null ? null : base * factor * scale
    }
    const row = {
      calls,
      input: Math.round((volume?.input_tokens || 0) * factor),
      output: Math.round((volume?.output_tokens || 0) * factor),
      current: projected(saved[key]),
      suggested: projected(next),
    }
    result.rows[key] = row
    for (const field of ['current', 'suggested']) {
      result[field] = add(result[field], row[field])
    }
    candidates.forEach((c, i) => {
      result.totals[i] = add(result.totals[i], saved[key] ? projected(c) : row.current)
    })
  }
  return result
}

export function scoreStyle(trial, maximum) {
  if (trial.error || !trial.total || !trial.hits) return ''
  if (trial.hits === trial.total) return 'perfect'
  return trial.score === maximum ? 'highest' : ''
}
