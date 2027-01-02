"""
Follow-up 3 — captures des écrans de l'app pour le deck (app lancée sur le port 8511).

Usage : <python avec playwright> docs/followup3/captures.py
"""
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

URL = "http://localhost:8511/"
SORTIE = Path(__file__).resolve().parent / "captures"
# nom : (chemin, élément attendu)
ECRANS = {"ouvrir": ("", ".st-key-criteres"), "agir": ("agir", ".st-key-fragilites"),
          "fiche": ("fiche", ".chiffre"), "carte": ("carte", ".st-key-voir_eff"),
          "comparer": ("comparer", "[data-testid=stMain]"), "donnees": ("donnees", ".definitions")}


async def capturer(nav, nom, chemin, attendu):
    page = await nav.new_page(viewport={"width": 1440, "height": 860}, device_scale_factor=2)
    await page.goto(URL + chemin)
    await page.locator(attendu).first.wait_for(timeout=90000)
    await page.wait_for_timeout(4000)
    await page.mouse.move(2, 2)
    await page.screenshot(path=SORTIE / f"{nom}.png")
    texte = await page.locator("body").inner_text()
    await page.close()
    print(nom, len(texte), "caractères")
    return texte


async def main():
    SORTIE.mkdir(exist_ok=True)
    async with async_playwright() as p:
        nav = await p.chromium.launch(channel="chrome")
        # Un écran à la fois : l'app partage la mémoire avec les bases
        textes = {nom: await capturer(nav, nom, *ECRANS[nom]) for nom in ECRANS}
        await nav.close()
    # Texte affiché à l'écran : verif_deck.py y retrouve les chiffres cités sur les slides de démo
    (SORTIE / "textes.json").write_text(json.dumps(textes, ensure_ascii=False, indent=1), encoding="utf-8")

asyncio.run(main())
