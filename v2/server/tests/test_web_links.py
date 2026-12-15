"""Every address the front end links or redirects to must be a page the router knows."""
import re
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "web" / "js"


def patterns():
    found = []
    for f in JS.glob("*.js"):
        for block in re.findall(r"Routes = \[(.*?)\];", f.read_text(encoding="utf-8"), re.S):
            found += re.findall(r"\['(/[^']*)'", block)
    return found


def fits(path, pats):
    parts = [p for p in path.split("/") if p]
    for pat in pats:
        pp = [p for p in pat.split("/") if p]
        if len(pp) == len(parts) and all(a.startswith(":") or a == b for a, b in zip(pp, parts)):
            return True
    return False


class WebLinks(unittest.TestCase):
    def test_every_hash_link_has_a_page(self):
        pats = patterns()
        self.assertGreater(len(pats), 20)
        missing = []
        for f in JS.glob("*.js"):
            for m in re.finditer(r"""['"`]#(/[a-z][^'"`?$]*)""", f.read_text(encoding="utf-8")):
                path = m.group(1)
                if path.rstrip("/") in ("/login", "/signup", "/forgot"):
                    continue
                if path.endswith("/"):        # a prefix, an id is added after it
                    path += "x"
                    probes = [path, path + "/x", path.rstrip("x") + "x/edit"]
                    if not any(fits(p, pats) for p in probes):
                        missing.append((f.name, m.group(1)))
                elif not fits(path, pats):
                    missing.append((f.name, m.group(1)))
        self.assertEqual(missing, [], "links to pages that do not exist")


if __name__ == "__main__":
    unittest.main()
