import React, { useId, useMemo, useState } from 'react'

export function LineChart({ series = [], labels = [], height = 210, unit = '', yMin, yMax, colors = ['#39785b', '#d99545'], filled = true, formatValue }) {
  const id = useId().replaceAll(':', '')
  const [hover, setHover] = useState(null)
  const width = 720
  const pad = { top: 18, right: 18, bottom: 28, left: 44 }
  const all = series.flatMap(s => s.data).filter(v => Number.isFinite(Number(v))).map(Number)
  let min = yMin ?? Math.min(...all, 0)
  let max = yMax ?? Math.max(...all, 1)
  if (min === max) max = min + 1
  const range = max - min
  min -= range * 0.08
  max += range * 0.08
  const innerW = width - pad.left - pad.right
  const innerH = height - pad.top - pad.bottom
  const count = Math.max(...series.map(s => s.data.length), labels.length, 2)
  const x = index => pad.left + (count <= 1 ? innerW / 2 : index / (count - 1) * innerW)
  const y = value => pad.top + (max - Number(value)) / (max - min) * innerH
  const ticks = 4
  const labelIndexes = labels.length <= 8 ? labels.map((_, i) => i) : [0, Math.round((labels.length - 1) / 3), Math.round(2 * (labels.length - 1) / 3), labels.length - 1]
  const handleMove = event => {
    const rect = event.currentTarget.getBoundingClientRect()
    const px = (event.clientX - rect.left) / rect.width * width
    const index = Math.max(0, Math.min(count - 1, Math.round((px - pad.left) / innerW * (count - 1))))
    setHover(index)
  }
  return <div className="chart-wrap" style={{ height }}>
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="趋势图" onMouseMove={handleMove} onMouseLeave={() => setHover(null)}>
      <defs>
        {series.map((s, i) => <linearGradient key={i} id={`${id}-fill-${i}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={s.color || colors[i % colors.length]} stopOpacity=".18" />
          <stop offset="100%" stopColor={s.color || colors[i % colors.length]} stopOpacity="0" />
        </linearGradient>)}
      </defs>
      {Array.from({ length: ticks + 1 }, (_, i) => {
        const value = max - (max - min) * i / ticks
        const yy = pad.top + innerH * i / ticks
        return <g key={i}>
          <line x1={pad.left} x2={width - pad.right} y1={yy} y2={yy} stroke="#edf0ec" />
          <text x={pad.left - 9} y={yy + 4} textAnchor="end" className="chart-axis">{formatValue ? formatValue(value) : value.toFixed(value < 10 ? 1 : 0)}</text>
        </g>
      })}
      {labelIndexes.map(index => <text key={index} x={x(index)} y={height - 7} textAnchor={index === 0 ? 'start' : index === labels.length - 1 ? 'end' : 'middle'} className="chart-axis">{labels[index]}</text>)}
      {series.map((s, seriesIndex) => {
        const points = s.data.map((value, index) => [x(index), y(value)])
        const line = points.map(([xx, yy], i) => `${i ? 'L' : 'M'}${xx.toFixed(2)},${yy.toFixed(2)}`).join(' ')
        const area = `${line} L${points.at(-1)?.[0] ?? pad.left},${pad.top + innerH} L${points[0]?.[0] ?? pad.left},${pad.top + innerH} Z`
        const color = s.color || colors[seriesIndex % colors.length]
        return <g key={seriesIndex}>
          {filled && s.data.length > 1 && <path d={area} fill={`url(#${id}-fill-${seriesIndex})`} />}
          <path d={line} fill="none" stroke={color} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />
          {s.data.length <= 12 && points.map(([xx, yy], i) => <circle key={i} cx={xx} cy={yy} r="3" fill="white" stroke={color} strokeWidth="1.8" />)}
        </g>
      })}
      {hover !== null && <g>
        <line x1={x(hover)} x2={x(hover)} y1={pad.top} y2={pad.top + innerH} stroke="#b8c2bb" strokeDasharray="3 3" />
        {series.map((s, i) => s.data[hover] !== undefined && <circle key={i} cx={x(hover)} cy={y(s.data[hover])} r="4.5" fill={s.color || colors[i % colors.length]} stroke="white" strokeWidth="2" />)}
      </g>}
    </svg>
    {hover !== null && <div className="chart-tooltip" style={{ left: `${Math.min(82, Math.max(8, x(hover) / width * 100))}%` }}>
      <strong>{labels[hover] || `第 ${hover + 1} 点`}</strong>
      {series.map((s, i) => <span key={i}><i style={{ background: s.color || colors[i % colors.length] }} />{s.name} <b>{formatValue ? formatValue(s.data[hover]) : s.data[hover]}{unit}</b></span>)}
    </div>}
    {series.length > 1 && <div className="chart-legend">{series.map((s, i) => <span key={s.name}><i style={{ background: s.color || colors[i % colors.length] }} />{s.name}</span>)}</div>}
  </div>
}

export function BarChart({ data = [], height = 190, color = '#77a98b', horizontal = false, valueSuffix = '' }) {
  const max = Math.max(...data.map(item => item.value), 1)
  if (horizontal) return <div className="bar-horizontal" style={{ minHeight: height }}>
    {data.map(item => <div className="bar-row" key={item.label}>
      <span>{item.label}</span><div className="bar-track"><i style={{ width: `${item.value / max * 100}%`, background: item.color || color }} /></div><strong>{item.value}{valueSuffix}</strong>
    </div>)}
  </div>
  return <div className="bar-chart" style={{ height }}>
    <div className="bar-grid"><i /><i /><i /><i /></div>
    <div className="bar-columns">
      {data.map(item => <div className="bar-column" key={item.label} title={`${item.label}：${item.value}`}>
        <span className="bar-value">{item.value}</span>
        <div className="bar-fill" style={{ height: `${Math.max(2, item.value / max * 100)}%`, background: item.color || color }} />
        <span className="bar-label">{item.label}</span>
      </div>)}
    </div>
  </div>
}

export function DonutChart({ data = [], size = 154, thickness = 17, centerLabel, centerValue }) {
  const total = data.reduce((sum, item) => sum + item.value, 0) || 1
  const radius = (size - thickness) / 2
  const circumference = 2 * Math.PI * radius
  let offset = 0
  return <div className="donut-block">
    <div className="donut" style={{ width: size, height: size }}>
      <svg viewBox={`0 0 ${size} ${size}`}>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="#edf0ec" strokeWidth={thickness} />
        {data.map(item => {
          const length = item.value / total * circumference
          const dash = `${length} ${circumference - length}`
          const circle = <circle key={item.label} cx={size / 2} cy={size / 2} r={radius} fill="none" stroke={item.color} strokeWidth={thickness} strokeDasharray={dash} strokeDashoffset={-offset} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
          offset += length
          return circle
        })}
      </svg>
      <div className="donut-center"><strong>{centerValue ?? total}</strong><span>{centerLabel}</span></div>
    </div>
    <div className="donut-legend">{data.map(item => <div key={item.label}><i style={{ background: item.color }} /><span>{item.label}</span><strong>{item.value}</strong><em>{(item.value / total * 100).toFixed(0)}%</em></div>)}</div>
  </div>
}

export function Sparkline({ data = [], color = '#4d8a69', width = 110, height = 36 }) {
  const points = useMemo(() => {
    const max = Math.max(...data, 1)
    const min = Math.min(...data, 0)
    return data.map((v, i) => `${i / Math.max(data.length - 1, 1) * width},${height - 3 - (v - min) / (max - min || 1) * (height - 6)}`).join(' ')
  }, [data, width, height])
  return <svg className="sparkline" viewBox={`0 0 ${width} ${height}`}><polyline points={points} fill="none" stroke={color} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
}
