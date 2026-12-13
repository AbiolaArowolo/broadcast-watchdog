# File:         test_glass.py
# Purpose:      Tests of the liquid glass look (core-listener/app/glass.py, the owner's request of 2026-11-19: "the whole app to have this liquid glass feel like apple design", dark ground).
#               They hold the rules that make the look safe on a monitoring wall that runs all day: every page carries the one shared layer exactly once, only the floating bars blur (a
#               blurred card is repainted on every edge and progress tick), every animation is inside "no motion preference", there is a solid fallback for people who ask for less
#               transparency, and the layer never styles an alarm (the alarm colours, glows and shapes belong to the pages' own rules).
# Inputs:       The real page builders (no network, no browser).
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/glass.py, dashboard.py, control_access.py, staff_pages.py.
"""Run: python ops/test_glass.py"""
import importlib
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core-listener"))

glass = importlib.import_module("app.glass")
dashboard = importlib.import_module("app.dashboard")
control_access = importlib.import_module("app.control_access")
staff_pages = importlib.import_module("app.staff_pages")
brand = importlib.import_module("app.brand")

# page name -> the page's text
PAGES = {
    "monitor": dashboard.render_dashboard_html("view-token-for-test"),
    "topology": dashboard.render_topology_html("view-token-for-test"),
    "reconnecting": dashboard.OFFLINE_HTML,
    "control panel": control_access.panel_page(),
    "sign in (key)": control_access.login_page(),
    "sign in (password)": control_access.login_page_password(),
    "unavailable": control_access.unavailable_page(),
    "unavailable layer": control_access.off_overlay_html(),
    "staff": staff_pages.staff_page(),
}
LAYERS = {"STYLE": glass.STYLE, "OFFLINE_STYLE": glass.OFFLINE_STYLE, "PAGE_STYLE": glass.PAGE_STYLE, "LOGIN_STYLE": glass.LOGIN_STYLE,
          "UNAVAILABLE_STYLE": glass.UNAVAILABLE_STYLE, "OVERLAY_STYLE": glass.OVERLAY_STYLE, "LIVELY_STYLE": glass.LIVELY_STYLE}
BLUR_ALLOWED = {".topbar", ".nav", ".idle-warning"}          # the floating bars and the warning that sits over the page: the only places content scrolls beneath
ALARM_WORDS = ("critical", "alarm", "siren", "staff-alert", "off-air", "standby-down")


class EveryPageTests(unittest.TestCase):
    def test_every_page_carries_the_glass_layer_exactly_once(self):
        for name, page in PAGES.items():
            self.assertEqual(len(re.findall(r"/\* liquid-glass \*/", page)), 1, name)

    def test_no_placeholder_is_left_in_any_page_style(self):
        for name, page in PAGES.items():
            head = page.split("<script", 1)[0]
            self.assertEqual(re.findall(r"__[A-Z][A-Z_]*__", head), [], name)

    def test_the_layer_is_plain_ascii_without_dashes(self):
        for name, css in LAYERS.items():
            self.assertTrue(css.isascii(), name)
            self.assertNotIn("—", css, name)
            self.assertNotIn("§", css, name)

    def test_the_sign_in_pages_get_the_short_layer_and_stay_small(self):
        self.assertLess(len(glass.LOGIN_STYLE.encode("utf-8")), 1500)


