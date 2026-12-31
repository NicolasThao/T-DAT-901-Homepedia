// Carte SVG cliquable : dessine `data` à chaque passage du script Python, renvoie le code de la zone cliquée.
const SVG = "http://www.w3.org/2000/svg"
const noeud = (nom, attributs, parent) => {
  const n = document.createElementNS(SVG, nom)
  for (const [cle, valeur] of Object.entries(attributs)) n.setAttribute(cle, valeur)
  parent?.appendChild(n)
  return n
}

export default function ({ data, parentElement, setTriggerValue }) {
  const racine = parentElement.querySelector(".carte")
  const bulle = parentElement.querySelector(".bulle")
  racine.replaceChildren()

  const survol = (element, texte) => {
    element.onmousemove = (e) => {
      const cadre = racine.getBoundingClientRect()
      bulle.textContent = texte
      bulle.style.display = "block"
      const x = Math.min(e.clientX - cadre.left + 14, cadre.width - bulle.offsetWidth - 4)
      bulle.style.transform = `translate(${Math.max(x, 0)}px, ${e.clientY - cadre.top + 18}px)`
    }
    element.onmouseleave = () => { bulle.style.display = "none" }
    element.onclick = () => setTriggerValue("clic", element.dataset.code)
  }

  const dessiner = (vue, titre, reperes) => {
    const svg = noeud("svg", { viewBox: vue.join(" "), role: "img", "aria-label": titre })
    const motif = noeud("pattern", { id: "hachures", width: 5, height: 5, patternUnits: "userSpaceOnUse",
      patternTransform: `rotate(45) scale(${vue[2] / 552})` }, noeud("defs", {}, svg))
    noeud("rect", { width: 5, height: 5, fill: "#E8ECF1" }, motif)
    noeud("rect", { width: 2, height: 5, fill: "#BCC5D2" }, motif)
    for (const z of data.zones) {
      const trace = noeud("path", { d: z.d, fill: z.f ?? "url(#hachures)", class: "zone" }, svg)
      trace.dataset.code = z.c
      survol(trace, z.t)
    }
    const choisie = data.zones.find((z) => z.c === data.choisie)
    if (choisie) for (const classe of ["bord", "choix"]) noeud("path", { d: choisie.d, class: classe }, svg)
    const taille = vue[2] / 552 // repères de taille constante, quelle que soit la zone affichée
    for (const r of reperes) {
      const actif = r.c === data.choisie
      const g = noeud("g", { class: "repere" + (actif ? " actif" : ""),
        transform: `translate(${r.x} ${r.y}) scale(${taille * (actif ? 1.4 : 1)})` }, svg)
      g.dataset.code = r.c
      noeud("rect", { x: -13, y: -12, width: 26, height: 24, rx: 3.5, class: "fond" }, g)
      noeud("rect", { x: -11, y: -10, width: 22, height: 20, rx: 2, class: "filet" }, g)
      noeud("text", { x: 0, y: 5, "text-anchor": "middle" }, g).textContent = r.n
      survol(g, r.t)
    }
    return svg
  }

  racine.appendChild(dessiner(data.vue, data.titre, data.reperes))
  if (data.encart) {
    const cadre = document.createElement("div")
    cadre.className = "encart"
    cadre.appendChild(dessiner(data.encart, "Zoom sur Paris et sa petite couronne", []))
    const legende = document.createElement("span")
    legende.textContent = "Paris et sa couronne"
    cadre.appendChild(legende)
    racine.appendChild(cadre)
  }
}
