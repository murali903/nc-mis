"""The labour screens: every address they link to is a page the module declares, and no labour
address is written outside the module's own folder."""
import re
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parents[3] / "web" / "js"
LABOUR = JS / "labour"


def patterns() -> list[str]:
    found = []
    for f in LABOUR.glob("*.js"):
        for block in re.findall(r"Routes = \[(.*?)\];", f.read_text(encoding="utf-8"), re.S):
            found += re.findall(r"\['(/[^']*)'", block)
    return found


def fits(path: str, pats: list[str]) -> bool:
    parts = [p for p in path.split("/") if p]
    for pat in pats:
        pp = [p for p in pat.split("/") if p]
        if len(pp) == len(parts) and all(a.startswith(":") or a == b for a, b in zip(pp, parts)):
            return True
    return False


class LabourLinks(unittest.TestCase):
    def test_every_labour_route_is_under_labour(self):
        pats = patterns()
        self.assertTrue(pats)
        self.assertTrue(all(p == "/labour" or p.startswith("/labour/") for p in pats), pats)

    def test_every_link_in_the_labour_screens_has_a_page(self):
        pats = patterns()
        missing = []
        for f in LABOUR.glob("*.js"):
            for m in re.finditer(r"""['"`]#(/[a-z][^'"`?$]*)""", f.read_text(encoding="utf-8")):
                path = m.group(1)
                # an address ending in "/" has an id added after it, and sometimes a second part (a date, "edit")
                probes = [path + "x", path + "x/x"] if path.endswith("/") else [path]
                if not any(fits(p, pats) for p in probes):
                    missing.append((f.name, path))
        self.assertEqual(missing, [])

    def test_labour_addresses_are_written_only_inside_the_module(self):
        outside = [f.name for f in JS.glob("*.js") if re.search(r"""['"`]#/labour""", f.read_text(encoding="utf-8"))]
        self.assertEqual(outside, [])

    def test_screens_are_drawn_with_mount_not_replaceChildren(self):
        # replaceChildren prints a list or an empty slot as text ("[object HTMLDivElement]", "null"); mount() from lib.js does not
        bad = [f.name for f in LABOUR.glob("*.js") if ".replaceChildren(" in f.read_text(encoding="utf-8")]
        self.assertEqual(bad, [])

    def test_app_js_touches_the_module_in_one_import(self):
        text = (JS / "app.js").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"from './labour/", text)), 1)


if __name__ == "__main__":
    unittest.main()
