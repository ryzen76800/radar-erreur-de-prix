import time
from urllib.request import Request, urlopen
import radar

maintenant = time.time()
total = 0

for source in radar.FEEDS:
    print("\nSOURCE :", source)
    try:
        req = Request(source, headers={
            "User-Agent": "RadarPrix/1.0 (personal RSS reader)"
        })
        with urlopen(req, timeout=20) as response:
            offres = radar.parse_feed(response.read(2_000_001))

        cibles = 0
        for offre in offres:
            titre = radar.plain(offre["title"])
            normalise = radar.normalized(titre)

            if not radar.keyword(normalise, radar.INCLUDE):
                continue

            texte = radar.normalized(
                titre + " " + radar.plain(offre["description"])
            )
            if radar.keyword(texte, radar.EXCLUDE):
                continue

            cibles += 1
            total += 1
            prix = radar.feed_price(offre["description"])
            estimation = radar.parse_prices(
                titre, radar.plain(offre["description"])
            )

            print("Produit :", titre[:140])
            print("Prix RSS :", str(prix) + " EUR" if prix else "inconnu")
            print(
                "Remise exploitable :",
                f"{estimation[2]:.1f} %" if estimation else "non determinee"
            )
            print("Lien communautaire :", offre["link"])
            print("---")

        print("Offres informatiques reperees :", cibles)

    except Exception as exc:
        print("Source indisponible :", type(exc).__name__)

print("\nTOTAL OFFRES CIBLES :", total)
print("Mode observation uniquement : aucun ajout PriceBuddy.")
