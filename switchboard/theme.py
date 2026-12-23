"""One look for the tray icon, the patch bay and the phone page: a dark technical
rack-mount matrix console (anodized gunmetal, machined steel jacks, shielded
data-bus patch cables, and a crisp green matrix terminal)."""

# Chassis & rack-mount surfaces
CHASSIS_DARK = "#070a0c"
CHASSIS = "#0d1216"
CHASSIS_GRID = "#131c22"
CHASSIS_LIGHT = "#1a252d"

# Machined steel / anodized aluminum hardware
STEEL = "#182128"
STEEL_LIGHT = "#3a4c59"
STEEL_DARK = "#0b1014"
JACK_HOLE = "#030506"
ENGRAVE = "#a8c0cf"

# Matrix & status LEDs
AMBER = "#ffb02e"
AMBER_GLOW = "#6e4607"
AMBER_DIM = "#2b1d06"
RED = "#ff3b30"
RED_DIM = "#420f0c"

PHOSPHOR_BG = "#020905"
PHOSPHOR_LINE = "#04120a"
PHOSPHOR = "#00ff66"
PHOSPHOR_MID = "#1eb85c"
PHOSPHOR_DIM = "#0f522a"

# Shielded data-bus patch cable
CABLE = "#0f171c"
CABLE_WEAVE = "#1eb85c"
BEZEL = "#050708"

# Backward-compatible aliases for tray icon & callers
WALNUT_DARK = CHASSIS_DARK
WALNUT = CHASSIS
WALNUT_GRAIN = CHASSIS_GRID
WALNUT_LIGHT = CHASSIS_LIGHT
BRASS = STEEL
BRASS_LIGHT = STEEL_LIGHT
BRASS_DARK = STEEL_DARK

MONO = ("Consolas", "Cascadia Mono", "Courier New")
PLATE = ("Consolas", "Bahnschrift Condensed", "Courier New")

# Tray icon and status words -> lamp colour
HOLDER_COLORS = {
    "green": PHOSPHOR,
    "amber": AMBER,
    "red": RED,
    "grey": "#5c6b73",
}
