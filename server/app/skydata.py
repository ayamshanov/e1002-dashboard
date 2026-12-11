"""Catalogues for the Night tab: bright stars, constellation lines, deep-sky objects, meteor showers, eclipses, facts.
Only ids and numbers live here; every name and fact text is in the locale files (group "sky", keyed by these ids).
Star coordinates are J2000."""

# id: (RA hours, RA minutes, Dec degrees, magnitude)
_S = {
    "polaris": (2, 31.8, 89.26, 2.0),
    "dubhe": (11, 3.7, 61.75, 1.8), "merak": (11, 1.8, 56.38, 2.4),
    "phecda": (11, 53.8, 53.69, 2.4), "megrez": (12, 15.4, 57.03, 3.3),
    "alioth": (12, 54.0, 55.96, 1.8), "mizar": (13, 23.9, 54.93, 2.2),
    "alkaid": (13, 47.5, 49.31, 1.9),
    "yildun": (17, 32.2, 86.59, 4.3), "epsumi": (16, 46.3, 82.04, 4.2),
    "zetumi": (15, 44.1, 77.79, 4.3), "etaumi": (16, 17.5, 75.76, 5.0),
    "pherkad": (15, 20.7, 71.83, 3.0), "kochab": (14, 50.7, 74.16, 2.1),
    "caph": (0, 9.2, 59.15, 2.3), "schedar": (0, 40.5, 56.54, 2.2),
    "gamcas": (0, 56.7, 60.72, 2.5), "ruchbah": (1, 25.8, 60.24, 2.7),
    "segin": (1, 54.4, 63.67, 3.4),
    "betelgeuse": (5, 55.2, 7.41, 0.5), "bellatrix": (5, 25.1, 6.35, 1.6),
    "mintaka": (5, 32.0, -0.30, 2.2), "alnilam": (5, 36.2, -1.20, 1.7),
    "alnitak": (5, 40.8, -1.94, 1.8), "saiph": (5, 47.8, -9.67, 2.1),
    "rigel": (5, 14.5, -8.20, 0.1), "meissa": (5, 35.1, 9.93, 3.5),
    "aldebaran": (4, 35.9, 16.51, 0.9), "elnath": (5, 26.3, 28.61, 1.7),
    "zetatau": (5, 37.6, 21.14, 3.0), "epstau": (4, 28.6, 19.18, 3.5),
    "gamtau": (4, 19.8, 15.63, 3.7),
    "castor": (7, 34.6, 31.89, 1.6), "pollux": (7, 45.3, 28.03, 1.1),
    "alhena": (6, 37.7, 16.40, 1.9), "mebsuta": (6, 43.9, 25.13, 3.1),
    "tejat": (6, 22.9, 22.51, 2.9), "wasat": (7, 20.1, 21.98, 3.5),
    "capella": (5, 16.7, 46.00, 0.1), "menkalinan": (5, 59.5, 44.95, 1.9),
    "mahasim": (5, 59.7, 37.21, 2.6), "iotaaur": (4, 57.0, 33.17, 2.7),
    "sirius": (6, 45.1, -16.72, -1.5), "mirzam": (6, 22.7, -17.96, 2.0),
    "adhara": (6, 58.6, -28.97, 1.5), "wezen": (7, 8.4, -26.39, 1.8),
    "aludra": (7, 24.1, -29.30, 2.4),
    "procyon": (7, 39.3, 5.22, 0.4), "gomeisa": (7, 27.2, 8.29, 2.9),
    "alphard": (9, 27.6, -8.66, 2.0),
    "regulus": (10, 8.4, 11.97, 1.4), "etaleo": (10, 7.3, 16.76, 3.5),
    "algieba": (10, 20.0, 19.84, 2.0), "zosma": (11, 14.1, 20.52, 2.6),
    "chertan": (11, 14.2, 15.43, 3.3), "denebola": (11, 49.1, 14.57, 2.1),
    "spica": (13, 25.2, -11.16, 1.0),
    "arcturus": (14, 15.7, 19.18, -0.05), "izar": (14, 45.0, 27.07, 2.4),
    "seginus": (14, 32.1, 38.31, 3.0), "muphrid": (13, 54.7, 18.40, 2.7),
    "antares": (16, 29.4, -26.43, 1.1), "graffias": (16, 5.4, -19.81, 2.6),
    "dschubba": (16, 0.3, -22.62, 2.3), "sigsco": (16, 21.2, -25.59, 2.9),
    "tausco": (16, 35.9, -28.22, 2.8), "epssco": (16, 50.2, -34.29, 2.3),
    "shaula": (17, 33.6, -37.10, 1.6),
    "vega": (18, 36.9, 38.78, 0.0), "zetlyr": (18, 44.8, 37.61, 4.1),
    "dellyr": (18, 54.5, 36.90, 4.2), "sheliak": (18, 50.1, 33.36, 3.5),
    "sulafat": (18, 58.9, 32.69, 3.3),
    "deneb": (20, 41.4, 45.28, 1.2), "sadr": (20, 22.2, 40.26, 2.2),
    "albireo": (19, 30.7, 27.96, 3.1), "gienah": (20, 46.2, 33.97, 2.5),
    "delcyg": (19, 45.0, 45.13, 2.9),
    "altair": (19, 50.8, 8.87, 0.8), "tarazed": (19, 46.3, 10.61, 2.7),
    "alshain": (19, 55.3, 6.41, 3.7),
    "markab": (23, 4.8, 15.21, 2.5), "scheat": (23, 3.8, 28.08, 2.4),
    "algenib": (0, 13.2, 15.18, 2.8), "alpheratz": (0, 8.4, 29.09, 2.1),
    "mirach": (1, 9.7, 35.62, 2.1), "almach": (2, 3.9, 42.33, 2.1),
    "mirfak": (3, 24.3, 49.86, 1.8), "algol": (3, 8.2, 40.96, 2.1),
    "deltaper": (3, 42.9, 47.79, 3.0), "zetper": (3, 54.1, 31.88, 2.9),
    "hamal": (2, 7.2, 23.46, 2.0), "fomalhaut": (22, 57.7, -29.62, 1.2),
}
STARS = {k: {"ra": (v[0] + v[1] / 60.0) * 15.0, "dec": v[2], "mag": v[3]} for k, v in _S.items()}

