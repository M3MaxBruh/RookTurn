"""Keep the dashboard's shared shape, type and color rules in one place."""
import re
import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "src" / "index.html"


class DashboardStyle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = PAGE.read_text()
        cls.css = re.sub(r"/\*.*?\*/", "", cls.page.split("<style>")[1].split("</style>")[0], flags=re.S)

    def test_scale(self):
        for group, sizes in (("radius", [8, 12, 16]), ("type", [11, 12, 13, 15, 20, 26])):
            tokens = re.findall(r"(--" + group + r"-[\w-]+)\s*:\s*(\d+)px", self.css)
            self.assertEqual(sorted(int(value) for _, value in tokens), sizes)
            allowed = {"var(" + name + ")" for name, _ in tokens}
            if group == "radius":
                for value in re.findall(r"\bborder-(?:[\w-]+-)?radius\s*:\s*([^;}]+)", self.css):
                    # Square corners on bubbles and sidebar, and circular elements.
                    for part in value.split():
                        self.assertIn(part, allowed | {"0", "50%", "100%"})
            else:
                for prop, value in re.findall(r"\b(font-size|font)\s*:\s*([^;}]+)", self.css):
                    if prop == "font":
                        value = value.split()[0].split("/")[0]
                    self.assertIn(value, allowed | {"inherit"})

    def test_no_legacy_purple(self):
        # Look for retired colors in both CSS and inline SVG. Keep Codex violet.
        retired = set("""
            #18112e4a #19133532 #1b134509 #1b17355e #1d1d2e #242339 #25214607 #27214527
            #28214024 #38335755 #473e70 #4b329735 #57546d #7655ee17 #8b6dff26 #8b6dff40
            #8c76ed47 #918da7 #9875ed #a891fa55 #a891fa88 #aa93f3 #aaa8bf #b0adc5 #b3b2c1
            #b6b4c5 #b9b5cf #bca7ff #bdbbce #c1bfd2 #c4bfdc #c6c4d2 #cbc7dc #cdcbd9 #d3c8fc
            #d3c8ff #d5d1e9 #dad3f3 #e0d5ff #e2dbfc #e6e0ff #ebe9f7 #eeedf7 #f1edf9 #faf9ff
        """.split())
        colors = set(re.findall(r"#[a-f0-9]{6}(?:[a-f0-9]{2})?\b", self.page.lower()))
        self.assertFalse(colors & retired, sorted(colors & retired))


if __name__ == "__main__":
    unittest.main()
