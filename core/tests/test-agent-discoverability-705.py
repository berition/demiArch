#!/usr/bin/env python3
"""Agent discoverability: os-release URLs, installed guide, CLI output and repository docs."""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CORE = os.path.join(ROOT, "core")
URL = "https://github.com/berition/demiArch"
EXPECTED = {
    "HOME_URL": URL,
    "DOCUMENTATION_URL": URL + "/tree/main/docs",
    "BUG_REPORT_URL": URL + "/issues",
    "ID": "arch",
}
passed = 0
failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + str(detail) if detail else ""))


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def urls_ok(path):
    lines = read(path).splitlines()
    return all(
        [line for line in lines if line.startswith(key + "=")]
        == [key + "=" + value if key == "ID" else key + '="' + value + '"']
        for key, value in EXPECTED.items()
    )


def main(work):
    dest = os.path.join(work, "dest")
    home = os.path.join(work, "home")
    os.makedirs(home)
    os.makedirs(os.path.join(dest, "usr", "lib"))
    os.makedirs(os.path.join(dest, "etc"))
    env = os.environ.copy()
    for name in ("DEMIARCH_DRY_RUN", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        env.pop(name, None)
    env.update({"HOME": home, "DEMIARCH_ROOT": CORE, "DEMIARCH_DESTDIR": dest, "NO_COLOR": "1"})

    def lib(command, **extra):
        script = (
            'set -euo pipefail\n'
            'source "$DEMIARCH_ROOT/lib/common.sh"\n'
            'source "$DEMIARCH_ROOT/lib/packages.sh"\n'
            'source "$DEMIARCH_ROOT/lib/desktop.sh"\n'
            'as_root() { "$@"; }\n' + command + "\n"
        )
        e = dict(env, **extra)
        result = subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True)
        if result.returncode:
            print(result.stdout + result.stderr)
        return result.returncode == 0

    base = os.path.join(dest, "usr", "lib", "os-release")
    release = os.path.join(dest, "etc", "os-release")
    with open(base, "w", encoding="utf-8") as fh:
        fh.write('NAME="Arch Linux"\nID=arch\n')
    os.symlink(os.path.join("..", "usr", "lib", "os-release"), release)
    ok = lib("desktop_os_release")
    check("os-release gets all three URLs and keeps ID=arch", ok and urls_ok(release),
          read(release) if os.path.exists(release) else "")
    check("the base Arch os-release is unchanged", "HOME_URL" not in read(base))

    with open(base, "w", encoding="utf-8") as fh:
        fh.write('NAME="Arch Linux"\nID=arch\nHOME_URL="https://archlinux.org/"\n'
                 'DOCUMENTATION_URL="https://wiki.archlinux.org/"\n'
                 'BUG_REPORT_URL="https://gitlab.archlinux.org/"\n')
    ok = lib("desktop_os_release")
    first = read(release)
    check("existing Arch URLs are replaced without duplicates", ok and urls_ok(release), first)
    check("the os-release marker stays on one line",
          first.startswith("# Written by demiArch") and "URLs differ." in first.splitlines()[0], first)
    ok = lib("desktop_os_release")
    check("running the os-release writer again changes nothing", ok and read(release) == first)

    mine = 'NAME="mine"\nHOME_URL="https://example.org/"\n'
    with open(release, "w", encoding="utf-8") as fh:
        fh.write(mine)
    ok = lib("desktop_os_release")
    check("a user-owned os-release is left alone", ok and read(release) == mine)
    check("the ISO overlay has the same URLs",
          urls_ok(os.path.join(ROOT, "iso", "overlay", "airootfs", "etc", "os-release")))

    guide = os.path.join(dest, "usr", "share", "doc", "demiarch", "AGENTS.md")
    source = os.path.join(ROOT, "docs", "AGENTS.md")
    ok = lib("desktop_agent_guide", DEMIARCH_DRY_RUN="1")
    check("dry run does not install the agent guide", ok and not os.path.exists(guide))
    ok = lib("desktop_agent_guide")
    installed = os.path.isfile(guide)
    check("the agent guide is installed from a checkout",
          ok and installed and read(guide) == read(source))
    check("the installed agent guide mentions demiarch mcp",
          installed and "demiarch mcp" in read(guide))

    toolbox = os.path.join(work, "toolbox")
    os.makedirs(os.path.join(toolbox, "docs"))
    shutil.copy(source, os.path.join(toolbox, "docs", "AGENTS.md"))
    if os.path.exists(guide):
        os.unlink(guide)
    ok = lib('DEMIARCH_ROOT="$TEST_TOOLBOX" desktop_agent_guide', TEST_TOOLBOX=toolbox)
    check("the agent guide is installed from the installed toolbox",
          ok and os.path.isfile(guide) and read(guide) == read(source))
    desktop = read(os.path.join(CORE, "lib", "desktop.sh"))
    setup = desktop.split("desktop_install_hyprland() {", 1)[1].split("\n}", 1)[0]
    check("desktop install and converge run the guide installer", "desktop_agent_guide" in setup)

    version = read(os.path.join(CORE, "VERSION")).strip()
    for arg in ("about", "--help", "help"):
        result = subprocess.run(["bash", os.path.join(CORE, "bin", "demiarch"), arg],
                                env=env, capture_output=True, text=True)
        out = result.stdout
        check("demiarch " + arg + " prints version, docs, guide and MCP",
              result.returncode == 0 and all(item in out for item in (
                  version, URL + "/tree/main/docs", "/usr/share/doc/demiarch/AGENTS.md",
                  "demiarch mcp")), out + result.stderr)
    result = subprocess.run(["bash", os.path.join(CORE, "bin", "demiarch"), "about", "extra"],
                            env=env, capture_output=True, text=True)
    check("demiarch about rejects extra arguments", result.returncode == 2)

    agents = read(os.path.join(ROOT, "AGENTS.md"))
    llms = read(os.path.join(ROOT, "llms.txt"))
    check("repository AGENTS.md and llms.txt exist",
          "demiarch mcp" in agents and llms.startswith("# demiArch\n") and "AGENTS.md" in llms)
    phrases = (
        "search existing issues",
        "one bug per issue",
        "demiarch version, the hyprland version",
        "numbered list",
        "code blocks",
        "attach logs as files",
        "hostnames, usernames, ip or mac addresses, emails or secrets",
    )
    for name in ("CONTRIBUTING.md", "AGENTS.md"):
        text = " ".join(read(os.path.join(ROOT, name)).lower().split())
        check(name + " has the bug-reporting rules", all(p in text for p in phrases),
              [p for p in phrases if p not in text])

    template = read(os.path.join(ROOT, ".github", "ISSUE_TEMPLATE", "bug_report.yml"))
    fields = ("demiarch-version", "hyprland-version", "mode", "steps", "logs")
    try:
        import yaml
    except ImportError:
        valid = all(("id: " + field) in template for field in fields)
    else:
        data = yaml.safe_load(template)
        items = {item["id"]: item for item in data["body"] if "id" in item}
        valid = bool(data.get("name") and data.get("description"))
        valid = valid and all(field in items for field in fields)
        if valid:
            valid = all(items[f]["validations"]["required"] is True for f in fields[:-1])
            valid = valid and items["mode"]["attributes"]["options"] == ["Floating", "Tiling"]
            valid = valid and "secrets" in items["logs"]["attributes"]["description"]
    check("the bug report template has the required fields", valid)

    texts = {
        "AGENTS.md": agents,
        "docs/AGENTS.md": read(source),
        "llms.txt": llms,
    }
    for arg in ("about", "--help"):
        result = subprocess.run(["bash", os.path.join(CORE, "bin", "demiarch"), arg],
                                env=env, capture_output=True, text=True)
        texts["demiarch " + arg] = result.stdout if result.returncode == 0 else ""
    required = (
        "--allow-writes", "get_system_info", "draft_bug_report", "run_diagnostics", "read_logs",
        "${XDG_STATE_HOME:-~/.local/state}/demiarch/bug-reports/drafts",
        "mcp_redact", "desktop_mode",
    )
    for name, text in texts.items():
        flat = " ".join(text.split())
        missing = [item for item in required if item not in flat]
        check(name + " describes the current MCP tools, drafts, redaction and desktop mode",
              not missing and "read-only" in flat
              and "nothing is submitted automatically" in flat.lower(),
              missing or flat[-1500:])

    for name in ("AGENTS.md", "docs/AGENTS.md", "llms.txt", "CONTRIBUTING.md",
                 "core/bin/demiarch", "iso/overlay/airootfs/etc/os-release"):
        text = read(os.path.join(ROOT, name))
        links = re.findall(r"https?://(?:www\.)?github\.com/[^\s)<>\"'`]+", text)
        bad = [link for link in links
               if not (link.rstrip(".,;:") == URL
                       or link.rstrip(".,;:").startswith(URL + "/"))]
        check(name + " GitHub links point to the demiArch repository", not bad, bad)

    print(f"Passed: {passed}, Failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="demiarch-discoverability-") as folder:
        sys.exit(main(folder))
