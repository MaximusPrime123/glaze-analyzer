"""
Seed data: common ceramic studio materials with approximate oxide analyses.

IMPORTANT — accuracy disclaimer:
All oxide analyses below are APPROXIMATE, drawn from commonly published
figures (Digitalfire material database, manufacturer data sheets, and
standard ceramic chemistry references). Real analyses vary by supplier,
mine location, and batch — especially for natural materials like
Gerstley Borate, ball clays, wood ash, and feldspars. Frits are
generally more consistent batch-to-batch than raw minerals, but still
vary by manufacturer. Users should treat these as reasonable starting
points for formulation, not as a substitute for a supplier's current
certificate of analysis, and should re-verify anything safety-critical
(e.g. food-surface glazes).

Each entry: (name, aliases, category, oxide_analysis (wt%), loi, source_notes)
`verified=True` is set for all seed entries (Claude/known-good baseline
data) as distinct from user-added materials, which default to unverified.

Oxide analysis + LOI are expressed as weight percent of the material as
sold (raw), so oxide% + LOI% sums to roughly 100 for raw minerals.
Frits and calcined materials have ~0 LOI since volatiles are already
driven off during fusion/calcination.
"""

from __future__ import annotations

SEED_MATERIALS: list[dict] = [
    # ---------------------------------------------------------------
    # Feldspars
    # ---------------------------------------------------------------
    dict(name="Custer Feldspar", aliases=["Custer Spar"], category="feldspar",
         oxide_analysis={"SiO2": 71.4, "Al2O3": 15.8, "K2O": 8.7, "Na2O": 3.0, "CaO": 0.3, "Fe2O3": 0.08},
         loi=0.5, source_notes="Digitalfire typical analysis; potash feldspar"),
    dict(name="G-200 Feldspar", aliases=["G200", "Kona F-4 substitute"], category="feldspar",
         oxide_analysis={"SiO2": 67.5, "Al2O3": 18.3, "K2O": 10.7, "Na2O": 2.8, "CaO": 0.2, "Fe2O3": 0.05},
         loi=0.4, source_notes="Digitalfire typical analysis; high-potash feldspar"),
    dict(name="Minspar 200", aliases=["Minspar", "Soda Feldspar"], category="feldspar",
         oxide_analysis={"SiO2": 68.7, "Al2O3": 19.4, "Na2O": 9.2, "K2O": 1.4, "CaO": 0.8, "Fe2O3": 0.06},
         loi=0.2, source_notes="Digitalfire typical analysis; soda feldspar"),
    dict(name="Nepheline Syenite", aliases=["Neph Sy", "A-270"], category="feldspar",
         oxide_analysis={"SiO2": 60.4, "Al2O3": 23.5, "Na2O": 9.8, "K2O": 4.9, "CaO": 0.7, "Fe2O3": 0.07},
         loi=0.5, source_notes="Digitalfire typical analysis; lower melting than true feldspar"),
    dict(name="Cornwall Stone", aliases=["Cornish Stone"], category="feldspar",
         oxide_analysis={"SiO2": 73.0, "Al2O3": 15.8, "K2O": 4.3, "Na2O": 3.6, "CaO": 1.7, "MgO": 0.2, "Fe2O3": 0.1},
         loi=1.0, source_notes="Partially kaolinized granite; UK material, composition varies by grade"),
    dict(name="Kingman Feldspar", aliases=[], category="feldspar",
         oxide_analysis={"SiO2": 67.0, "Al2O3": 18.5, "K2O": 10.0, "Na2O": 3.2, "CaO": 0.3, "Fe2O3": 0.1},
         loi=0.5, source_notes="Approximate; potash feldspar similar to Custer/G-200"),
    dict(name="Buckingham Feldspar", aliases=[], category="feldspar",
         oxide_analysis={"SiO2": 68.0, "Al2O3": 18.0, "K2O": 9.5, "Na2O": 3.5, "CaO": 0.4, "Fe2O3": 0.1},
         loi=0.5, source_notes="Approximate; Virginia potash feldspar"),
    dict(name="Kona F-4 Feldspar", aliases=["F-4 Feldspar"], category="feldspar",
         oxide_analysis={"SiO2": 66.8, "Al2O3": 18.3, "K2O": 6.7, "Na2O": 5.6, "CaO": 0.6, "Fe2O3": 0.1},
         loi=0.7, source_notes="Historical material, discontinued; kept for reference/old recipes"),

    # ---------------------------------------------------------------
    # Silica sources
    # ---------------------------------------------------------------
    dict(name="Silica", aliases=["Flint", "Quartz", "Silica 325 mesh", "Silica 200 mesh", "Silica 400 mesh"], category="silica",
         oxide_analysis={"SiO2": 99.5, "Fe2O3": 0.02}, loi=0.3,
         source_notes="Ground quartz; standard glaze silica source"),
    dict(name="Silica Sand", aliases=["Feldspathic Sand"], category="silica",
         oxide_analysis={"SiO2": 98.0, "Al2O3": 0.8, "Fe2O3": 0.1}, loi=0.2,
         source_notes="Approximate; coarser than 325-mesh flint, used in some clay bodies"),

    # ---------------------------------------------------------------
    # Clays / kaolins
    # ---------------------------------------------------------------
    dict(name="EPK Kaolin", aliases=["EPK", "Edgar Plastic Kaolin"], category="clay",
         oxide_analysis={"SiO2": 45.7, "Al2O3": 37.4, "Fe2O3": 0.5, "TiO2": 0.3, "CaO": 0.1, "MgO": 0.2, "K2O": 0.2, "Na2O": 0.05},
         loi=13.7, source_notes="Digitalfire typical analysis; common US kaolin"),
    dict(name="Grolleg Kaolin", aliases=["Grolleg"], category="clay",
         oxide_analysis={"SiO2": 47.6, "Al2O3": 37.1, "Fe2O3": 0.6, "TiO2": 0.03, "CaO": 0.1, "K2O": 1.7, "Na2O": 0.1},
         loi=12.6, source_notes="Digitalfire typical analysis; UK kaolin, whiter firing, common in porcelain"),
    dict(name="Tile 6 Kaolin", aliases=["Tile #6"], category="clay",
         oxide_analysis={"SiO2": 46.5, "Al2O3": 38.5, "Fe2O3": 0.4, "TiO2": 0.1},
         loi=13.0, source_notes="Approximate; low-iron US kaolin"),
    dict(name="Georgia Kaolin", aliases=["China Clay"], category="clay",
         oxide_analysis={"SiO2": 45.0, "Al2O3": 38.0, "Fe2O3": 0.8, "TiO2": 1.5},
         loi=13.5, source_notes="Approximate generic kaolin"),
    dict(name="Helmer Kaolin", aliases=[], category="clay",
         oxide_analysis={"SiO2": 46.0, "Al2O3": 37.5, "Fe2O3": 0.3, "TiO2": 0.05},
         loi=13.5, source_notes="Approximate; low-iron Idaho kaolin, popular for porcelain"),
    dict(name="OM4 Ball Clay", aliases=["Old Mine 4", "OM #4", "OM4"], category="clay",
         oxide_analysis={"SiO2": 48.6, "Al2O3": 32.6, "Fe2O3": 1.0, "TiO2": 1.4, "CaO": 0.2, "MgO": 0.3, "K2O": 0.4, "Na2O": 0.2},
         loi=10.6, source_notes="Digitalfire typical analysis; common Tennessee ball clay"),
    dict(name="Kentucky Special Ball Clay (KT-1)", aliases=["KT-1", "Kentucky Special"], category="clay",
         oxide_analysis={"SiO2": 51.5, "Al2O3": 31.0, "Fe2O3": 1.0, "TiO2": 1.5},
         loi=10.5, source_notes="Approximate; plastic ball clay"),
    dict(name="Hymod AT Ball Clay", aliases=["Hymod AT"], category="clay",
         oxide_analysis={"SiO2": 48.0, "Al2O3": 33.5, "Fe2O3": 1.4},
         loi=9.5, source_notes="Approximate; UK ball clay"),
    dict(name="Thomas Ball Clay", aliases=[], category="clay",
         oxide_analysis={"SiO2": 51.0, "Al2O3": 30.5, "Fe2O3": 1.2, "TiO2": 1.4},
         loi=10.5, source_notes="Approximate ball clay"),
    dict(name="Ball Clay (generic)", aliases=["Ball Clay"], category="clay",
         oxide_analysis={"SiO2": 50.0, "Al2O3": 31.5, "Fe2O3": 1.2, "TiO2": 1.4, "K2O": 0.3},
         loi=10.5, source_notes="Generic placeholder — actual ball clays vary considerably; prefer a named source when available"),
    dict(name="Fireclay", aliases=["XX Sagger Fireclay"], category="clay",
         oxide_analysis={"SiO2": 55.0, "Al2O3": 30.0, "Fe2O3": 2.0, "TiO2": 1.5, "K2O": 1.0},
         loi=8.0, source_notes="Approximate; refractory clay, common in stoneware bodies"),
    dict(name="A.P. Green Fireclay", aliases=["APG Fireclay"], category="clay",
         oxide_analysis={"SiO2": 52.0, "Al2O3": 32.0, "Fe2O3": 1.8, "TiO2": 1.7},
         loi=8.5, source_notes="Approximate refractory fireclay"),
    dict(name="Bentonite", aliases=["Volclay"], category="clay",
         oxide_analysis={"SiO2": 61.0, "Al2O3": 20.0, "Fe2O3": 3.5, "MgO": 2.5, "CaO": 1.0, "Na2O": 2.5},
         loi=7.0, source_notes="Approximate; used in small amounts (1-3%) as a plasticizer/suspension aid"),
    dict(name="Redart Clay", aliases=["Cedar Heights Redart"], category="clay",
         oxide_analysis={"SiO2": 63.0, "Al2O3": 17.5, "Fe2O3": 7.5, "TiO2": 1.2, "CaO": 1.0, "MgO": 1.0, "K2O": 3.0, "Na2O": 0.5},
         loi=5.5, source_notes="Digitalfire typical analysis; red-burning stoneware clay, high iron"),
    dict(name="Goldart Stoneware Clay", aliases=["Cedar Heights Goldart"], category="clay",
         oxide_analysis={"SiO2": 56.0, "Al2O3": 28.0, "Fe2O3": 1.5, "TiO2": 1.4, "K2O": 1.5},
         loi=10.0, source_notes="Approximate; buff-firing stoneware clay"),

    # ---------------------------------------------------------------
    # Fluxes / carbonates / borates
    # ---------------------------------------------------------------
    dict(name="Whiting", aliases=["Calcium Carbonate", "CaCO3"], category="flux",
         oxide_analysis={"CaO": 56.0}, loi=44.0,
         source_notes="Ground limestone; primary calcium source in most mid/high-fire glazes"),
    dict(name="Dolomite", aliases=[], category="flux",
         oxide_analysis={"CaO": 30.4, "MgO": 21.7}, loi=47.9,
         source_notes="Calcium-magnesium carbonate; common secondary flux and matte-glaze source of MgO"),
    dict(name="Talc", aliases=["Magnesium Silicate", "French Talc"], category="flux",
         oxide_analysis={"MgO": 31.7, "SiO2": 63.5, "CaO": 0.5}, loi=4.3,
         source_notes="Approximate; MgO source, common in low-fire bodies and glazes"),
    dict(name="Wollastonite", aliases=["Calcium Silicate"], category="flux",
         oxide_analysis={"CaO": 46.6, "SiO2": 51.7}, loi=1.7,
         source_notes="Calcium silicate; reduces crazing/shrinkage vs. whiting since CaO is pre-combined with silica"),
    dict(name="Spodumene", aliases=[], category="flux",
         oxide_analysis={"Li2O": 7.9, "Al2O3": 27.4, "SiO2": 64.4}, loi=0.3,
         source_notes="Approximate; lithium feldspathoid, also lowers thermal expansion"),
    dict(name="Petalite", aliases=[], category="flux",
         oxide_analysis={"Li2O": 4.9, "Al2O3": 16.7, "SiO2": 78.0}, loi=0.4,
         source_notes="Approximate; lithium source, lower Li2O than spodumene"),
    dict(name="Lithium Carbonate", aliases=["Li2CO3"], category="flux",
         oxide_analysis={"Li2O": 40.0}, loi=60.0,
         source_notes="Theoretical composition of Li2CO3; strong flux, active in small amounts"),
    dict(name="Barium Carbonate", aliases=["BaCO3"], category="flux",
         oxide_analysis={"BaO": 77.7}, loi=22.3,
         source_notes="Theoretical composition; matting agent and flux — note some jurisdictions restrict use in food-surface glazes"),
    dict(name="Strontium Carbonate", aliases=["SrCO3"], category="flux",
         oxide_analysis={"SrO": 70.2}, loi=29.8,
         source_notes="Theoretical composition; often used as a less-toxic substitute for barium carbonate"),
    dict(name="Zinc Oxide", aliases=["ZnO", "Calcined Zinc"], category="flux",
         oxide_analysis={"ZnO": 99.0}, loi=1.0,
         source_notes="Strong high-fire flux; can cause crawling/crystallization (zinc silicate) in some glazes"),
    dict(name="Colemanite", aliases=["Calcium Borate"], category="flux",
         oxide_analysis={"CaO": 27.0, "B2O3": 41.0, "SiO2": 4.5, "Al2O3": 0.5}, loi=27.0,
         source_notes="Natural calcium borate; less variable than Gerstley Borate but still a natural mineral"),
    dict(name="Gerstley Borate", aliases=["Gillespie Borate"], category="flux",
         oxide_analysis={"CaO": 20.0, "B2O3": 27.0, "SiO2": 6.5, "Al2O3": 1.4, "Na2O": 1.2, "MgO": 3.0}, loi=40.9,
         source_notes="Notoriously variable natural borate — original mine depleted; modern supply is a blend and composition can differ significantly batch to batch. Treat as approximate."),
    dict(name="Boric Acid", aliases=["H3BO3"], category="flux",
         oxide_analysis={"B2O3": 56.3}, loi=43.7,
         source_notes="Theoretical composition; water-soluble, mainly used in frit-making rather than raw glazes"),
    dict(name="Borax", aliases=["Sodium Borate", "Na2B4O7·10H2O"], category="flux",
         oxide_analysis={"Na2O": 16.3, "B2O3": 36.5}, loi=47.2,
         source_notes="Theoretical composition; water-soluble, mainly used in frit-making"),
    dict(name="Ulexite", aliases=["TV Rock"], category="flux",
         oxide_analysis={"CaO": 13.8, "Na2O": 7.7, "B2O3": 31.8}, loi=46.7,
         source_notes="Approximate; natural sodium-calcium borate"),
    dict(name="Magnesium Carbonate", aliases=["MgCO3"], category="flux",
         oxide_analysis={"MgO": 43.0}, loi=57.0,
         source_notes="Theoretical composition; secondary MgO source"),
    dict(name="Pearl Ash", aliases=["Potassium Carbonate", "K2CO3"], category="flux",
         oxide_analysis={"K2O": 68.2}, loi=31.8,
         source_notes="Theoretical composition; hygroscopic, mainly historical use"),
    dict(name="Soda Ash", aliases=["Sodium Carbonate", "Na2CO3"], category="flux",
         oxide_analysis={"Na2O": 58.5}, loi=41.5,
         source_notes="Theoretical composition; water-soluble, common deflocculant/flux"),

    # ---------------------------------------------------------------
    # Frits (pre-fused, ~0 LOI)
    # ---------------------------------------------------------------
    dict(name="Ferro Frit 3134", aliases=["Frit 3134"], category="frit",
         oxide_analysis={"SiO2": 46.0, "B2O3": 23.0, "Al2O3": 3.0, "CaO": 22.0, "Na2O": 4.5, "K2O": 0.2},
         loi=0.0, source_notes="Approximate published analysis; widely used colemanite-substitute low-fire flux frit"),
    dict(name="Ferro Frit 3124", aliases=["Frit 3124"], category="frit",
         oxide_analysis={"SiO2": 55.6, "B2O3": 13.0, "Al2O3": 6.0, "CaO": 15.6, "K2O": 3.5, "Na2O": 2.5, "ZnO": 3.0},
         loi=0.0, source_notes="Approximate published analysis; common cone 04-6 base frit"),
    dict(name="Ferro Frit 3195", aliases=["Frit 3195"], category="frit",
         oxide_analysis={"SiO2": 61.7, "B2O3": 12.9, "Al2O3": 6.0, "CaO": 8.6, "Na2O": 5.8, "K2O": 2.9, "ZnO": 2.2},
         loi=0.0, source_notes="Approximate published analysis; popular mid-fire clear/transparent base"),
    dict(name="Ferro Frit 3110", aliases=["Frit 3110"], category="frit",
         oxide_analysis={"SiO2": 68.0, "B2O3": 1.0, "Al2O3": 3.5, "CaO": 5.0, "Na2O": 17.5, "K2O": 3.5},
         loi=0.0, source_notes="Approximate published analysis; high-alkali low-boron frit"),
    dict(name="Ferro Frit 3269", aliases=["Frit 3269"], category="frit",
         oxide_analysis={"SiO2": 51.0, "B2O3": 25.0, "Al2O3": 5.5, "CaO": 11.5, "Na2O": 2.5, "K2O": 0.3, "ZnO": 4.0},
         loi=0.0, source_notes="Approximate published analysis; high-boron frit"),
    dict(name="Ferro Frit 3819", aliases=["Frit 3819"], category="frit",
         oxide_analysis={"SiO2": 63.0, "B2O3": 8.0, "Al2O3": 4.0, "CaO": 10.0, "Na2O": 3.0, "K2O": 1.5, "ZnO": 6.0},
         loi=0.0, source_notes="Approximate published analysis; zinc-bearing frit"),
    dict(name="Fusion Frit F-75", aliases=["Frit F-75"], category="frit",
         oxide_analysis={"SiO2": 65.0, "B2O3": 10.0, "Al2O3": 4.5, "CaO": 12.0, "Na2O": 5.0, "K2O": 1.5},
         loi=0.0, source_notes="Approximate published analysis"),

    # ---------------------------------------------------------------
    # Alumina sources
    # ---------------------------------------------------------------
    dict(name="Alumina Hydrate", aliases=["Aluminum Hydroxide", "Al(OH)3"], category="other",
         oxide_analysis={"Al2O3": 65.4}, loi=34.6,
         source_notes="Theoretical composition; used to raise Al2O3 without adding much silica"),
    dict(name="Calcined Alumina", aliases=["Al2O3"], category="other",
         oxide_analysis={"Al2O3": 99.5}, loi=0.5,
         source_notes="Pre-calcined, minimal shrinkage/gas release on firing"),
    dict(name="Pyrophyllite", aliases=[], category="other",
         oxide_analysis={"Al2O3": 28.4, "SiO2": 66.0}, loi=5.0,
         source_notes="Approximate; low-expansion filler, similar role to talc in some bodies"),
    dict(name="Molochite", aliases=["Calcined Kaolin"], category="other",
         oxide_analysis={"Al2O3": 38.0, "SiO2": 58.0, "Fe2O3": 1.0}, loi=1.0,
         source_notes="Approximate; calcined kaolin grog, used for texture/reduced shrinkage"),
    dict(name="Kyanite", aliases=["Kyanite 48", "Kyanite 100", "Kyanite 200"], category="other",
         oxide_analysis={"Al2O3": 62.9, "SiO2": 37.1}, loi=0.0,
         source_notes="Theoretical kyanite (Al2SiO5); the mesh grades differ in particle size, not chemistry"),

    # ---------------------------------------------------------------
    # Colorant oxides & carbonates
    # ---------------------------------------------------------------
    dict(name="Red Iron Oxide", aliases=["Fe2O3", "Hematite"], category="colorant",
         oxide_analysis={"Fe2O3": 99.0}, loi=1.0,
         source_notes="Standard iron colorant; amber-brown-black depending on concentration and atmosphere"),
    dict(name="Black Iron Oxide", aliases=["Fe3O4", "Magnetite"], category="colorant",
         oxide_analysis={"Fe2O3": 97.0}, loi=1.0,
         source_notes="Approximate, expressed as Fe2O3 equivalent; behaves somewhat differently than red iron oxide in reduction"),
    dict(name="Yellow Ochre", aliases=[], category="colorant",
         oxide_analysis={"Fe2O3": 55.0, "SiO2": 35.0, "Al2O3": 5.0}, loi=5.0,
         source_notes="Approximate; natural iron-bearing clay pigment, variable"),
    dict(name="Copper Carbonate", aliases=["CuCO3"], category="colorant",
         oxide_analysis={"CuO": 55.2}, loi=44.8,
         source_notes="Theoretical composition; classic green (oxidation) / red (reduction) colorant"),
    dict(name="Copper Oxide (Black)", aliases=["CuO", "Cupric Oxide"], category="colorant",
         oxide_analysis={"CuO": 99.0}, loi=1.0,
         source_notes="Stronger/more concentrated copper source than the carbonate form"),
    dict(name="Cobalt Carbonate", aliases=["CoCO3"], category="colorant",
         oxide_analysis={"CoO": 46.0}, loi=54.0,
         source_notes="Approximate; classic blue colorant, very strong even at <1%"),
    dict(name="Cobalt Oxide", aliases=["Co3O4", "CoO"], category="colorant",
         oxide_analysis={"CoO": 93.0}, loi=7.0,
         source_notes="Approximate; more concentrated than cobalt carbonate"),
    dict(name="Rutile", aliases=["Natural Rutile"], category="colorant",
         oxide_analysis={"TiO2": 93.0, "Fe2O3": 4.0}, loi=1.0,
         source_notes="Approximate; titanium source with iron impurity, produces mottling/variegation"),
    dict(name="Titanium Dioxide", aliases=["TiO2", "Titanium White"], category="colorant",
         oxide_analysis={"TiO2": 99.0}, loi=1.0,
         source_notes="Purified titanium source; opacifier and matting agent, more uniform than rutile"),
    dict(name="Tin Oxide", aliases=["SnO2", "Stannic Oxide"], category="opacifier",
         oxide_analysis={"SnO2": 99.5}, loi=0.5,
         source_notes="Classic opacifier, also used at low % to whiten/brighten colors; expensive relative to zircon opacifiers"),
    dict(name="Chrome Oxide", aliases=["Cr2O3", "Chromium Oxide Green"], category="colorant",
         oxide_analysis={"Cr2O3": 99.0}, loi=1.0,
         source_notes="Strong green colorant; can react with tin/zinc to produce other colors (e.g. pinks with tin)"),
    dict(name="Manganese Dioxide", aliases=["MnO2"], category="colorant",
         oxide_analysis={"MnO2": 99.0}, loi=1.0,
         source_notes="Brown/purple-brown colorant, can cause speckling and bubbling if coarse"),
    dict(name="Manganese Carbonate", aliases=["MnCO3"], category="colorant",
         oxide_analysis={"MnO2": 62.0}, loi=38.0,
         source_notes="Approximate, expressed as MnO2 equivalent; finer/more even color than the dioxide"),
    dict(name="Nickel Oxide (Green)", aliases=["NiO"], category="colorant",
         oxide_analysis={"NiO": 99.0}, loi=1.0,
         source_notes="Muted grey/green/brown colorant depending on base glaze chemistry"),
    dict(name="Nickel Carbonate", aliases=["NiCO3"], category="colorant",
         oxide_analysis={"NiO": 46.0}, loi=54.0,
         source_notes="Approximate, expressed as NiO equivalent"),
    dict(name="Ilmenite", aliases=["FeTiO3"], category="colorant",
         oxide_analysis={"TiO2": 44.0, "Fe2O3": 47.0, "SiO2": 3.0}, loi=1.0,
         source_notes="Approximate; used granular for speckling effects"),
    dict(name="Vanadium Pentoxide", aliases=["V2O5"], category="colorant",
         oxide_analysis={"V2O5": 99.0}, loi=1.0,
         source_notes="Yellow colorant, often combined with tin or zirconium for stronger yellows"),
    dict(name="Bone Ash", aliases=["Calcium Phosphate", "Ca3(PO4)2"], category="opacifier",
         oxide_analysis={"P2O5": 44.0, "CaO": 52.0}, loi=4.0,
         source_notes="Approximate; produces opalescent/bluish effects in some glazes, classic in bone china bodies"),
    dict(name="Antimony Oxide", aliases=["Sb2O3"], category="colorant",
         oxide_analysis={"Sb2O3": 99.0}, loi=1.0,
         source_notes="Yellow colorant/opacifier, historically used in Naples yellow-type glazes"),

    # ---------------------------------------------------------------
    # Opacifiers
    # ---------------------------------------------------------------
    dict(name="Zircopax", aliases=["Zirconium Silicate", "ZrSiO4"], category="opacifier",
         oxide_analysis={"ZrO2": 65.9, "SiO2": 32.9, "Al2O3": 0.5}, loi=0.5,
         source_notes="Approximate; standard modern opacifier, more stable/less toxic than tin oxide at scale"),
    dict(name="Superpax", aliases=[], category="opacifier",
         oxide_analysis={"ZrO2": 65.0, "SiO2": 33.0}, loi=1.0,
         source_notes="Approximate; zirconium silicate opacifier, finer particle size variant"),
    dict(name="Zirconium Oxide", aliases=["Zirconia", "ZrO2"], category="opacifier",
         oxide_analysis={"ZrO2": 99.0}, loi=1.0,
         source_notes="Purified zirconium source, more refractory than zircon silicate"),

    # ---------------------------------------------------------------
    # Commercial stains — proprietary compositions, marked unverified
    # ---------------------------------------------------------------
    dict(name="Cobalt Blue Stain", aliases=["Mason 6300 series"], category="stain",
         oxide_analysis={}, loi=None,
         source_notes="Proprietary manufacturer composition — oxide breakdown not published; consult manufacturer data sheet before use in food-surface glazes",
         verified=False),
    dict(name="Chrome-Tin Pink Stain", aliases=["Mason 6020"], category="stain",
         oxide_analysis={}, loi=None,
         source_notes="Proprietary manufacturer composition — oxide breakdown not published",
         verified=False),
    dict(name="Rutile Blue Stain", aliases=[], category="stain",
         oxide_analysis={}, loi=None,
         source_notes="Proprietary manufacturer composition — oxide breakdown not published",
         verified=False),
    dict(name="Black Stain (6600 series)", aliases=["Mason 6600"], category="stain",
         oxide_analysis={}, loi=None,
         source_notes="Proprietary manufacturer composition — oxide breakdown not published",
         verified=False),
    dict(name="Turquoise Stain", aliases=[], category="stain",
         oxide_analysis={}, loi=None,
         source_notes="Proprietary manufacturer composition — oxide breakdown not published",
         verified=False),
    dict(name="Encapsulated Red Stain (Cadmium-Selenium)", aliases=["Cd/Se Red Stain"], category="stain",
         oxide_analysis={}, loi=None,
         source_notes="Proprietary encapsulated stain; cadmium/selenium-bearing — follow manufacturer guidance closely for food-surface use and firing limits",
         verified=False),

    # ---------------------------------------------------------------
    # Binders and suspension agents
    # ---------------------------------------------------------------
    dict(name="CMC (Gum Solution)", aliases=["CMC", "CMC Gum", "Gum Solution", "Carboxymethyl Cellulose"], category="other",
         oxide_analysis={}, loi=None,
         source_notes="Organic gum, sold as a weak solution in water; holds a glaze in suspension and hardens the raw surface. Burns out in the firing and adds no oxides, so add it on top of the 100% base rather than inside it",
         verified=False),

    # ---------------------------------------------------------------
    # Variable / specialty materials
    # ---------------------------------------------------------------
    dict(name="Wood Ash (unwashed)", aliases=[], category="flux",
         oxide_analysis={"CaO": 32.0, "K2O": 6.0, "SiO2": 32.0, "P2O5": 6.0, "MgO": 5.0, "Al2O3": 6.0, "Fe2O3": 2.0},
         loi=8.0,
         source_notes="Highly variable — composition depends heavily on wood species, part of tree, and burn conditions. Treat as a rough starting estimate only.",
         verified=False),
    dict(name="Volcanic Ash", aliases=[], category="flux",
         oxide_analysis={"SiO2": 68.0, "Al2O3": 14.0, "K2O": 3.0, "Na2O": 4.0, "CaO": 3.0, "Fe2O3": 3.0},
         loi=2.0, source_notes="Approximate and source-dependent; naturally fluxed volcanic glass source",
         verified=False),
    dict(name="Silicon Carbide", aliases=["SiC", "Carborundum"], category="other",
         oxide_analysis={}, loi=0.0,
         source_notes="Not an oxide source — used as a local reduction/carbon-trap agent for crystalline or crater effects; usage is by weight % addition, not chemistry"),
    dict(name="Sodium Silicate", aliases=["Water Glass"], category="other",
         oxide_analysis={"Na2O": 8.0, "SiO2": 28.0}, loi=64.0,
         source_notes="Approximate; sold as a liquid, used mainly as a deflocculant in casting slip, not a significant glaze flux at typical dosages",
         verified=False),
    dict(name="Epsom Salt", aliases=["Magnesium Sulfate", "MgSO4"], category="other",
         oxide_analysis={"MgO": 16.0}, loi=84.0,
         source_notes="Used in tiny amounts as a flocculant, not a meaningful glaze chemistry contributor at normal dosages",
         verified=False),
]
