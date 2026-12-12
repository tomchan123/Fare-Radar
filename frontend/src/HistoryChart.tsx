import { useEffect, useRef } from 'react'
import { init, use } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { localDate, money } from './api'
import { airlineSeries } from './flightTable'

use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])

export default function HistoryChart({ series, currency }: { series: ReturnType<typeof airlineSeries>; currency: string }) {
  const canvas = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = canvas.current
    if (!element) return
    const chart = init(element)
    chart.setOption({
      useUTC: true,
      grid: { left: 12, top: 18, bottom: 12, right: 18, outerBoundsMode: 'same' },
      tooltip: { trigger: 'axis', renderMode: 'richText', valueFormatter: (value: unknown) => money(Number(value), currency) },
      xAxis: { type: 'time', minInterval: 86_400_000, axisLabel: { color: '#58685d' } },
      yAxis: { type: 'value', scale: true, axisLabel: { formatter: (value: number) => money(value, currency), color: '#58685d' },
        splitLine: { lineStyle: { color: '#e5eae4' } } },
      series: series.map(line => ({ name: line.label, type: 'line',
        data: line.days.map(([day, price]) => [Date.parse(day), price]), showSymbol: true,
        itemStyle: { color: line.color }, lineStyle: { width: 2, type: line.partial ? 'dashed' : 'solid' } })),
    })
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(element)
    return () => { observer.disconnect(); chart.dispose() }
  }, [series, currency])
  if (!series.length) return <p className="muted">Airline price history will appear after fares are recorded.</p>
  const byDay = series.map(line => new Map(line.days))
  const days = [...new Set(series.flatMap(line => line.days.map(([day]) => day)))].sort().reverse()
  return <>
    <p className="muted">Lowest recorded fare each day by the first outbound airline.</p>
    <ul className="airline-legend" aria-label="Airline legend">{series.map(line => <li key={line.label}>
      <span aria-hidden="true" style={{ backgroundColor: line.color }} />{line.label}
    </li>)}</ul>
    <div ref={canvas} className="chart" aria-hidden="true" />
    <details><summary>View daily airline fares as a table</summary>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Daily airline fares">
        <table><thead><tr><th scope="col">Date</th>{series.map(line => <th scope="col" key={line.label}>{line.label}</th>)}</tr></thead>
          <tbody>{days.map(day => <tr key={day}><th scope="row">{localDate(day, 'UTC', false)}</th>
            {byDay.map((prices, index) => <td key={series[index].label}>{money(prices.get(day), currency)}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </details>
  </>
}
