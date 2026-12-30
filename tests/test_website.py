"""The website in quarto/ must not drift from the rest of the repository.

Standard library only, and no Quarto: CI's `tests` job does not have it. What
is checked is structure (a link that no longer resolves, a renamed command, a
changed install line), not prose.
"""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUARTO = ROOT / "quarto"
INSTALL_COMMANDS = [
    "/plugin marketplace add INGEOTEC/plugins",
    "/plugin install issue-pilot@ingeotec",
    "/issue-pilot:init",
    "./install.sh --hook",
]
# What a Copilot CLI user types to update and to remove the plugin: on the
# install page and in the README alike (issue 64).
COPILOT_COMMANDS = [
    "copilot plugin marketplace update ingeotec",
    "copilot plugin update issue-pilot@ingeotec",
    "copilot plugin list",
    "copilot plugin uninstall issue-pilot@ingeotec",
    "copilot plugin marketplace remove ingeotec",
]
# What an opencode user types to install, update and remove: on the install page and
# in the README alike (issue 71).
OPENCODE_COMMANDS = [
    "./install.sh --opencode",
    "./install.sh --opencode --uninstall",
]
# The way to install the opencode plugin, and what updates and removes it (issue 74).
OPENCODE_PLUGIN = "opencode plugin add git+https://github.com/INGEOTEC/issue-pilot"
OPENCODE_PLUGIN_COMMANDS = [
    "opencode plugin update",
    "opencode plugin remove git+https://github.com/INGEOTEC/issue-pilot",
]


# What a Codex CLI user types to install, update and remove: on the install page and in
# the README alike. The plugin route first (the catalog is the same `ingeotec` as for
# the other hosts, in INGEOTEC/plugins), then the plain-files route of `install.sh --codex`.
CODEX_PLUGIN = "codex plugin add issue-pilot@ingeotec"
CODEX_COMMANDS = [
    "codex plugin marketplace add INGEOTEC/plugins",
    CODEX_PLUGIN,
    "codex plugin marketplace upgrade",
    "codex plugin remove issue-pilot@ingeotec",
    "codex plugin marketplace remove ingeotec",
]
CODEX_FILES_COMMANDS = [
    "./install.sh --codex",
    "./install.sh --codex --uninstall",
]
# What the Codex engine adds to the settings: every one of them is in the README's
# Configuration section and on the configuration page.
CODEX_SETTINGS = ("codex_model", "codex_effort", "ISSUE_PILOT_CODEX_MODEL", "ISSUE_PILOT_CODEX_EFFORT",
                  "ISSUE_PILOT_CODEX_TIMEOUT", "--engine codex", '"engine": "codex"', "usage-guard-codex.halt")


# The four hosts, as the documentation names and links them (issue 77; Codex CLI, the
# fourth, with its own documentation as the link). Claude Code has two addresses: the
# old one redirects to the product page and may stay.
HOST_LINKS = {
    "Claude Code": ("https://claude.com/claude-code", "https://claude.com/product/claude-code"),
    "GitHub Copilot CLI": ("https://docs.github.com/en/copilot/concepts/copilot-surfaces/copilot-cli",),
    "opencode": ("https://opencode.ai",),
    "Codex CLI": ("https://developers.openai.com/codex/cli",),
}
HOST_INSTALL_LINES = [
    "/plugin install issue-pilot@ingeotec",
    "copilot plugin install issue-pilot@ingeotec",
    OPENCODE_PLUGIN,
    CODEX_PLUGIN,
]


# The catalog moved to INGEOTEC/plugins, and how a user of the old one switches (issue 79).
CATALOG_URL = "https://github.com/INGEOTEC/plugins"
COPILOT_INSTALL = "copilot plugin marketplace add INGEOTEC/plugins"
CLAUDE_MIGRATION = [
    "/plugin marketplace remove ingeotec",
    "/plugin marketplace add INGEOTEC/plugins",
    "/plugin install issue-pilot@ingeotec",
]
# Whoever added INGEOTEC/issue-pilot as a Codex marketplace with 0.16.0 (issue 103).
CODEX_MIGRATION = [
    "codex plugin remove issue-pilot@ingeotec",
    "codex plugin marketplace remove ingeotec",
    "codex plugin marketplace add INGEOTEC/plugins",
    "codex plugin add issue-pilot@ingeotec",
]
COPILOT_MIGRATION = [
    "copilot plugin uninstall issue-pilot@ingeotec",
    "copilot plugin marketplace remove ingeotec",
    "copilot plugin marketplace add INGEOTEC/plugins",
    "copilot plugin install issue-pilot@ingeotec",
]
# What the pages said while this repository still kept the old catalog (removed in 0.16.1,
# review fix-1 of issue 103): none of it may come back.
KEPT_CATALOG = ("catalog is kept in", "will be removed in a later release",
                "work with the old catalog", "Nothing breaks in the meantime")
STALE_CATALOG = ("marketplace add INGEOTEC/issue-pilot",
                 "marketplace add /path/to/issue-pilot",
                 "is its own marketplace",
                 "the same repository is its marketplace")


def qmd_files():
    return sorted(QUARTO.rglob("*.qmd"))


def documentation_files():
    return [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *qmd_files()]