class UnavailablePageIsTheCentredDogCardTests(unittest.TestCase):
    """His words, 2026-11-23: the unavailable page is the "not authorised" card (the dog logo, WATCHDOG and CLARIXTECH GROUP, the gradient bar, the orange chip), everything CENTRED, and the
    glass feel is laid over it. The glass never replaces the card; the older shield-and-heartbeat design is gone."""
    PAGE = PAGES["unavailable"]
    LAYER = PAGES["unavailable layer"]

    def test_both_carry_the_dog_the_wordmark_the_group_line_and_the_orange_chip(self):
        for name, text in (("page", self.PAGE), ("layer", self.LAYER)):
            self.assertEqual(text.count('class="dog-aura"'), 1, name)                          # one dog, not two
            self.assertIn('<div class="wordmark">WATCHDOG</div>', text, name)
            self.assertIn('<div class="group">CLARIXTECH GROUP</div>', text, name)
            self.assertIn("<i></i>Unavailable</span>", text, name)                              # the status chip
            self.assertIn("Service temporarily unavailable", text, name)
            self.assertIn('href="/control/login"', text, name)                                  # a way in for staff

    def test_the_logo_and_the_words_are_centred_not_one_sided(self):
        for name, text in (("page", self.PAGE), ("layer", self.LAYER)):
            self.assertRegex(text, r"brandrow \{\{?[^}]*flex-direction:column[^}]*align-items:center", name)   # dog above the words, both on the centre line
            self.assertRegex(text, r"text-align:center", name)                                  # every line of text is centred
            self.assertRegex(text, r"\.actions \{\{?[^}]*justify-content:center", name)          # the row of buttons is centred (not just some button inside it)
            self.assertRegex(text, r"margin:0 auto", name)                                      # the dog itself is centred inside its row
            self.assertNotRegex(text, r"justify-content:\s*space-between", name)               # the old design put the mark at one side and the chip at the other
        self.assertRegex(self.PAGE, r"body \{\{?[^}]*display:grid; place-items:center")         # the card sits in the middle of the screen
        self.assertRegex(self.LAYER, r"#off-screen \{\{?[^}]*display:grid; place-items:center")

    def test_the_gradient_bar_runs_green_yellow_orange_along_the_top_of_the_card(self):
        self.assertRegex(self.PAGE, r"main::before \{\{?[^}]*linear-gradient\(90deg, var\(--green\), var\(--yellow\), var\(--orange\)\)")
        self.assertRegex(self.LAYER, r"\.card::before \{\{?[^}]*linear-gradient\(90deg, #3ddc97, #f5c542, #ff9a2e\)")

    def test_the_older_shield_and_heartbeat_design_is_gone(self):
        for name, text in (("page", self.PAGE), ("layer", self.LAYER)):
            self.assertNotIn('class="wave"', text, name)
            self.assertNotIn('class="lattice"', text, name)
            self.assertNotIn('class="mark"', text, name)
            self.assertNotIn('class="top"', text, name)

    def test_the_card_keeps_its_22_pixel_corners_and_the_buttons_are_not_pills(self):
        self.assertIn("border-radius:22px", self.PAGE)
        self.assertIn("border-radius:22px", self.LAYER)
        self.assertRegex(self.PAGE, r"\.button \{\{?[^}]*border-radius:12px")
        for name, css in (("UNAVAILABLE_STYLE", glass.UNAVAILABLE_STYLE), ("OVERLAY_STYLE", glass.OVERLAY_STYLE)):
            self.assertNotIn("border-radius:999px", css, name)
            self.assertNotIn("border-radius:28px", css, name)
            self.assertNotRegex(css, r"display:\s*none", name)

    def test_the_glass_is_laid_on_top_see_through_card_bright_edge_lit_top_and_no_blur(self):
        for name, css in (("UNAVAILABLE_STYLE", glass.UNAVAILABLE_STYLE), ("OVERLAY_STYLE", glass.OVERLAY_STYLE)):
            self.assertIn("rgba(12,18,30,.72)", css, name)                                    # translucent, not a solid card
            self.assertIn("inset 0 1px 0 rgba(255,255,255,.24)", css, name)                   # the lit edge along the top
            self.assertNotIn("backdrop-filter", css, name)                                    # a card never blurs
            self.assertIn("prefers-reduced-transparency:reduce", css, name)                   # and people who ask for less transparency get a solid card

    def test_the_layer_is_still_hidden_until_the_page_shows_it_and_has_no_script(self):
        self.assertRegex(self.LAYER, r'<div id="off-screen"[^>]* hidden')
        self.assertNotIn("<script", self.LAYER.lower())

    def test_the_page_still_opens_the_dashboard_by_itself_when_the_service_is_back(self):
        self.assertIn('fetch("/health"', self.PAGE)
        self.assertIn("setInterval(look, 5000)", self.PAGE)

    def test_the_dog_ids_differ_so_the_layer_cannot_borrow_the_pages_gradient(self):
        self.assertIn('id="dg-bg-page"', self.PAGE)
        self.assertIn('id="dg-bg-off"', self.LAYER)
        self.assertNotIn('id="dg-bg-page"', self.LAYER)
        self.assertNotIn('id="dg-bg-off"', self.PAGE)

    def test_the_layer_sizes_its_own_boxes_so_the_card_keeps_its_margin_on_a_phone(self):
        self.assertIn("#off-screen, #off-screen * { box-sizing:border-box; }", self.LAYER)         # scoped to the layer: the dashboard around it is untouched
        self.assertNotRegex(self.LAYER, r"(?m)^\s*\*\s*\{")


