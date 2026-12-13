# File:         brand.py
# Purpose:      The Watchdog's dog logo, in ONE place, for every page that shows the brand beside the control side of the app (his request, 2026-11-23: "the dog logo should be the logo to use for the
#               Watchdog, make it live, not static and boring, and colourful"). It is the yellow line-art dog with the green eyes and the orange collar that the "not authorised" card has had since
#               2026-11-02, drawn the same way, with life added: the eyes blink and glow, the collar tag swings, a soft aura breathes behind the head, and an ear twitches now and then.
# Inputs:       A CSS class for the svg and a short unique id (so two copies on one page, or one copy inside the dashboard's overlay, never share a gradient or filter id).
# Outputs:      dog_svg(css_class, uid) -> the svg text; DOG_STYLE -> the css that animates it (to be put once in a page that shows a dog); DOG_ICON_SHAPES + DOG_VIEWBOX -> the same
#               drawing as plain shapes, which ops/make_icons.py draws with Pillow into the app icons.
# Dependencies: Python standard library only.
"""Why it is shaped like this (plain words).

The animation moves only what can move cheaply: opacity and transform on a few small parts. The blurred glow around the lines is a fixed filter on a group that never moves (a moving child under a
filter would redo the blur on every frame), and the animated parts (the eyes, the tag, the aura) sit OUTSIDE that group. Every animation is inside "no motion preference", so a person who asked for
less motion, or a very slow browser that honours it, sees the same still dog as before. The logo is decoration (aria-hidden): the words beside it carry the meaning.
"""

DOG_STYLE = """
  /* the Watchdog dog (brand.py) */
  .dog { display:block; overflow:visible; }
  @media (prefers-reduced-motion:no-preference) {
    .dog .dog-aura { transform-box:fill-box; transform-origin:center; animation:dogAura 3.8s ease-in-out infinite; }
    .dog .dog-eyes { transform-box:fill-box; transform-origin:center; animation:dogBlink 5.6s ease-in-out infinite; }
    .dog .dog-eyeglow { animation:dogEyeGlow 2.4s ease-in-out infinite alternate; }
    .dog .dog-tag { transform-box:view-box; transform-origin:60px 99px; animation:dogSwing 3.2s ease-in-out infinite; }
    .dog .dog-ear-r { transform-box:fill-box; transform-origin:0% 100%; animation:dogEar 7s ease-in-out infinite; }
    @keyframes dogAura { 0%, 100% { opacity:.38; transform:scale(.94); } 50% { opacity:.9; transform:scale(1.06); } }
    @keyframes dogBlink { 0%, 90%, 100% { transform:scaleY(1); } 94% { transform:scaleY(.12); } }
    @keyframes dogEyeGlow { from { opacity:.25; } to { opacity:.85; } }
    @keyframes dogSwing { 0%, 100% { transform:rotate(-9deg); } 50% { transform:rotate(9deg); } }
    @keyframes dogEar { 0%, 84%, 100% { transform:rotate(0deg); } 88% { transform:rotate(-9deg); } 92% { transform:rotate(4deg); } }
  }
"""


# The drawing, in one place. dog_svg() writes these very strings into the svg, and DOG_ICON_SHAPES lists them as plain data for ops/make_icons.py, so the page and the app icons cannot drift
# apart (a test checks every string below is in the svg). Only M, L, V, Q and Z are used, so a small rasteriser can draw them without an svg renderer.
DOG_VIEWBOX = 120
_YELLOW, _ORANGE, _GREEN, _INK = "#f5c542", "#ff9a2e", "#3ddc97", "#0a0f18"
_OUTLINE = "M28 20 L36 48 L30 62 L38 84 L50 94 L60 97 L70 94 L82 84 L90 62 L84 48 L92 20 L72 34 L60 32 L48 34 Z"
_EAR_LEFT = "M31 31 L38 43"
_CREST = "M60 34 L60 46"
_MUZZLE = "M48 64 L72 64 L68 86 L52 86 Z"
_MOUTH = "M60 72 V78 M53 81 Q56.5 85 60 78 Q63.5 85 67 81"
_COLLAR = "M34 91 Q60 109 86 91"
_EAR_RIGHT = "M89 31 L82 43"
_EYES = "M41 56 L53 60 M79 56 L67 60"
_TAG_STEM = "M60 106 V109"

