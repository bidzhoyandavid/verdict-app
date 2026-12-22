import { useEffect, useRef } from 'react'

import type { Figure } from '@/api/reports'

type PlotlyApi = typeof import('plotly.js-dist-min').default

let plotly: Promise<PlotlyApi> | null = null

/** Пакет большой: один импорт на всё приложение и только когда нужен график. */
function loadPlotly(): Promise<PlotlyApi> {
  plotly ??= import('plotly.js-dist-min').then((module) => module.default)
  return plotly
}

// Фигуру собрал бэкенд (`reports/charts.py`); здесь — только то, что зависит
// от экрана: прозрачный фон под тему и цвет подписей, читаемый в обеих темах.
const SCREEN_LAYOUT = {
  paper_bgcolor: 'rgba(0,0,0,0)',
  plot_bgcolor: 'rgba(0,0,0,0)',
  font: { color: '#6b7280' },
  autosize: true,
}

/**
 * График отчёта. `title` — имя фигуры для экранного диктора: сам Plotly рисует
 * SVG без доступного имени.
 */
export function PlotlyChart({ figure, title }: { figure: Figure; title: string }) {
  const node = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const target = node.current
    if (!target) return
    let cancelled = false
    void loadPlotly().then((api) => {
      if (cancelled) return
      void api.react(
        target,
        figure.data,
        { ...figure.layout, ...SCREEN_LAYOUT },
        { displaylogo: false, responsive: true },
      )
    })
    return () => {
      cancelled = true
      void loadPlotly().then((api) => api.purge(target))
    }
  }, [figure])

  return (
    <figure aria-label={title} className="w-full">
      <div ref={node} className="min-h-[320px] w-full" />
    </figure>
  )
}
