const svg = document.querySelector('#world')
const list = document.querySelector('#routes')
const response = await fetch(new URL('world.json', import.meta.url))
const {land, points} = await response.json()
svg.querySelector('path').setAttribute('d', land)
const groups = new Map()
const missing = []
for (const link of list.querySelectorAll('a')) {
  const {from, to, direction} = link.dataset
  if (!points[from] || !points[to]) {
    missing.push(link)
    continue
  }
  const key = [from, to, direction].join(':')
  if (!groups.has(key)) groups.set(key, [])
  groups.get(key).push(link)
}
list.replaceChildren()
const bounds = []
for (const [key, links] of groups) {
  const [from, to, direction] = key.split(':')
  const incoming = direction === 'incoming'
  const color = incoming ? '#ad365a' : '#6495ed'
  const [x,y] = points[from]
  const [u,v] = points[to]
  bounds.push([x,y],[u,v])
  const path = document.createElementNS(svg.namespaceURI, 'path')
  const side = (from < to) === incoming ? 1 : -1
  const d = from === to
    ? `M${x} ${y-6} a6 6 0 0 ${+incoming} 0 12`
    : `M${x} ${y} Q${(x+u)/2-side*(v-y)*.22} ${(y+v)/2+side*(u-x)*.22} ${u} ${v}`
  path.setAttribute('d', d)
  path.setAttribute('fill', 'none')
  path.setAttribute('stroke', color)
  path.setAttribute('stroke-width', '3')
  path.setAttribute('vector-effect', 'non-scaling-stroke')
  path.style.cursor = 'pointer'
  svg.append(path)
  const detail = document.createElement('details')
  const title = document.createElement('summary')
  title.style.padding = '12px'
  title.style.cursor = 'pointer'
  title.textContent = `${incoming ? '↙' : '↗'} ${from === to ? from : from+' → '+to} · ${links.length}`
  title.style.borderLeft = '4px solid '+color
  detail.append(title,...links)
  list.append(detail)
  path.onclick = () => {
    if (dragged) return
    detail.open = true
    detail.scrollIntoView({block:'nearest'})
  }
}
if (missing.length) {
  const heading = document.createElement('p')
  heading.textContent = 'Без маршрута на карте'
  list.append(heading,...missing)
}
const box = svg.viewBox.baseVal
const filters = document.querySelectorAll('.journal-filters a, .journal-filters form')
function preserveView() {
  const hash = [box.x, box.y, box.width].join(',')
  for (const filter of filters) {
    const url = new URL(filter.href || filter.action)
    url.hash = hash
    if (filter.href) filter.href = url.href
    else filter.action = url.href
  }
}
function zoom(factor, x=box.x+box.width/2, y=box.y+box.height/2) {
  const width = Math.max(24,Math.min(720,box.width/factor))
  const ratio = width/box.width
  box.x = x+(box.x-x)*ratio
  box.y = y+(box.y-y)*ratio
  box.width = width
  box.height = width/2
  preserveView()
}
document.querySelector('#plus').onclick = () => zoom(1.5)
document.querySelector('#minus').onclick = () => zoom(1/1.5)
document.querySelector('#reset').onclick = () => {
  svg.setAttribute('viewBox','0 0 720 360')
  preserveView()
}
const view = location.hash.slice(1).split(',').map(Number)
const [x, y, width] = view
if (view.length === 3 && view.every(Number.isFinite) && width >= 24 && width <= 720) {
  svg.setAttribute('viewBox', `${x} ${y} ${width} ${width/2}`)
} else if (bounds.length && new URLSearchParams(location.search).get('country')) {
  const xs = bounds.map(p=>p[0]), ys = bounds.map(p=>p[1])
  const left = Math.min(...xs), top = Math.min(...ys)
  const dx = Math.max(...xs)-left, dy = Math.max(...ys)-top
  zoom(720/Math.max(80,dx*1.6,dy*3.2))
  box.x = left+(dx-box.width)/2
  box.y = top+(dy-box.height)/2
  preserveView()
}
if (location.hash) preserveView()
const pointers = new Map()
let dragged = false
function center() {
  const [a,b=a] = pointers.values()
  return [(a.clientX+b.clientX)/2,(a.clientY+b.clientY)/2,Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY)]
}
svg.onpointerdown = e => {
  if (!pointers.size) dragged = false
  e.target.setPointerCapture(e.pointerId)
  pointers.set(e.pointerId,e)
}
svg.onlostpointercapture = e => pointers.delete(e.pointerId)
svg.onpointermove = e => {
  if (!pointers.has(e.pointerId)) return
  const [x,y,d] = center()
  pointers.set(e.pointerId,e)
  const [u,v,r] = center()
  if (!dragged && Math.hypot(u-x,v-y)<2 && !d) return
  dragged = true
  const scale = box.width/svg.clientWidth
  box.x += (x-u)*scale
  box.y += (y-v)*scale
  const rect = svg.getBoundingClientRect()
  if (d && r) zoom(r/d,box.x+(u-rect.left)*scale,box.y+(v-rect.top)*scale)
  else preserveView()
}
