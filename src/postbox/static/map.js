const svg = document.querySelector('#world')
const list = document.querySelector('#routes')
const response = await fetch(new URL('world.json', import.meta.url))
const {land, points} = await response.json()
svg.querySelector('path').setAttribute('d', land)
const groups = new Map()
const missing = []
for (const link of list.querySelectorAll('a')) {
  const {from, to, direction} = link.dataset
  // A letter with one country on the map still shows, as a dot there.
  if (!points[from] && !points[to]) {
    missing.push(link)
    continue
  }
  const key = [points[from] ? from : '', points[to] ? to : '', direction].join(':')
  if (!groups.has(key)) groups.set(key, [])
  groups.get(key).push(link)
}
list.replaceChildren()
const bounds = []
for (const [key, links] of groups) {
  const [from, to, direction] = key.split(':')
  const incoming = direction === 'incoming'
  const path = document.createElementNS(svg.namespaceURI, 'path')
  const dot = !from || !to
  if (dot) {
    const [x,y] = points[from || to]
    bounds.push([x,y])
    // A zero-length round-capped stroke keeps the dot the same size at any zoom.
    path.setAttribute('d', `M${x} ${y} h0`)
  } else {
    const [x,y] = points[from]
    const [u,v] = points[to]
    bounds.push([x,y],[u,v])
    const side = (from < to) === incoming ? 1 : -1
    path.setAttribute('d', from === to
      ? `M${x} ${y-6} a6 6 0 0 ${+incoming} 0 12`
      : `M${x} ${y} Q${(x+u)/2-side*(v-y)*.22} ${(y+v)/2+side*(u-x)*.22} ${u} ${v}`)
  }
  path.setAttribute('class', `mail-map__route mail-map__route--${direction}${dot ? ' mail-map__route--dot' : ''}`)
  svg.append(path)
  const detail = document.createElement('details')
  const title = document.createElement('summary')
  const {fromName, toName} = links[0].dataset
  title.className = `mail-map__group mail-map__group--${direction}`
  const place = name => name || '?'
  title.textContent = `${incoming ? '↙' : '↗'} ${from && from === to ? fromName : place(fromName)+' → '+place(toName)} · ${links.length}`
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
} else if (bounds.length) {
  const xs = bounds.map(p=>p[0]), ys = bounds.map(p=>p[1])
  const left = Math.min(...xs), top = Math.min(...ys)
  const dx = Math.max(...xs)-left, dy = Math.max(...ys)-top
  // Auto-fit stays out of filter links so the next filter fits its own routes.
  const width = Math.max(24, Math.min(720, Math.max(80, dx*1.6, dy*3.2)))
  svg.setAttribute('viewBox', `${left+(dx-width)/2} ${top+(dy-width/2)/2} ${width} ${width/2}`)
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
