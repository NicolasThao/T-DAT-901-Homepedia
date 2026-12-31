// Nuage de mots : place `data.mots` en spirale, du plus cité au moins cité, sans chevauchement. Filtre et choix d'un
// mot se font ici, sans repasser par Python. Un seul arrêt de tabulation ; les flèches passent d'un mot à l'autre.
const SVG = "http://www.w3.org/2000/svg"
const TONS = { tous: "Tous les mots", positif: "Compliments", negatif: "Critiques" }
const COULEURS = { tous: "#12203F", positif: "#1B3F94", negatif: "#A8430F", partage: "#55617A" }
const MAX_MOTS = 45
const nombre = (n) => n.toLocaleString("fr-FR")

// Essaie de tout placer dans largeur x hauteur ; `largeurs` : largeur de chaque mot à 100 px
function placer(mots, largeurs, largeur, hauteur, petit, grand) {
  const haut = mots[0].avis, bas = mots[mots.length - 1].avis, places = []
  for (const m of mots) {
    const s = Math.round(petit + ((m.avis - bas) / (haut - bas || 1)) ** .9 * (grand - petit))
    const l = largeurs.get(m.mot) * s / 100 + 14, h = s * 1.15 + 4
    for (let a = 0; a < 400; a += .12) {
      const x = largeur / 2 + Math.cos(a) * a * largeur / 210, y = hauteur / 2 + Math.sin(a) * a * hauteur / 230
      if (x - l / 2 < 0 || x + l / 2 > largeur || y - h / 2 < 0 || y + h / 2 > hauteur) continue
      if (places.every((o) => Math.abs(o.x - x) * 2 >= o.l + l || Math.abs(o.y - y) * 2 >= o.h + h)) {
        places.push({ m, x, y, l, h, s })
        break
      }
    }
  }
  return places
}

export default function ({ data, parentElement }) {
  const $ = (s) => parentElement.querySelector(s)
  const phrase = $(".phrase"), filtres = $(".filtres"), svg = $("svg")
  const etat = { ton: "tous", mot: null }
  let largeurDessinee = 0

  const visibles = () => data.mots.filter((m) => etat.ton === "tous" || m.ton === etat.ton).slice(0, MAX_MOTS)

  function choisir(mot, focus) {
    etat.mot = mot
    const m = data.mots.find((x) => x.mot === mot)
    const part = (n) => Math.round(100 * n / m.avis) + "\u00a0%"
    phrase.textContent = `« ${m.mot} » revient dans ${nombre(m.avis)} avis sur ${nombre(data.total)} (thème : ${m.theme}). `
      + `${part(m.positifs)} de ces avis sont positifs, ${part(m.negatifs)} négatifs.`
    for (const t of svg.children) {
      const choisi = t.dataset.mot === mot
      t.setAttribute("aria-selected", choisi)
      t.setAttribute("tabindex", choisi ? 0 : -1)
      if (choisi && focus) t.focus()
    }
  }

  function dessiner() {
    const mots = visibles(), largeur = svg.parentElement.clientWidth
    svg.replaceChildren()
    largeurDessinee = largeur
    svg.style.display = mots.length ? "block" : "none"
    if (!mots.length) { phrase.textContent = "Aucun mot de ce ton n’est cité assez souvent."; return }
    if (!largeur) return
    const noeuds = new Map(mots.map((m) => {
      const t = svg.appendChild(document.createElementNS(SVG, "text"))
      t.textContent = m.mot
      t.style.fontSize = "100px"
      return [m.mot, t]
    }))
    const largeurs = new Map(mots.map((m) => [m.mot, noeuds.get(m.mot).getComputedTextLength()]))
    const large = largeur > 700, hauteur = large ? 400 : 520, petit = large ? 17 : 15
    let places = []  // si tout ne tient pas, les grands mots rétrécissent
    for (let grand = large ? 64 : 42; grand > petit; grand -= 4) {
      places = placer(mots, largeurs, largeur, hauteur, petit, grand)
      if (places.length === mots.length) break
    }
    const bords = [Math.min(...places.map((p) => p.x - p.l / 2)), Math.max(...places.map((p) => p.x + p.l / 2)),
      Math.min(...places.map((p) => p.y - p.h / 2)), Math.max(...places.map((p) => p.y + p.h / 2))]
    const h = bords[3] - bords[2]
    svg.setAttribute("viewBox", `${(bords[0] + bords[1] - largeur) / 2} ${bords[2]} ${largeur} ${h}`)
    svg.setAttribute("height", h)
    const poses = new Set(places.map((p) => p.m.mot))
    for (const [mot, t] of noeuds) if (!poses.has(mot)) t.remove()
    for (const { m, x, y, s } of places) {
      const t = noeuds.get(m.mot)
      for (const [cle, v] of Object.entries({ x, y: y + s * .33, role: "option", "aria-label": `${m.mot}, ${nombre(m.avis)} avis` }))
        t.setAttribute(cle, v)
      t.dataset.mot = m.mot
      t.style.fontSize = s + "px"
      t.style.fill = COULEURS[m.ton]
      t.onclick = () => choisir(m.mot, true)
    }
    choisir(poses.has(etat.mot) ? etat.mot : places[0].m.mot)
  }

  svg.onkeydown = (e) => {
    const pas = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]
    if (!pas) return
    e.preventDefault()
    const liste = [...svg.children], i = liste.findIndex((t) => t.dataset.mot === etat.mot)
    choisir(liste[(i + pas + liste.length) % liste.length].dataset.mot, true)
  }

  filtres.replaceChildren(...Object.entries(TONS).map(([ton, nom]) => {
    const b = document.createElement("button")
    b.type = "button"
    b.textContent = nom
    b.style.setProperty("--ton", COULEURS[ton])
    b.setAttribute("aria-pressed", ton === etat.ton)
    b.onclick = () => {
      etat.ton = ton
      for (const autre of filtres.children) autre.setAttribute("aria-pressed", autre === b)
      dessiner()
    }
    return b
  }))

  // Les largeurs dépendent de la police : on attend qu'elle soit chargée
  document.fonts.load('700 20px "Bricolage Grotesque"').finally(dessiner)
  const veille = new ResizeObserver(() => { if (svg.parentElement.clientWidth !== largeurDessinee) dessiner() })
  veille.observe(svg.parentElement)
  return () => veille.disconnect()
}