DOG_ICON_SHAPES = (
    {"kind": "path", "d": _OUTLINE, "stroke": _YELLOW, "width": 3.6},
    {"kind": "path", "d": _EAR_LEFT, "stroke": _ORANGE, "width": 3.2},
    {"kind": "path", "d": _CREST, "stroke": _YELLOW, "width": 3},
    {"kind": "path", "d": _MUZZLE, "stroke": _YELLOW, "width": 2.8},
    {"kind": "path", "d": _MOUTH, "stroke": _YELLOW, "width": 2.4},
    {"kind": "path", "d": _COLLAR, "stroke": _ORANGE, "width": 4.8},
    {"kind": "ellipse", "cx": 60, "cy": 68.5, "rx": 6.2, "ry": 3.6, "fill": _YELLOW},
    {"kind": "path", "d": _EAR_RIGHT, "stroke": _ORANGE, "width": 3.2},
    {"kind": "path", "d": _EYES, "stroke": _GREEN, "width": 4.4},
    {"kind": "circle", "cx": 60, "cy": 106, "r": 6.6, "fill": _INK, "stroke": _YELLOW, "width": 2.6},
    {"kind": "circle", "cx": 60, "cy": 104.8, "r": 1.7, "fill": _YELLOW},
    {"kind": "path", "d": _TAG_STEM, "stroke": _YELLOW, "width": 2},
)


def dog_svg(css_class: str = "dog", uid: str = "a") -> str:
    """The dog as an inline svg (120 x 120). `uid` makes the gradient and filter ids unique on the page (letters, digits and dashes only)."""
    safe = "".join(ch for ch in str(uid) if ch.isalnum() or ch == "-") or "a"
    bg, glow, aura = f"dg-bg-{safe}", f"dg-gl-{safe}", f"dg-au-{safe}"
    return (
        f'<svg class="{css_class} dog" viewBox="0 0 120 120" aria-hidden="true" focusable="false">'
        f'<defs>'
        f'<radialGradient id="{bg}" cx="50%" cy="36%" r="68%"><stop offset="0" stop-color="#1c2a3d"/><stop offset="1" stop-color="#0a0f18"/></radialGradient>'
        f'<radialGradient id="{aura}" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="#ff9a2e" stop-opacity=".55"/><stop offset=".6" stop-color="#f5c542" stop-opacity=".16"/><stop offset="1" stop-color="#f5c542" stop-opacity="0"/></radialGradient>'
        f'<filter id="{glow}" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="2.4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        f'</defs>'
        f'<rect x="2" y="2" width="116" height="116" rx="27" fill="url(#{bg})" stroke="#26354a" stroke-width="2"/>'
        f'<circle class="dog-aura" cx="60" cy="62" r="50" fill="url(#{aura})"/>'
        f'<g fill="none" stroke-linecap="round" stroke-linejoin="round" filter="url(#{glow})">'
        f'<path d="{_OUTLINE}" stroke="{_YELLOW}" stroke-width="3.6"/>'
        f'<path d="{_EAR_LEFT}" stroke="{_ORANGE}" stroke-width="3.2"/>'
        f'<path d="{_CREST}" stroke="{_YELLOW}" stroke-width="3"/>'
        f'<path d="{_MUZZLE}" stroke="{_YELLOW}" stroke-width="2.8"/>'
        f'<path d="{_MOUTH}" stroke="{_YELLOW}" stroke-width="2.4"/>'
        f'<path d="{_COLLAR}" stroke="{_ORANGE}" stroke-width="4.8"/>'
        f'</g>'
        f'<ellipse cx="60" cy="68.5" rx="6.2" ry="3.6" fill="{_YELLOW}"/>'
        f'<path class="dog-ear-r" d="{_EAR_RIGHT}" fill="none" stroke="{_ORANGE}" stroke-width="3.2" stroke-linecap="round"/>'
        f'<g class="dog-eyes" fill="none" stroke-linecap="round">'
        f'<path class="dog-eyeglow" d="{_EYES}" stroke="{_GREEN}" stroke-width="9" opacity=".35"/>'
        f'<path d="{_EYES}" stroke="{_GREEN}" stroke-width="4.4"/>'
        f'</g>'
        f'<g class="dog-tag">'
        f'<circle cx="60" cy="106" r="6.6" fill="{_INK}" stroke="{_YELLOW}" stroke-width="2.6"/>'
        f'<circle cx="60" cy="104.8" r="1.7" fill="{_YELLOW}"/><path d="{_TAG_STEM}" stroke="{_YELLOW}" stroke-width="2" stroke-linecap="round"/>'
        f'</g>'
        f'</svg>'
    )
