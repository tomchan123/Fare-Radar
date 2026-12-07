import { useEffect, useRef } from 'react'
import { init, use } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { History, localDate, money, providerName, statusLabel } from './api'

use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])

export default function HistoryChart({ points, currency, zone }: { points: History[]; currency: string; zone: string }) {
  const canvas = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = canvas.current
    if (!element) return
    const chart = init(element)
    chart.setOption({
      grid: { left: 80, top: 24, bottom: 44, right: 28 },
      tooltip: { trigger: 'axis', renderMode: 'richText', valueFormatter: (value: unknown) => money(Number(value), currency) },
      xAxis: { type: 'time', axisLabel: { color: '#58685d' } },
      yAxis: { type: 'value', scale: true, axisLabel: { formatter: (value: number) => money(value, currency), color: '#58685d' },
        splitLine: { lineStyle: { color: '#e5eae4' } } },
      series: [{ type: 'line', data: points.map(point => [point.fetched_at, point.indicative ? null : point.price]), showSymbol: true,
        itemStyle: { color: '#298554' }, lineStyle: { width: 3 }, areaStyle: { color: '#dbefe0' }, connectNulls: false }],
    })
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(element)
    return () => { observer.disconnect(); chart.dispose() }
  }, [points, currency])
  return <>
    {points.some(point => point.price != null) && <div ref={canvas} className="chart" aria-hidden="true" />}
    {points.length === 0 ? <p className="muted">Price history will appear after collection.</p> :
      <details><summary>View price history as a table</summary>
        <div className="table-wrap"><table><thead><tr><th>Checked</th><th>Provider</th><th>Lowest matching fare</th><th>Result</th></tr></thead>
          <tbody>{points.slice().reverse().map(point => <tr key={point.id}>
            <td>{localDate(point.fetched_at, zone)}</td><td>{providerName(point.provider)}</td>
            <td>{money(point.price, currency)}</td><td>{statusLabel(point.status)}{point.indicative ? ' · Indicative' : ''}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
  </>
}