class DogLogoTests(unittest.TestCase):
    """The animated Watchdog dog (brand.py): decoration only, alive only for people who have not asked for less motion, unique ids per copy."""
    CSS = brand.DOG_STYLE

    def test_it_is_decoration_and_plain_ascii(self):
        svg = brand.dog_svg("logo", "x")
        self.assertIn('aria-hidden="true"', svg)
        self.assertIn('focusable="false"', svg)
        self.assertTrue(svg.isascii() and self.CSS.isascii())
        for bad in ("\u2014", "\u00a7"):
            self.assertNotIn(bad, svg + self.CSS)

    def test_every_animation_is_inside_no_motion_preference(self):
        outside = re.sub(r"@media \(prefers-reduced-motion:no-preference\) \{.*?\n  \}\n", "", self.CSS, flags=re.S)
        self.assertNotRegex(outside, r"animation\s*:")
        self.assertNotIn("@keyframes", outside)
        inside = self.CSS[self.CSS.index("prefers-reduced-motion:no-preference"):]
        for part in ("dog-aura", "dog-eyes", "dog-eyeglow", "dog-tag", "dog-ear-r"):            # the aura breathes, the eyes blink and glow, the tag swings, an ear twitches
            self.assertIn(part, inside)
            self.assertIn(f'class="{part}"', brand.dog_svg("logo", "x"))

    def test_the_ids_are_unique_per_copy_and_unsafe_characters_are_dropped(self):
        a, b = brand.dog_svg("logo", "one"), brand.dog_svg("logo", "two")
        for kind in ("dg-bg", "dg-gl", "dg-au"):
            self.assertIn(f'id="{kind}-one"', a)
            self.assertNotIn(f'id="{kind}-one"', b)
        odd = brand.dog_svg("logo", 'a"><script>x')
        self.assertNotIn("<script", odd)
        self.assertIn('id="dg-bg-ascriptx"', odd)


    def test_the_icon_shapes_are_the_very_strings_the_svg_draws(self):
        svg = brand.dog_svg("logo", "x")
        for shape in brand.DOG_ICON_SHAPES:
            if shape["kind"] == "path":
                self.assertIn(f'd="{shape["d"]}"', svg, shape["d"])
                self.assertIn(shape["stroke"], svg)
            elif shape["kind"] == "ellipse":
                self.assertIn(f'<ellipse cx="{shape["cx"]}" cy="{shape["cy"]}" rx="{shape["rx"]}" ry="{shape["ry"]}"', svg)
            else:
                self.assertIn(f'<circle cx="{shape["cx"]}" cy="{shape["cy"]}" r="{shape["r"]}"', svg)

    def test_the_app_icons_are_the_dog_and_the_old_bulldog_blue_is_gone(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed here (it is only needed to regenerate or inspect the icons)")
        icons = Path(__file__).resolve().parent.parent / "core-listener" / "app" / "static_icons"
        for name, size in (("icon-192.png", 192), ("icon-512.png", 512), ("icon-512-maskable.png", 512), ("apple-touch-icon.png", 180), ("favicon-32.png", 32)):
            image = Image.open(icons / name).convert("RGB")
            self.assertEqual(image.size, (size, size), name)
            pixels = list(image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata())
            yellow = sum(1 for r, g, b in pixels if r > 200 and 150 < g < 235 and b < 120)     # the dog's yellow line
            green = sum(1 for r, g, b in pixels if g > 150 and g > r + 40 and g > b + 20)      # its green eyes (loose, so the 32 px favicon's blended pixels count)
            bulldog_blue = sum(1 for r, g, b in pixels if r < 40 and 140 < g < 190 and b > 210)
            self.assertGreater(yellow, 0, name)
            self.assertGreater(green, 0, name)
            self.assertEqual(bulldog_blue, 0, f"{name} still carries the old Bulldog's blue")
        self.assertTrue(dashboard.ICON_VERSION.startswith("dog-"))                            # a new version in the manifest is what makes an installed app fetch the new icons

    def test_the_blurred_glow_sits_on_a_group_that_never_moves(self):
        svg = brand.dog_svg("logo", "x")
        moving = ("dog-aura", "dog-eyes", "dog-tag", "dog-ear-r")
        glow_group = svg[svg.index('<g fill="none" stroke-linecap="round" stroke-linejoin="round" filter='):svg.index("</g>", svg.index('stroke-linejoin="round" filter='))]
        for part in moving:
            self.assertNotIn(part, glow_group)                                                  # a moving child under a filter would redo the blur on every frame


class LivelyLayerTests(unittest.TestCase):
    """His request, 2026-11-23: colourful, living icons on every card of the control page; the Watchdog dog as the top bar's logo; and every list of items (matrix Outputs and Inputs, Encoders) drawn
    as separate glass row cards, the way the maintenance list is."""
    SUPER = PAGES["control panel"]
    ADMIN = control_access.panel_page("Kemi")
    CSS = glass.LIVELY_STYLE
    WORDS = ("shift", "controls", "maint", "matrix", "encoders", "staff", "reports", "latency")

    @staticmethod
    def luminance(rgb):
        def lin(v):
            v = v / 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = (lin(v) for v in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def colours(self):
        found = {}
        for word, rgb in re.findall(r'\.ico\[data-ico="(\w+)"\] \{ --i:(\d+,\d+,\d+); \}', self.CSS):
            found[word] = tuple(int(v) for v in rgb.split(","))
        return found

    def test_every_card_icon_carries_its_word_and_the_super_page_has_seven_the_admin_page_two(self):
        for word in ("controls", "maint", "matrix", "encoders", "staff", "reports", "latency"):
            self.assertIn(f'<span class="ico" data-ico="{word}">', self.SUPER, word)
        self.assertIn('<span class="ico" data-ico="shift">', self.ADMIN)                       # the admin's own shift card
        self.assertIn('<span class="ico" data-ico="staff">', self.ADMIN)
        self.assertNotRegex(self.SUPER + self.ADMIN, r'<span class="ico">')                    # no icon is left plain and grey

    def test_each_icon_has_its_own_colour_and_a_white_glyph_that_is_readable_on_it(self):
        colours = self.colours()
        self.assertEqual(sorted(colours), sorted(self.WORDS))
        self.assertEqual(len(set(colours.values())), len(self.WORDS))                           # eight different colours: nothing repeats
        for word, rgb in colours.items():
            ratio = 1.05 / (self.luminance(rgb) + 0.05)
            self.assertGreaterEqual(ratio, 3.0, f"{word}: a white glyph on rgb{rgb} must reach 3:1 (WCAG 2.2 non-text contrast), got {ratio:.2f}")
        self.assertIn("color:#ffffff", self.CSS)

    def test_each_glyph_moves_in_its_own_way_only_when_motion_is_welcome(self):
        media = self.CSS[self.CSS.index("@media (prefers-reduced-motion:no-preference) {"):]
        media = media[:media.index("\n}")]
        for word in self.WORDS:
            self.assertIn(f'.ico[data-ico="{word}"]', media, word)                              # shift turns, controls slide, maint rocks, matrix pops, encoders blink, staff bobs, reports float, latency beats
        self.assertIn(".ico[data-ico]::after", media)                                           # the soft coloured light under every tile
        for name in ("icoGlow", "icoSpin", "icoSlideA", "icoSlideB", "icoRock", "icoPop", "icoBlink", "icoBob", "icoBeat"):
            self.assertIn(f"@keyframes {name} ", self.CSS)
        outside = self.CSS.replace(media, "")
        self.assertNotRegex(re.sub(r"@keyframes [A-Za-z]+ \{.*?\}\s*\}", "", outside, flags=re.S), r"animation\s*:")

    def test_the_top_bar_logo_is_the_dog_on_both_pages_and_the_old_shield_is_gone(self):
        for name, page in (("super", self.SUPER), ("admin", self.ADMIN)):
            self.assertRegex(page, r'<div class="mark" aria-hidden="true"><svg class="dog-logo dog"', name)
            self.assertEqual(page.count('class="dog-aura"'), 1, name)
            self.assertNotIn("M12 3l7 3v5.5", page, name)                                       # the old shield path
            self.assertNotIn("__DOG__", page, name)
            self.assertIn("/* the Watchdog dog (brand.py) */", page, name)                      # its css travels with it
        self.assertIn(".topbar .mark .dog { width:100%; height:100%; }", self.CSS)
        self.assertIn("@media (max-width:640px) { .topbar .mark { width:40px; height:40px; } }", self.CSS)

    def test_the_matrix_and_encoder_tables_are_stacks_of_separate_glass_row_cards(self):
        self.assertIn("border-collapse:separate; border-spacing:0 10px;", self.CSS)             # a gap between rows: one card per row
        self.assertIn("border-radius:16px 0 0 16px", self.CSS)                                  # the first cell rounds the left end of the card
        self.assertIn("border-radius:0 16px 16px 0", self.CSS)                                  # the last cell rounds the right end
        self.assertIn("tbody tr > :only-child { border-radius:16px; }", self.CSS)               # a one-cell row (the restart question) is a whole card
        self.assertIn("table.enc-table tr.enc-confirm", self.CSS)
        phone = self.CSS[self.CSS.index("@media (max-width:640px) {\n  .mx-wrap"):]
        for label in ('#mx-outputs td:nth-of-type(1)::before { content:"Carrying now"; }', '#mx-outputs td:nth-of-type(2)::before { content:"Goes to"; }',
                      '#mx-inputs td:nth-of-type(1)::before { content:"Feeding now"; }', '#enc-rows td:nth-of-type(1)::before { content:"Address"; }',
                      '#enc-rows td:nth-of-type(2)::before { content:"Status"; }', '#enc-rows td:nth-of-type(3)::before { content:"Last restart from here"; }'):
            self.assertIn(label, phone)                                                         # on a phone each row is a card whose lines are named
        self.assertIn("table.mx-table thead { position:absolute;", phone)                       # the header row stays for screen readers, out of sight
        self.assertNotIn("display:none", self.CSS)                                              # nothing is hidden in a way that removes it from the page
        self.assertNotIn("backdrop-filter", self.CSS)                                           # a row card never blurs

    def test_the_layer_is_in_both_panel_pages_exactly_once(self):
        for name, page in (("super", self.SUPER), ("admin", self.ADMIN)):
            self.assertEqual(page.count("/* lively */"), 1, name)
            self.assertEqual(page.count("/* end lively */"), 1, name)
            self.assertEqual(len(re.findall(r"/\* liquid-glass \*/", page)), 1, name)           # the glass layer is still there once, and the lively one comes after it
            self.assertGreater(page.index("/* lively */"), page.index("/* liquid-glass */"), name)


class SimpleHeadersTests(unittest.TestCase):
    """His words, 2026-11-23: "remove this on all headers ... Maintenance (nothing should be written under the header, remove none too) ... no explain or guides, it should always be simple", "instead of
    AV Matrix Control just make video hub". A card header shows its title and nothing else; what a page's own script still writes there is kept for screen readers only."""
    SUPER = PAGES["control panel"]
    ADMIN = control_access.panel_page("Kemi")

    @staticmethod
    def titles(page):
        return [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<h2>(.*?)</h2>", page.split("<script", 1)[0], flags=re.S)]

    def test_the_super_users_cards_are_exactly_these_titles_in_this_order(self):
        self.assertEqual(self.titles(self.SUPER), ["Controls", "Maintenance", "Video Hub", "Encoders", "Staff", "Incident reports", "Latency"])

    def test_the_admins_cards_are_these_titles(self):
        self.assertEqual(self.titles(self.ADMIN), ["My shift", "Video Hub", "Encoders", "Staff", "Incident reports"])

    def test_no_header_has_a_visible_line_under_it(self):
        for name, page in (("super", self.SUPER), ("admin", self.ADMIN)):
            head = page.split("<script", 1)[0]
            self.assertNotIn('class="sub"', head, name)                                   # a sub line that is not screen-reader-only
            self.assertEqual(len(re.findall(r'class="sub sr"', head)), 3 if name == "super" else 2, name)   # the matrix, encoders and (super only) latency lines the page's script writes
        self.assertIn(".sub.sr { position:absolute;", glass.LIVELY_STYLE)

    def test_the_counts_beside_a_title_are_for_screen_readers_only(self):
        for name, page in (("super", self.SUPER), ("admin", self.ADMIN)):
            for ident in ("slots", "rep-count") + (("maint-count",) if name == "super" else ()):
                self.assertIn(f'<span id="{ident}" class="sr"></span>', page, f"{name}: {ident}")

    def test_the_guides_and_explanations_are_gone(self):
        for sentence in ("AV Matrix Control", "Switch one playout", "Alarms stay off for a playout", "Sign-ins, shifts and the failures", "Every failure: the clip", "When each node last heard each studio",
                         "Restart a stream encoder from here", "Studios report about every", "People who sign in on the same page", "Who is on shift and the failures staff are working",
                         "Start and finish your own shift", "The red button is the one in force", "Reading the matrix ...", "Checking the encoders ..."):
            for name, page in (("super", self.SUPER), ("admin", self.ADMIN)):
                self.assertNotIn(sentence, page.split("<script", 1)[0], f"{name}: {sentence}")


class ToolbarIsOneBoxTests(unittest.TestCase):
    """His words, 2026-11-23, about the row of buttons under the dashboard header: "all this should also be in a unique single box"."""
    MONITOR = PAGES["monitor"]

    def test_every_button_and_the_stream_state_sit_inside_the_one_toolbar_element(self):
        start = self.MONITOR.index('<div class="toolbar">')
        end = self.MONITOR.index("</div>", start)                                          # the toolbar holds no other div, so its first closing tag is its own
        box = self.MONITOR[start:end]
        for ident in ("sound-toggle", "mute-toggle", "awake-toggle", "shift-chip", "install-app", "stream-pill"):
            self.assertIn(f'id="{ident}"', box, ident)
        self.assertEqual(self.MONITOR.count('<div class="toolbar">'), 1)

    def test_the_toolbar_is_drawn_as_a_glass_box_like_the_other_panels_and_never_blurs(self):
        rule = re.search(r"((?:\.[a-z-]+, )+\.toolbar) \{([^}]*)\}", glass.STYLE)
        self.assertIsNotNone(rule, "the toolbar must be in the panel rule")
        self.assertIn("border-radius:var(--radius)", rule.group(2))
        self.assertIn("background:var(--glass-fill)", rule.group(2))
        self.assertNotIn("backdrop-filter", rule.group(2))
        self.assertIn(".toolbar { padding:8px 10px; gap:8px; }", glass.STYLE)


class SafetyRuleTests(unittest.TestCase):
    @staticmethod
    def rules(css):
        """(selector, declarations) of every plain rule, including those inside @media and @supports blocks."""
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)                    # comments are not rules
        return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}@;][^{}]*)\{([^{}]*)\}", css)]

    def test_only_the_floating_bars_blur(self):
        for name, css in LAYERS.items():
            for selector, decls in self.rules(css):
                if re.search(r"backdrop-filter:\s*blur", decls):
                    for one in (s.strip() for s in selector.split(",")):
                        self.assertIn(one, BLUR_ALLOWED, f"{name}: {one} must not blur (it would be repainted on every edge)")

    def test_every_blurred_bar_has_a_no_blur_fallback(self):
        for name in ("STYLE", "PAGE_STYLE"):
            css = LAYERS[name]
            self.assertIn("@supports not", css, name)
            self.assertIn("prefers-reduced-transparency", css, name)
            self.assertRegex(css, r"prefers-reduced-transparency:\s*reduce\)[^@]*backdrop-filter:\s*none", name)

    def test_every_animation_is_inside_no_motion_preference(self):
        for name, css in LAYERS.items():
            outside = re.sub(r"@media \(prefers-reduced-motion:no-preference\) \{.*?\n\}", "", css, flags=re.S)
            outside = re.sub(r"@keyframes [A-Za-z]+ \{.*?\}\s*\}", "", outside, flags=re.S)
            outside = re.sub(r"@keyframes [A-Za-z]+ \{[^\n]*\n", "", outside)
            self.assertNotRegex(outside, r"animation\s*:", name)

    def test_the_layer_never_styles_an_alarm(self):
        for name, css in LAYERS.items():
            for selector, _decls in self.rules(css):
                for word in ALARM_WORDS:
                    self.assertNotIn(word, selector, f"{name}: {selector}")

    def test_the_feed_orange_stays_inside_its_marked_region(self):
        css = glass.STYLE
        inside = css[css.index("/* feed-glass */"):css.index("/* end feed-glass */")]
        outside = css.replace(inside, "")
        self.assertNotRegex(outside, r"var\(--feed(?:-rgb|-ink)?\)")
        self.assertIn("var(--feed-rgb)", inside)

    def test_secondary_text_is_light_enough_over_glass(self):
        muted = re.search(r"--muted:\s*#([0-9a-fA-F]{6})", glass.STYLE).group(1)
        r, g, b = (int(muted[i:i + 2], 16) for i in (0, 2, 4))

        def lin(v):
            v /= 255
            return v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4

        lum = .2126 * lin(r) + .7152 * lin(g) + .0722 * lin(b)
        # against a deliberately bright glass pixel (a card over the strongest violet glow at the bottom of the screen, measured on the real page at about this colour)
        bg = (55, 52, 88)
        bg_lum = .2126 * lin(bg[0]) + .7152 * lin(bg[1]) + .0722 * lin(bg[2])
        self.assertGreaterEqual((lum + .05) / (bg_lum + .05), 4.5)


if __name__ == "__main__":
    unittest.main(verbosity=1)