# constellation id: polylines of star ids (names: sky.constellations)
CONSTELLATIONS = {
    "ursamajor": [["dubhe", "merak", "phecda", "megrez", "dubhe"], ["megrez", "alioth", "mizar", "alkaid"]],
    "ursaminor": [["polaris", "yildun", "epsumi", "zetumi", "etaumi", "pherkad", "kochab", "zetumi"]],
    "cassiopeia": [["caph", "schedar", "gamcas", "ruchbah", "segin"]],
    "orion": [["meissa", "betelgeuse", "alnitak", "saiph", "rigel", "mintaka", "bellatrix", "meissa"], ["alnitak", "alnilam", "mintaka"]],
    "taurus": [["gamtau", "aldebaran", "epstau", "elnath"], ["aldebaran", "zetatau"]],
    "gemini": [["castor", "mebsuta", "tejat"], ["pollux", "wasat", "alhena"]],
    "auriga": [["capella", "menkalinan", "mahasim", "elnath", "iotaaur", "capella"]],
    "canismajor": [["mirzam", "sirius", "wezen", "adhara"], ["wezen", "aludra"]],
    "canisminor": [["procyon", "gomeisa"]],
    "leo": [["regulus", "etaleo", "algieba", "zosma", "denebola", "chertan", "regulus"]],
    "bootes": [["muphrid", "arcturus", "izar", "seginus"]],
    "virgo": [["spica"]],
    "lyra": [["vega", "zetlyr", "dellyr", "sulafat", "sheliak", "zetlyr"]],
    "cygnus": [["deneb", "sadr", "albireo"], ["delcyg", "sadr", "gienah"]],
    "aquila": [["tarazed", "altair", "alshain"]],
    "scorpius": [["graffias", "dschubba", "sigsco", "antares", "tausco", "epssco", "shaula"]],
    "pegasus": [["alpheratz", "scheat", "markab", "algenib", "alpheratz"]],
    "andromeda": [["alpheratz", "mirach", "almach"]],
    "perseus": [["deltaper", "mirfak", "algol"], ["mirfak", "zetper"]],
}

# deep-sky objects: id: (RA hours, RA minutes, Dec degrees) (names: sky.deep_sky)
DSO = {
    "pleiades": (3, 47.0, 24.12),
    "m31": (0, 42.7, 41.27),
    "m42": (5, 35.3, -5.39),
}

# star dot colour on the map (white by default)
STAR_COLOR = {"betelgeuse": "#f00", "antares": "#f00", "aldebaran": "#ff0", "arcturus": "#ff0", "capella": "#ff0",
              "pollux": "#ff0", "alphard": "#ff0", "kochab": "#ff0"}

# planet id: colour (names: sky.planets; zodiac constellation names: sky.zodiac)
PLANET_COLOR = {"mercury": "#0a0", "venus": "#fff", "mars": "#f00", "jupiter": "#ff0", "saturn": "#ff0"}

# meteor showers: (id, month, day of maximum, ZHR) (names: sky.meteor_showers)
SHOWERS = [("quadrantids", 1, 3, 80), ("lyrids", 4, 22, 18), ("eta_aquariids", 5, 6, 50), ("perseids", 8, 12, 100),
           ("orionids", 10, 21, 20), ("leonids", 11, 17, 15), ("geminids", 12, 14, 120), ("ursids", 12, 22, 10)]

# eclipses (UTC dates): (year, month, day, kind) (names: sky.eclipses)
ECLIPSES = [(2026, 2, 17, "solar_annular"), (2026, 3, 3, "lunar_total"), (2026, 8, 12, "solar_total"), (2026, 8, 28, "lunar_partial"),
            (2027, 2, 6, "solar_annular"), (2027, 2, 20, "lunar_penumbral"), (2027, 7, 18, "lunar_penumbral"), (2027, 8, 2, "solar_total"),
            (2027, 8, 17, "lunar_penumbral"), (2028, 1, 12, "lunar_partial"), (2028, 1, 26, "solar_annular"), (2028, 7, 6, "lunar_partial"),
            (2028, 7, 22, "solar_total"), (2028, 12, 31, "lunar_total")]

# Facts (texts: sky.facts), in the order they rotate. The subject is a star/planet/deep-sky id, "moon" or "cassiopeia";
# the tab shows a fact about something that is above the horizon right now.
FACT_SUBJECTS = ["betelgeuse", "rigel", "sirius", "polaris", "dubhe", "mizar", "arcturus", "vega", "deneb", "altair", "capella",
                 "aldebaran", "pleiades", "procyon", "regulus", "antares", "algol", "castor", "pollux", "cassiopeia", "m31", "m42",
                 "moon", "jupiter", "saturn", "mars", "venus", "mercury"]