def section_of(text, heading):
    """The body of the section whose heading line is `heading` (any level), up to the next
    heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    match = re.search(r"^" + re.escape(heading) + r"\n(.*?)(?=^#{1,%d} |\Z)" % level, text, re.M | re.S)
    assert match, heading
    return match.group(1)


def anchors_of(path):
    """The anchors a .qmd page has: explicit {#id}s and the slug of every heading (code blocks skipped)."""
    anchors, in_code = set(), False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            in_code = not in_code
            continue
        match = re.match(r"^#{1,6} (.*)$", line)
        if in_code or not match:
            continue
        title = match.group(1)
        explicit = re.search(r"\{#([A-Za-z0-9_-]+)\}\s*$", title)
        if explicit:
            anchors.add(explicit.group(1))
            title = title[:explicit.start()]
        anchors.add(github_slug(title))
    return anchors


def github_slug(heading):
    """GitHub's anchor for a heading: lower case, punctuation other than - removed, spaces to -."""
    slug = heading.strip().lower()
    slug = re.sub(r"[^\w\- ]", "", slug)
    return slug.replace(" ", "-")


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
    def test_no_documentation_file_points_at_the_old_catalog(self):
        for path in documentation_files():
            text = re.sub(r"\s+", " ", path.read_text())
            for stale in STALE_CATALOG:
                with self.subTest(path=str(path.relative_to(ROOT)), stale=stale):
                    self.assertNotIn(stale, text)

    def test_the_new_catalog_is_on_the_readme_the_install_page_and_the_home_page(self):
        readme = ROOT / "README.md"
        install = QUARTO / "pages" / "install.qmd"
        for path in (readme, install, QUARTO / "index.qmd"):
            text = path.read_text()
            for needle in (INSTALL_COMMANDS[0], COPILOT_INSTALL):
                with self.subTest(path=str(path.relative_to(ROOT)), needle=needle):
                    self.assertIn(needle, text)
        for path in (readme, install):
            with self.subTest(path=str(path.relative_to(ROOT)), needle=CATALOG_URL):
                self.assertIn(CATALOG_URL, path.read_text())

    def test_the_migration_section_has_every_hosts_commands_in_order(self):
        for path, heading in ((ROOT / "README.md", "### Moving from the old catalog"),
                              (QUARTO / "pages" / "install.qmd", "## Moving from the old catalog")):
            with self.subTest(path=str(path.relative_to(ROOT))):
                text = path.read_text()
                match = re.search(r"^" + re.escape(heading) + r"\n(.*?)^## ", text, re.M | re.S)
                self.assertIsNotNone(match)
                section = match.group(1)
                for commands in (CLAUDE_MIGRATION, COPILOT_MIGRATION, CODEX_MIGRATION):
                    for command in commands:
                        self.assertIn(command, section)
                    positions = [section.index(command) for command in commands]
                    self.assertEqual(positions, sorted(set(positions)))
                self.assertIn("uninstalls", section)
                self.assertLess(text.index(heading), text.index("\n## Update\n"))

    def test_the_uninstall_section_covers_both_catalogs_and_both_hosts(self):
        # Issue 79, review fix-1 (found after the fact): the Uninstall section must say
        # the commands apply to either `ingeotec` catalog, that removing the catalog
        # also removes INGEOTEC's other plugins in Claude Code and in Copilot CLI, and
        # why Copilot CLI needs the uninstall first; README and install page alike.
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            section = re.search(r"^## Uninstall\n(.*?)^## ", text, re.M | re.S).group(1)
            flat = re.sub(r"\s+", " ", section)
            with self.subTest(file=path.name):
                self.assertIn("INGEOTEC/plugins", flat)
                start = flat.index("/plugin marketplace remove ingeotec")
                end = flat.index("copilot plugin uninstall issue-pilot@ingeotec")
                self.assertIn("other plugins", flat[start:end])
                after = flat[flat.index("copilot plugin marketplace remove ingeotec"):]
                self.assertIn("refuses", after)
                self.assertIn("other plugins", after)

    def test_the_migration_section_says_the_old_catalog_was_removed(self):
        # Review fix-1 of issue 103: 0.16.1 removed the last catalog this repository kept
        # (.claude-plugin/marketplace.json); the section says so, in the README and the site.
        for path, heading in ((ROOT / "README.md", "### Moving from the old catalog"),
                              (QUARTO / "pages" / "install.qmd", "## Moving from the old catalog")):
            with self.subTest(path=str(path.relative_to(ROOT))):
                section = re.sub(r"\s+", " ", section_of(path.read_text(), heading))
                self.assertIn("removed in 0.16.1", section)
                self.assertIn("no longer offers anything", section)
                self.assertIn("no longer updates", section)
                for host in ("Claude Code", "Copilot CLI", "Codex CLI"):
                    self.assertIn(host, section)

    def test_no_page_says_the_old_catalog_is_still_kept(self):
        for path in (ROOT / "README.md", ROOT / "CONTRIBUTING.md", *qmd_files()):
            text = re.sub(r"\s+", " ", path.read_text())
            for phrase in KEPT_CATALOG:
                with self.subTest(path=str(path.relative_to(ROOT)), phrase=phrase):
                    self.assertNotIn(phrase, text)

    def test_the_three_catalog_hosts_install_from_the_one_catalog_and_opencode_names_none(self):
        # The catalog is INGEOTEC/plugins; this repository holds none (review fix-1 of issue 103).
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            hosts = (("Claude Code", "/plugin marketplace add INGEOTEC/plugins"),
                     ("GitHub Copilot CLI", COPILOT_INSTALL),
                     ("Codex CLI", CODEX_COMMANDS[0]))
            for name, command in hosts:
                for level in ("### ", "## "):
                    if re.search(r"^" + level + name + r"$", text, re.M):
                        section = section_of(text, level + name)
                        break
                with self.subTest(file=path.name, host=name):
                    self.assertIn("INGEOTEC/plugins", section)
                    self.assertIn(command, section)
            for level in ("### ", "## "):
                if re.search(r"^" + level + r"opencode$", text, re.M):
                    opencode = section_of(text, level + "opencode")
                    break
            with self.subTest(file=path.name, host="opencode"):
                self.assertNotIn("marketplace", opencode)
                self.assertNotIn("INGEOTEC/plugins", opencode)
                self.assertIn(OPENCODE_PLUGIN, opencode)

    def test_the_update_sections_do_not_send_anyone_to_the_removed_catalog(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            update = re.sub(r"\s+", " ", re.search(r"^## Update\n(.*?)^## ", path.read_text(),
                                                  re.M | re.S).group(1))
            with self.subTest(file=path.name):
                self.assertIn("no longer updates", update)
                self.assertIn("#moving-from-the-old-catalog", update)

    def test_the_home_page_links_to_the_migration_section(self):
        self.assertIn("pages/install.qmd#moving-from-the-old-catalog",
                      (QUARTO / "index.qmd").read_text())

    def test_a_checkout_is_tried_with_plugin_dir(self):
        for name in ("README.md", "CONTRIBUTING.md"):
            with self.subTest(path=name):
                self.assertIn("claude --plugin-dir /path/to/issue-pilot", (ROOT / name).read_text())
        text = (ROOT / "CONTRIBUTING.md").read_text()
        match = re.search(r"^## Releasing\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        self.assertIsNotNone(match)
        self.assertIn("INGEOTEC/plugins", match.group(1))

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

    def test_the_copilot_update_and_uninstall_commands_are_in_the_readme_and_the_install_page(self):
        for name, text in (("README.md", (ROOT / "README.md").read_text()),
                           ("install.qmd", (QUARTO / "pages" / "install.qmd").read_text())):
            for command in COPILOT_COMMANDS:
                with self.subTest(file=name, command=command):
                    self.assertIn(command, text)

    def test_the_copilot_commands_sit_in_the_update_and_uninstall_sections(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            update = re.search(r"^## Update\n(.*?)^## ", text, re.M | re.S).group(1)
            uninstall = re.search(r"^## Uninstall\n(.*?)^## ", text, re.M | re.S).group(1)
            with self.subTest(file=path.name):
                for command in COPILOT_COMMANDS[:3]:
                    self.assertIn(command, update)
                for command in COPILOT_COMMANDS[3:]:
                    self.assertIn(command, uninstall)
                self.assertIn("(vX.Y.Z)", update)

    def test_the_opencode_install_and_uninstall_lines_are_in_the_readme_and_the_install_page(self):
        for name, text in (("README.md", (ROOT / "README.md").read_text()),
                           ("install.qmd", (QUARTO / "pages" / "install.qmd").read_text())):
            for command in OPENCODE_COMMANDS:
                with self.subTest(file=name, command=command):
                    self.assertIn(command, text)

    def test_the_opencode_lines_sit_in_the_install_update_and_uninstall_sections(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            install = re.search(r"^#+ opencode\n(.*?)^## ", text, re.M | re.S).group(1)
            update = re.search(r"^## Update\n(.*?)^## ", text, re.M | re.S).group(1)
            uninstall = re.search(r"^## Uninstall\n(.*?)^## ", text, re.M | re.S).group(1)
            with self.subTest(file=path.name):
                self.assertIn(OPENCODE_COMMANDS[0], install)
                self.assertIn("/issue-pilot/plan <what you want built>", install)
                self.assertIn(OPENCODE_COMMANDS[0], update)
                self.assertIn(OPENCODE_COMMANDS[1], uninstall)

    def test_the_opencode_plugin_is_the_way_to_install_on_the_readme_and_the_install_page(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            install = re.search(r"^#+ opencode\n(.*?)^## ", text, re.M | re.S).group(1)
            update = re.search(r"^## Update\n(.*?)^## ", text, re.M | re.S).group(1)
            uninstall = re.search(r"^## Uninstall\n(.*?)^## ", text, re.M | re.S).group(1)
            with self.subTest(file=path.name):
                self.assertIn(OPENCODE_PLUGIN, install)
                self.assertLess(install.index(OPENCODE_PLUGIN), install.index(OPENCODE_COMMANDS[0]))
                self.assertIn("python3", install)
                self.assertIn(OPENCODE_PLUGIN_COMMANDS[0], update)
                self.assertIn(OPENCODE_PLUGIN_COMMANDS[1], uninstall)

    def test_the_codex_lines_are_in_the_readme_and_the_install_page(self):
        for name, text in (("README.md", (ROOT / "README.md").read_text()),
                           ("install.qmd", (QUARTO / "pages" / "install.qmd").read_text())):
            for command in (*CODEX_COMMANDS, *CODEX_FILES_COMMANDS):
                with self.subTest(file=name, command=command):
                    self.assertIn(command, text)

    def test_the_codex_lines_sit_in_the_install_update_and_uninstall_sections(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            install = re.search(r"^#+ Codex CLI\n(.*?)^## ", text, re.M | re.S).group(1)
            update = re.search(r"^## Update\n(.*?)^## ", text, re.M | re.S).group(1)
            uninstall = re.search(r"^## Uninstall\n(.*?)^## ", text, re.M | re.S).group(1)
            with self.subTest(file=path.name):
                # The plugin first, with its marketplace; then the plain files.
                for command in CODEX_COMMANDS[:2]:
                    self.assertIn(command, install)
                self.assertLess(install.index(CODEX_COMMANDS[0]), install.index(CODEX_PLUGIN))
                self.assertLess(install.index(CODEX_PLUGIN), install.index(CODEX_FILES_COMMANDS[0]))
                self.assertIn("$issue-pilot-plan <what you want built>", install)
                self.assertIn("python3", install)
                self.assertIn(CODEX_COMMANDS[2], update)
                self.assertIn(CODEX_FILES_COMMANDS[0], update)
                for command in CODEX_COMMANDS[3:]:
                    self.assertIn(command, uninstall)
                self.assertIn(CODEX_FILES_COMMANDS[1], uninstall)
                # The order matters: the plugin goes before its marketplace.
                self.assertLess(uninstall.index(CODEX_COMMANDS[3]), uninstall.index(CODEX_COMMANDS[4]))

    def test_the_codex_route_uses_the_one_catalog_and_not_this_repository(self):
        # Issue 103: the catalog is INGEOTEC/plugins for every host that uses one, Codex
        # included; this repository is not a Codex marketplace.
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = re.sub(r"\s+", " ", path.read_text())
            install = re.search(r"#+ Codex CLI (.*?) ## ", text).group(1)
            with self.subTest(file=path.name):
                self.assertIn("INGEOTEC/plugins", install)
                self.assertIn(CODEX_COMMANDS[0], install)
                self.assertNotIn("own Codex marketplace", text)
                self.assertNotIn("Codex marketplace is this", text)

    def test_the_pages_say_what_a_codex_user_needs_to_know(self):
        # The facts of the Codex route, in the README and the install page alike: skills
        # typed `$issue-pilot-<name>`, no question tool, hooks only once trusted, and the
        # permissions of an unattended session. Each is something a Codex user cannot guess.
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = re.sub(r"\s+", " ", path.read_text())
            install = re.search(r"#+ Codex CLI (.*?) ## ", text).group(1)
            with self.subTest(file=path.name):
                for needle in ("skills", "$issue-pilot-run", "plain-text message", "trust",
                               "workspace-write", "~/.codex/skills", "CODEX_HOME"):
                    self.assertIn(needle, install)
                self.assertNotIn("--dangerously-bypass", install)

    def test_the_settings_of_the_codex_engine_are_in_the_readme_and_the_configuration_page(self):
        for name, text in (("README.md", (ROOT / "README.md").read_text()),
                           ("configuration.qmd", (QUARTO / "pages" / "configuration.qmd").read_text())):
            for needle in CODEX_SETTINGS:
                with self.subTest(file=name, needle=needle):
                    self.assertIn(needle, text)

    def test_every_codex_variable_of_the_code_is_in_the_readme_and_the_configuration_page(self):
        names = set()
        for sub in ("scripts", "hooks", "commands"):
            for path in (ROOT / sub).rglob("*"):
                if path.is_file() and path.suffix in (".sh", ".py", ".md"):
                    names |= set(re.findall(r"\bISSUE_PILOT_CODEX_[A-Z_]*[A-Z]\b", path.read_text()))
        self.assertGreaterEqual(len(names), 3)
        for name in sorted(names):
            for doc in (ROOT / "README.md", QUARTO / "pages" / "configuration.qmd"):
                with self.subTest(file=doc.name, name=name):
                    self.assertIn(name, doc.read_text())

    def test_the_codex_guard_is_described_in_the_readme_and_on_the_usage_guard_page(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("### On Codex CLI\n", readme)
        self.assertIn("on-codex-cli", anchors_of(QUARTO / "pages" / "usage-guard.qmd"))
        for path in (ROOT / "README.md", QUARTO / "pages" / "usage-guard.qmd"):
            text = path.read_text()
            section = re.sub(r"\s+", " ", re.search(r"^#+ On Codex CLI[^\n]*\n(.*?)(?=^#{1,3} |\Z)", text, re.M | re.S).group(1))
            with self.subTest(file=path.name):
                for needle in ("codex_rate_limits", "five-hour", "weekly", "codex app-server",
                               "usage-guard.sh --clear", "--resume", "/issue-pilot:usage",
                               "USAGE_GUARD_THRESHOLD", "USAGE_GUARD_LONG_THRESHOLD",
                               "usage-guard-codex.halt", "trust", "API-key", "ISSUE_PILOT_RATE_LIMIT_WAIT",
                               "ISSUE_PILOT_RATE_LIMIT_BUFFER", "in the middle of a session"):
                    self.assertIn(needle, section)

    def test_the_codex_anchors_exist_on_the_site(self):
        links = "".join(path.read_text() for path in qmd_files())
        self.assertIn("codex-cli", anchors_of(QUARTO / "pages" / "install.qmd"))
        self.assertIn("codex-as-the-engine", anchors_of(QUARTO / "pages" / "configuration.qmd"))
        for target in ("usage-guard.qmd#on-codex-cli", "configuration.qmd#codex-as-the-engine",
                       "install.qmd#codex-cli"):
            self.assertIn(target, links)
        readme = (ROOT / "README.md").read_text()
        for heading in ("### Codex CLI", "#### Codex as the engine"):
            self.assertIn(heading + "\n", readme)

    def test_nothing_promises_what_the_codex_code_marks_as_not_measured(self):
        # codex.sh and pilot_host.py say what was NOT measured: whether background processes
        # survive the end of a `codex exec` turn, what a Codex hook sees, the effect of a
        # marketplace upgrade on an installed plugin, and the usage-limit message seen live.
        for path in documentation_files():
            text = re.sub(r"\s+", " ", path.read_text())
            with self.subTest(file=path.name):
                for promise in ("marketplace upgrade updates the plugin", "marketplace upgrade also updates",
                                "background processes do survive", "background processes keep running",
                                "Codex hooks always run", "hooks always run"):
                    self.assertNotIn(promise, text)

    def test_the_pages_say_what_the_opencode_hooks_do_and_for_which_providers(self):
        # The guard's description moved from usage.qmd to usage-guard.qmd (review fix-1).
        for path in (ROOT / "README.md", QUARTO / "pages" / "usage-guard.qmd", QUARTO / "pages" / "install.qmd"):
            text = re.sub(r"\s+", " ", path.read_text())
            with self.subTest(file=path.name):
                self.assertIn("claude-agent", text)
                self.assertIn("plain-files install", text)
        readme = re.sub(r"\s+", " ", (ROOT / "README.md").read_text())
        for needle in ("`question`", "ISSUE_PILOT_OPENCODE_PROVIDER", "opencode-sessions", "Every other provider"):
            self.assertIn(needle, readme)
        # No statement that opencode lacks hooks or a guard goes without its qualification.
        for path in (ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted(QUARTO.rglob("*.qmd"))):
            text = re.sub(r"\s+", " ", path.read_text())
            for stale in ("opencode has no hooks", "opencode has no usage guard", "No usage guard.",
                          "has no usage guard:", "It does not run there yet"):
                with self.subTest(file=path.name, stale=stale):
                    self.assertNotIn(stale, text)

    def test_nothing_says_opencode_has_no_plugins_or_forbids_one(self):
        for path in (ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted(QUARTO.rglob("*.qmd"))):
            text = re.sub(r"\s+", " ", path.read_text())
            with self.subTest(file=path.name):
                for stale in ("reads no Claude Code plugin", "has no marketplace of this kind",
                              "No TypeScript or JavaScript opencode plugin", "opencode reads no Claude plugin",
                              "so issue-pilot goes in as plain files"):
                    self.assertNotIn(stale, text)

    def test_the_settings_of_the_opencode_engine_are_in_the_readme_and_the_configuration_page(self):
        # The engine's description moved from usage.qmd to configuration.qmd (review fix-1).
        for name, text in (("README.md", (ROOT / "README.md").read_text()),
                           ("configuration.qmd", (QUARTO / "pages" / "configuration.qmd").read_text())):
            for needle in ("opencode_model", "opencode_effort", "ISSUE_PILOT_OPENCODE_MODEL",
                           "ISSUE_PILOT_OPENCODE_EFFORT", "--engine opencode",
                           "opencode_standalone", "ISSUE_PILOT_OPENCODE_STANDALONE"):
                with self.subTest(file=name, needle=needle):
                    self.assertIn(needle, text)
        # "On opencode" is the guard's section: the README's heading, the site's usage-guard page.
        self.assertIn("On opencode", (ROOT / "README.md").read_text())
        self.assertIn("## On opencode", (QUARTO / "pages" / "usage-guard.qmd").read_text())

    def test_the_readme_no_longer_says_standalone_is_passed_by_default(self):
        text = (ROOT / "README.md").read_text()
        self.assertNotIn("--auto --standalone", text)
        self.assertNotIn("were not re-measured", text)

    def test_the_opencode_anchors_exist_on_the_site_and_the_readme_keeps_its_headings(self):
        # The pages used to link to the README's headings; they now link to the site's
        # own anchors (review fix-1). The README keeps the headings, which are its content.
        readme = (ROOT / "README.md").read_text()
        for heading in ("### On opencode", "#### opencode as the engine"):
            self.assertIn(heading + "\n", readme)
        site = {name: anchors_of(QUARTO / "pages" / name) for name in ("usage-guard.qmd", "configuration.qmd")}
        self.assertIn("on-opencode", site["usage-guard.qmd"])
        self.assertIn("opencode-as-the-engine", site["configuration.qmd"])
        links = "".join(path.read_text() for path in qmd_files())
        for target in ("usage-guard.qmd#on-opencode", "configuration.qmd#opencode-as-the-engine"):
            self.assertIn(target, links)

    def test_every_command_is_on_the_usage_page(self):
        text = (QUARTO / "pages" / "usage.qmd").read_text()
        commands = sorted((ROOT / "commands").glob("*.md"))
        self.assertTrue(commands)
        for command in commands:
            with self.subTest(command=command.stem):
                self.assertIn("/issue-pilot:" + command.stem, text)

    # The audit of the documentation at 0.14.0 (issue 90), after /issue-pilot:bug landed.
    def bug_sections(self):
        readme = (ROOT / "README.md").read_text()
        usage = (QUARTO / "pages" / "usage.qmd").read_text()
        out = {}
        for name, text, heading in (("README.md", readme, "### Reporting a bug"),
                                    ("usage.qmd", usage, "## bug")):
            start = text.index(heading)
            match = re.search(r"^#{2,3} ", text[start + len(heading):], re.M)
            end = start + len(heading) + match.start() if match else len(text)
            out[name] = re.sub(r"\s+", " ", text[start:end])
        return out

    def test_the_driver_sentence_follows_the_commands_table_not_reporting_a_bug(self):
        # The "Reporting a bug" subsection had been inserted between the table and
        # "The driver underneath", which then read as part of reporting a bug.
        text = (ROOT / "README.md").read_text()
        commands = text[text.index("\n## Commands\n"):]
        self.assertLess(commands.index("The driver underneath"),
                        commands.index("### Reporting a bug"))
        table_end = commands.index("| `/issue-pilot:bug")
        between = commands[table_end:commands.index("The driver underneath")]
        self.assertEqual(between.split("\n", 1)[1].strip(), "")

    def test_the_duplicate_search_is_described_as_it_is_implemented(self):
        # commands/bug.md searches `--state all`, and only when `gh auth status` succeeds.
        for name, section in self.bug_sections().items():
            with self.subTest(file=name):
                self.assertIn("a report of the same problem, open or closed", section)
                self.assertIn("When `gh` is not authenticated no search is made, "
                              "and the report says so", section)
                self.assertNotIn("an open report", section)

    def test_the_versions_it_collects_include_node_on_opencode(self):
        # bug.md runs `node --version` when the host is opencode.
        for name, section in self.bug_sections().items():
            with self.subTest(file=name):
                self.assertIn("(and of Node.js, when the host is opencode)", section)

    def test_every_command_is_in_the_readme_and_usage_command_tables(self):
        readme = (ROOT / "README.md").read_text()
        usage = (QUARTO / "pages" / "usage.qmd").read_text()
        tables = {
            "README.md": readme[readme.index("\n## Commands\n"):],
            "usage.qmd": usage[usage.index("## The commands"):],
        }
        for name, text in tables.items():
            rows = [l for l in text.splitlines() if l.startswith("| `/issue-pilot:")]
            for command in sorted((ROOT / "commands").glob("*.md")):
                with self.subTest(file=name, command=command.stem):
                    self.assertTrue(any(r.startswith("| `/issue-pilot:" + command.stem)
                                        for r in rows))

    # The home page's comparison with the hosts' plan modes (issue 53; reworded for the
    # hosts in review fix-2). These
    # pin that the content exists, not its wording.
    def plan_mode_section(self):
        text = (QUARTO / "index.qmd").read_text()
        match = re.search(r"^##\s+[^\n]*plan mode[^\n]*\n(.*?)(?=^## |\Z)",
                          text, re.M | re.S | re.I)
        self.assertIsNotNone(match, "no section heading mentions plan mode")
        return match.group(1)

    def test_home_page_has_a_plan_mode_comparison_table(self):
        section = self.plan_mode_section()
        lines = section.splitlines()
        tables = [i for i, line in enumerate(lines[:-1])
                  if line.startswith("|")
                  and re.fullmatch(r"\|[ |:-]+\|", lines[i + 1])]
        self.assertTrue(tables, "no markdown table in the plan mode section")

    def test_plan_mode_section_names_the_two_models(self):
        section = self.plan_mode_section()
        self.assertIn(".issue-pilot.json", section)
        self.assertIn("model", section)

    def test_the_unclear_block_heading_is_gone(self):
        text = (QUARTO / "index.qmd").read_text()
        self.assertNotIn("Applicability beyond", text)


class ConfigurationRecommendationTests(unittest.TestCase):
    """Issue 92: `.issue-pilot.json` is recommended kept out of git, on every hosting,
    and the README and the site say it in the same words."""

    KEY_PHRASE = "`.issue-pilot.json` is recommended kept out of git, on every hosting, GitHub included"

    def test_the_readme_and_the_configuration_page_state_the_recommendation(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "configuration.qmd",
                     QUARTO / "pages" / "without-github.qmd"):
            with self.subTest(file=path.name):
                self.assertIn(self.KEY_PHRASE, re.sub(r"\s+", " ", path.read_text()))

    def test_the_issues_directory_is_recommended_versioned_everywhere(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "configuration.qmd"):
            with self.subTest(file=path.name):
                self.assertIn("recommended versioned", re.sub(r"\s+", " ", path.read_text()))

    def test_the_versioned_pull_request_is_no_longer_presented_as_the_default(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            with self.subTest(file=path.name):
                text = re.sub(r"\s+", " ", path.read_text())
                self.assertNotIn("That lands `.issue-pilot.json` on the repository's base branch through a pull request", text)
                self.assertIn("By default init keeps `.issue-pilot.json` out of git", text)

    def test_the_refusal_until_merged_applies_only_when_the_file_is_versioned(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "usage.qmd"):
            with self.subTest(file=path.name):
                text = re.sub(r"\s+", " ", path.read_text())
                self.assertIn("If you choose to version it, on GitHub init opens a pull request", text)


class HostsTests(unittest.TestCase):
    """The documentation describes Claude Code, GitHub Copilot CLI, opencode and Codex CLI alike (issue 77, then Codex)."""

    def test_the_home_page_and_the_readme_name_the_hosts_with_their_links(self):
        for path in (QUARTO / "index.qmd", ROOT / "README.md"):
            text = path.read_text()
            for host, links in HOST_LINKS.items():
                with self.subTest(file=path.name, host=host):
                    self.assertIn(host, text)
                    self.assertTrue(any("](" + link + ")" in text for link in links), links)

    def test_the_home_page_lead_names_the_hosts(self):
        lead = re.search(r"\{\.home-lead\}\n(.*?)\n:::", (QUARTO / "index.qmd").read_text(), re.S).group(1)
        lead = re.sub(r"\s+", " ", lead)
        for host, links in HOST_LINKS.items():
            with self.subTest(host=host):
                self.assertTrue(any("[%s](%s)" % (host, link) in lead for link in links), host)

    def test_the_readme_introduction_names_the_hosts(self):
        intro = (ROOT / "README.md").read_text().split("\n## ", 1)[0]
        intro = re.sub(r"\s+", " ", intro)
        for host, links in HOST_LINKS.items():
            with self.subTest(host=host):
                self.assertTrue(any("[%s](%s)" % (host, link) in intro for link in links), host)

    def test_the_home_page_shows_the_install_line_of_each_host(self):
        text = (QUARTO / "index.qmd").read_text()
        quick = re.search(r"^## Quick start\n(.*?)^## ", text, re.M | re.S).group(1)
        for line in HOST_INSTALL_LINES:
            with self.subTest(line=line):
                self.assertIn(line, quick)

    def test_the_home_page_and_the_usage_page_give_the_opencode_spelling(self):
        for path in (QUARTO / "index.qmd", QUARTO / "pages" / "usage.qmd"):
            with self.subTest(file=path.name):
                self.assertIn("/issue-pilot/", path.read_text())

    def test_the_home_page_and_the_usage_page_give_the_codex_spelling(self):
        # Codex has skills, not commands: `$issue-pilot-<name>` followed by the request.
        for path in (QUARTO / "index.qmd", QUARTO / "pages" / "usage.qmd", ROOT / "README.md"):
            text = path.read_text()
            with self.subTest(file=path.name):
                self.assertIn("$issue-pilot-<name>", text)
                self.assertIn("$issue-pilot-plan", text)
                self.assertIn("$issue-pilot-run", text)

    def test_no_documentation_file_counts_the_hosts_or_the_engines_wrongly(self):
        # There are four hosts and four engines. Counts of "three" about them went stale
        # when Codex CLI came; "three problems" and "three rounds" are about something else.
        stale = ("three hosts", "the three hosts", "three engines", "the three engines",
                 "all three", "any of the three", "each of the three", "of the three hosts",
                 "the three CLIs", "three CLIs")
        for path in documentation_files():
            text = re.sub(r"\s+", " ", path.read_text())
            for phrase in stale:
                with self.subTest(file=path.name, phrase=phrase):
                    self.assertNotIn(phrase, text)
                    self.assertNotIn(phrase.capitalize(), text)

    def test_no_documentation_file_has_the_stale_names_or_phrases(self):
        stale = ("about-copilot-cli",
                 "is a [Claude Code](https://claude.com/claude-code) plugin",
                 "the question tool is not removed",
                 # Issue 86: "Doing that" lost its antecedent when "Where it works"
                 # was put between the introduction and this sentence.
                 "Doing that across several issues",
                 # Issue 92: the versioned pull request is not the default any more.
                 "That lands `.issue-pilot.json` on the repository's base branch through a pull request",
                 "Without GitHub this is the recommendation")
        for path in documentation_files():
            text = re.sub(r"\s+", " ", path.read_text())
            with self.subTest(file=path.name):
                for phrase in stale:
                    self.assertNotIn(phrase, text)
                # opencode is lower case, except in a provider name such as "OpenCode Zen".
                for match in re.finditer(r"\bOpen[cC]ode\b", text):
                    self.assertTrue(text[match.start():].startswith(("OpenCode Zen", "OpenCode Go")), text[match.start():match.start() + 40])
                for match in re.finditer(r"\bopencode\b", text, re.I):
                    self.assertFalse(text[match.start():].startswith("Opencode"), match.group(0))

    def test_every_link_between_pages_points_at_an_anchor_that_exists(self):
        checked = 0
        for page in qmd_files():
            for target in re.findall(r"\]\(([^)\s]+)\)", page.read_text()):
                if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or "#" not in target:
                    continue
                path, anchor = target.split("#", 1)
                destination = (page.parent / path) if path else page
                checked += 1
                with self.subTest(page=str(page.relative_to(ROOT)), target=target):
                    self.assertTrue(destination.is_file(), target)
                    self.assertIn(anchor, anchors_of(destination))
        self.assertGreater(checked, 0)

    def test_requirements_say_what_each_engine_needs(self):
        for path in (ROOT / "README.md", QUARTO / "pages" / "install.qmd"):
            text = path.read_text()
            for engine in ("claude", "copilot", "opencode", "codex"):
                with self.subTest(file=path.name, engine=engine):
                    self.assertIn("- **`%s`**:" % engine, text)

    def test_the_readme_gives_the_same_test_command_as_contributing(self):
        command = "python3 tests/run_parallel.py"
        readme = (ROOT / "README.md").read_text()
        developing = readme.split("\n## Developing\n", 1)[1]
        self.assertIn(command, (ROOT / "CONTRIBUTING.md").read_text())
        self.assertIn(command, developing)
        self.assertIn("Node.js", developing)

    # Issue 86: the use-cases page shows issue-pilot's own configuration; it said
    # `unittest discover` after the repository moved to the parallel runner.
    def test_the_use_cases_page_shows_the_test_command_this_repository_uses(self):
        own = json.loads((ROOT / ".issue-pilot.json").read_text())["test_command"]
        page = (QUARTO / "pages" / "use-cases.qmd").read_text()
        self.assertIn(json.dumps(own), page)
        self.assertIn(own, (ROOT / "CONTRIBUTING.md").read_text())

    # Issue 86: CONTRIBUTING listed four optional engine hooks and left out
    # engine_run_finished, which opencode.sh defines and the driver calls.
    def test_contributing_names_every_optional_engine_hook_the_driver_calls(self):
        driver = (ROOT / "scripts" / "issues_run.sh").read_text()
        optional = set(re.findall(r"declare -F (engine_\w+)", driver))
        self.assertIn("engine_run_finished", optional)
        contributing = (ROOT / "CONTRIBUTING.md").read_text()
        defined = {name
                   for path in (ROOT / "scripts" / "engines").glob("*.sh")
                   for name in re.findall(r"^(engine_\w+)\(\)", path.read_text(), re.M)}
        for hook in sorted(optional):
            with self.subTest(hook=hook):
                self.assertIn(hook, defined)
                self.assertIn("`%s`" % hook, contributing)


REFERENCE_PAGES = ("pages/configuration.qmd", "pages/run.qmd", "pages/usage-guard.qmd")


class RegisterAndExampleTests(unittest.TestCase):
    """Wording and example corrections of review fix-2 of issue 77."""

    def test_no_page_and_not_the_readme_say_sit_in_front_of(self):
        for path in (ROOT / "README.md", *qmd_files()):
            text = re.sub(r"\s+", " ", path.read_text())
            with self.subTest(file=path.name):
                self.assertNotIn("sitting in front of", text)
                self.assertNotIn("sit in front of", text)

    def test_the_plan_mode_section_is_about_the_hosts(self):
        text = (QUARTO / "index.qmd").read_text()
        heading = re.search(r"^##\s+[^\n]*plan mode[^\n]*$", text, re.M | re.I).group(0)
        self.assertNotIn("Claude Code's", heading)
        section = re.sub(r"\s+", " ", re.search(r"^##\s+[^\n]*plan mode[^\n]*\n(.*?)(?=^## |\Z)",
                                                text, re.M | re.S | re.I).group(1))
        for host in HOST_LINKS:
            with self.subTest(host=host):
                self.assertIn(host, section)

    def test_the_first_json_example_of_the_usage_page_has_the_engines_models(self):
        import json
        text = (QUARTO / "pages" / "usage.qmd").read_text()
        example = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
        for key in ("model", "copilot_model", "opencode_model", "codex_model"):
            with self.subTest(key=key):
                self.assertIn(key, example)


class SelfContainedSiteTests(unittest.TestCase):
    """The site is the complete documentation: nothing in it sends the reader to the README (review fix-1)."""

    def test_no_page_and_no_navbar_entry_points_at_the_readme(self):
        for path in (*qmd_files(), QUARTO / "_quarto.yml"):
            text = path.read_text()
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertNotIn("INGEOTEC/issue-pilot#", text)
                self.assertIsNone(re.search(r"/blob/\S*README", text, re.I))
                if path.suffix == ".qmd":
                    self.assertIsNone(re.search(r"readme", text, re.I))

    def test_the_reference_pages_exist_and_are_in_the_navbar(self):
        config = (QUARTO / "_quarto.yml").read_text()
        for page in REFERENCE_PAGES:
            with self.subTest(page=page):
                self.assertTrue((QUARTO / page).is_file())
                self.assertRegex(config, r"href:\s*" + re.escape(page))
        self.assertRegex(config, r"text:\s*Reference\n\s*menu:")

    def test_every_setting_of_the_readme_table_is_on_the_configuration_page(self):
        readme = (ROOT / "README.md").read_text()
        table = re.search(r"^\| Setting \| Default \| Meaning \|\n(.*?)\n\n", readme, re.M | re.S).group(1)
        keys = re.findall(r"^\| `([a-z_]+)` \|", table, re.M)
        self.assertGreater(len(keys), 15)
        page = (QUARTO / "pages" / "configuration.qmd").read_text()
        for key in keys:
            with self.subTest(key=key):
                self.assertIn("`%s`" % key, page)

    def test_every_variable_the_readme_names_is_somewhere_on_the_site(self):
        readme = (ROOT / "README.md").read_text()
        names = set(re.findall(r"\b(?:USAGE_GUARD|ISSUE_PILOT)_[A-Z0-9_]*[A-Z0-9]\b", readme))
        self.assertGreater(len(names), 10)
        site = "".join(path.read_text() for path in qmd_files())
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(name, site)


LOGO = QUARTO / "logo"
LOGO_COLOURS = {
    "issue-pilot-logo.svg": {"#6d28d9", "#14b8a6", "#1e1b4b"},
    "issue-pilot-symbol.svg": {"#6d28d9", "#14b8a6"},
    "issue-pilot-logo-negative.svg": {"#c4b5fd", "#2dd4bf", "#ffffff"},
    "issue-pilot-logo-mono.svg": {"#1e1b4b"},
}


class LogoTests(unittest.TestCase):
    def read(self, name):
        return (LOGO / name).read_text()

    def test_svgs_exist_parse_and_have_a_viewbox(self):
        for name in LOGO_COLOURS:
            with self.subTest(svg=name):
                self.assertTrue((LOGO / name).is_file())
                root = ET.fromstring(self.read(name))
                self.assertTrue(root.tag.endswith("svg"))
                self.assertTrue(root.get("viewBox"))

    def test_svgs_are_self_contained_and_have_no_text(self):
        for name in LOGO_COLOURS:
            with self.subTest(svg=name):
                root = ET.fromstring(self.read(name))
                tags = {el.tag.rsplit("}", 1)[-1] for el in root.iter()}
                self.assertFalse(tags & {"text", "image"})
                self.assertNotIn("font-family", self.read(name))
                for el in root.iter():
                    for attr in el.attrib:
                        self.assertFalse(attr.rsplit("}", 1)[-1] == "href", attr)

    def test_colours_are_the_palette_of_each_variant(self):
        for name, allowed in LOGO_COLOURS.items():
            with self.subTest(svg=name):
                used = set(re.findall(r"#[0-9a-fA-F]{6}\b", self.read(name)))
                self.assertLessEqual({c.lower() for c in used}, allowed)
        used = set(re.findall(r"#[0-9a-fA-F]{6}\b", self.read("issue-pilot-logo.svg")))
        self.assertEqual(used, LOGO_COLOURS["issue-pilot-logo.svg"])

    def test_quarto_config_points_at_existing_logo_files(self):
        config = (QUARTO / "_quarto.yml").read_text()
        for key in ("favicon", "logo"):
            with self.subTest(key=key):
                values = re.findall(r"(?m)^\s*%s:\s*(\S+)\s*$" % key, config)
                self.assertTrue(values, key)
                for value in values:
                    self.assertTrue((QUARTO / value).is_file(), value)

    def test_readme_images_exist(self):
        readme = (ROOT / "README.md").read_text()
        paths = re.findall(r'(?:src|srcset)="([^"]+)"', readme)
        self.assertTrue(paths)
        for path in paths:
            if not is_external(path):
                with self.subTest(path=path):
                    self.assertTrue((ROOT / path).is_file())

    def test_svgs_have_a_size_matching_their_viewbox(self):
        # Without width and height an SVG has no intrinsic size and the navbar
        # image collapses to zero height (review fix-1 of issue 51).
        for name in LOGO_COLOURS:
            with self.subTest(svg=name):
                root = ET.fromstring(self.read(name))
                _, _, vw, vh = (float(v) for v in root.get("viewBox").split())
                width, height = float(root.get("width")), float(root.get("height"))
                self.assertGreater(width, 0)
                self.assertGreater(height, 0)
                self.assertAlmostEqual(width / height, vw / vh, places=3)

    def test_navbar_logo_has_an_explicit_height(self):
        scss = (QUARTO / "style.scss").read_text()
        rules = re.findall(r"([^{}]*\.navbar-(?:brand img|logo)[^{}]*)\{([^}]*)\}", scss)
        self.assertTrue(any(re.search(r"(?<!-)height:\s*\d", body) for _, body in rules))

    def test_old_blue_accent_is_gone(self):
        self.assertNotIn("#1d4ed8", (QUARTO / "style.scss").read_text().lower())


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
