"""The website in quarto/ must not drift from the rest of the repository.

Standard library only, and no Quarto: CI's `tests` job does not have it. What
is checked is structure (a link that no longer resolves, a renamed command, a
changed install line), not prose.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUARTO = ROOT / "quarto"
INSTALL_COMMANDS = [
    "/plugin marketplace add INGEOTEC/issue-pilot",
    "/plugin install issue-pilot@ingeotec",
    "/issue-pilot:init",
    "./install.sh --hook",
]


def qmd_files():
    return sorted(QUARTO.rglob("*.qmd"))


def is_external(target):
    return re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) is not None or target.startswith("#")


class QuartoConfigTests(unittest.TestCase):
    def setUp(self):
        self.config = (QUARTO / "_quarto.yml").read_text()

    def test_every_local_href_exists(self):
        hrefs = re.findall(r"^\s*-?\s*href:\s*(\S+)\s*$", self.config, re.M)
        self.assertTrue(hrefs)
        local = [h.strip("\"'") for h in hrefs if not is_external(h.strip("\"'"))]
        self.assertTrue(local)
        for href in local:
            with self.subTest(href=href):
                self.assertTrue((QUARTO / href).is_file(), href)

    def test_the_five_pages_are_in_the_navbar(self):
        for page in ("index.qmd", "pages/install.qmd", "pages/usage.qmd",
                     "pages/without-github.qmd", "pages/use-cases.qmd"):
            with self.subTest(page=page):
                self.assertRegex(self.config, r"href:\s*" + re.escape(page))

    def test_theme_file_exists(self):
        self.assertTrue((QUARTO / "style.scss").is_file())

    def test_build_products_are_not_tracked(self):
        ignore = (QUARTO / ".gitignore").read_text().split()
        self.assertIn("/_site/", ignore)
        self.assertIn("/.quarto/", ignore)


class QuartoLinkTests(unittest.TestCase):
    def test_relative_links_between_pages_resolve(self):
        checked = 0
        for page in qmd_files():
            text = page.read_text()
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if is_external(target):
                    continue
                path = target.split("#", 1)[0]
                if not path:
                    continue
                checked += 1
                with self.subTest(page=str(page.relative_to(ROOT)), target=target):
                    self.assertTrue((page.parent / path).is_file(), target)
        self.assertGreater(checked, 0)


class QuartoContentTests(unittest.TestCase):
    def test_install_page_has_the_install_commands(self):
        text = (QUARTO / "pages" / "install.qmd").read_text()
        for command in INSTALL_COMMANDS:
            with self.subTest(command=command):
                self.assertIn(command, text)

    def test_plugin_lines_match_the_readme(self):
        readme = (ROOT / "README.md").read_text()
        for command in INSTALL_COMMANDS[:2]:
            with self.subTest(command=command):
                self.assertIn(command, readme)

    def test_every_command_is_on_the_usage_page(self):
        text = (QUARTO / "pages" / "usage.qmd").read_text()
        commands = sorted((ROOT / "commands").glob("*.md"))
        self.assertTrue(commands)
        for command in commands:
            with self.subTest(command=command.stem):
                self.assertIn("/issue-pilot:" + command.stem, text)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = (ROOT / ".github" / "workflows" / "website.yml").read_text()

    def test_renders_quarto_and_uploads_the_site(self):
        self.assertRegex(self.workflow, r"quarto render quarto")
        self.assertRegex(self.workflow, r"path:\s*quarto/_site")

    def test_builds_on_pull_requests_and_deploys_only_from_main(self):
        self.assertRegex(self.workflow, r"(?m)^\s*pull_request:")
        self.assertIn("github.ref == 'refs/heads/main'", self.workflow)
        self.assertIn("github.event_name != 'pull_request'", self.workflow)


if __name__ == "__main__":
    unittest.main()
