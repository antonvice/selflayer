"""Query the installed Hermes dashboard catalog from its own Python runtime."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys


async def list_entries(kind):
    if kind == "tools":
        from hermes_cli.web_routers.tools import get_toolsets
        rows = await get_toolsets()
        fields = ("name", "label", "description", "platform_label", "enabled", "tools")
    else:
        from hermes_cli.web_routers.skills import get_skills
        rows = await get_skills()
        fields = ("name", "description", "category", "enabled", "provenance")
    return [{key: row.get(key) for key in fields} for row in rows]


async def catalog(kind, change):
    rows = await list_entries(kind)
    if not change:
        return rows
    action, name = change
    if action not in ("enable", "disable") or not any(row["name"] == name for row in rows):
        raise ValueError("Unknown catalog entry")
    enabled = action == "enable"
    if kind == "tools":
        from hermes_cli.web_models import ToolsetToggle
        from hermes_cli.web_routers.tools import toggle_toolset
        await toggle_toolset(name, ToolsetToggle(enabled=enabled))
    else:
        from hermes_cli.web_models import SkillToggle
        from hermes_cli.web_routers.skills import toggle_skill
        await toggle_skill(SkillToggle(name=name, enabled=enabled))
    return await list_entries(kind)


class CatalogError(ValueError):
    """Short, displayable errors. Credential values never enter this channel."""


def install_identifier(link):
    from urllib.parse import urlsplit
    url = urlsplit(link.strip())
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query:
        raise CatalogError("Paste a public HTTPS skill link without credentials or query parameters.")
    parts = url.path.strip("/").split("/")
    if url.hostname in ("skills.sh", "www.skills.sh") and len(parts) == 3:
        return "skills-sh/" + "/".join(parts), "skills-sh"
    if url.hostname == "github.com" and len(parts) >= 2:
        owner, repo, *tail = parts
        if not tail:
            ref, path = "HEAD", ["SKILL.md"]
        elif len(tail) >= 2 and tail[0] in ("blob", "tree"):
            kind, ref, *path = tail
            if kind == "tree":
                path.append("SKILL.md")
            elif not path or not path[-1].lower().endswith(".md"):
                raise CatalogError("Choose a skill folder or its SKILL.md file.")
        else:
            raise CatalogError("Choose a GitHub repository, skill folder, or SKILL.md file.")
        return "https://raw.githubusercontent.com/" + "/".join([owner, repo, ref, *path]), "url"
    if url.path.lower().endswith(".md"):
        return url._replace(fragment="").geturl(), "url"
    raise CatalogError("Use a GitHub skill link, a skills.sh skill page, or a direct Markdown URL.")


async def manage_entry(kind, data):
    from hashlib import sha256
    op = data["op"]
    name = data.get("name", "")
    if kind == "skills":
        from hermes_cli.web_models import SkillCreate, SkillContentUpdate
        from hermes_cli.web_routers.skills import get_skill_content, create_skill, update_skill_content
        if op == "install_skill":
            from io import StringIO
            from rich.console import Console
            from hermes_cli.skills_hub import do_install
            identifier, source = install_identifier(data["url"])
            installed = do_install(identifier, source_id=source, skip_confirm=True, console=Console(file=StringIO()))
            if installed is False:
                raise CatalogError("Hermes could not install this skill. Check the link and its skill manifest. Hermes also blocks bundles that fail its scan.")
            return {"notice": "Skill installed." if installed else "Hermes skipped installation. Check the catalog for an existing copy."}
        if op == "create_skill":
            await create_skill(SkillCreate(name=name, content=data["content"]))
            return {"notice": "Skill created."}
        if op in ("read_skill", "save_skill"):
            if not any(row["name"] == name for row in await list_entries(kind)):
                raise CatalogError("This skill is no longer in the catalog. Refresh and try again.")
            doc = await get_skill_content(name)
            content = doc["content"]
            revision = sha256(content.encode()).hexdigest()
            if op == "read_skill":
                return {"content": content, "revision": revision}
            if revision != data["revision"]:
                raise CatalogError("The skill changed on disk. Copy your edits and reopen it before saving.")
            await update_skill_content(SkillContentUpdate(name=name, content=data["content"]))
            return {"notice": "Skill saved."}
    elif kind == "tools" and op in ("tool_setup", "save_setup", "run_setup"):
        from hermes_cli.web_models import ToolsetEnvUpdate, ToolsetProviderSelect, ToolsetPostSetup
        from hermes_cli.web_routers.tools import get_toolset_config, save_toolset_env, select_toolset_provider, run_toolset_post_setup
        cfg = await get_toolset_config(name)
        if op == "tool_setup":
            providers = [{
                "name": p["name"], "active": p["is_active"], "setup": bool(p["post_setup"]),
                "capabilities": p.get("capabilities", []),
                "fields": [{"key": f["key"], "label": f["prompt"], "configured": f["is_set"]} for f in p["env_vars"]]
            } for p in cfg["providers"]]
            return {"providers": providers}
        provider = next((p for p in cfg["providers"] if p["name"] == data["provider"]), None)
        if provider is None:
            raise CatalogError("This provider is no longer available.")
        if op == "run_setup":
            if not provider["post_setup"]:
                raise CatalogError("This provider has no additional installer.")
            await run_toolset_post_setup(name, ToolsetPostSetup(key=provider["post_setup"]))
            return {"notice": "Setup started in Hermes."}
        fields = {key: value for key, value in data["fields"].items() if value.strip()}
        if fields.keys() - {f["key"] for f in provider["env_vars"]}:
            raise CatalogError("This provider’s fields have changed. Reopen setup.")
        capability = data.get("capability")
        if capability and capability not in (provider.get("capabilities") or []):
            raise CatalogError("Choose a supported capability.")
        if fields:
            await save_toolset_env(name, ToolsetEnvUpdate(env=fields))
        try:
            result = await select_toolset_provider(name, ToolsetProviderSelect(provider=provider["name"], capability=capability))
        except Exception:
            if fields:
                raise CatalogError("Credentials were saved, but Hermes could not select this provider. Reopen setup to retry.") from None
            raise
        return {"notice": "Provider selected. Sign in to Nous in Hermes to finish setup." if result.get("needs_nous_auth") else "Tool setup saved."}
    raise CatalogError("Unknown catalog operation.")


def main():
    inside = sys.argv[1] == "--runtime"
    kind, *change = sys.argv[2:] if inside else sys.argv[1:]
    if kind not in ("tools", "skills"):
        raise ValueError("Unknown catalog")
    if not inside:
        cli = Path.home() / ".local/bin/hermes"
        env = dict(os.environ, HERMES_HOME=str(Path.home() / ".hermes"))
        spec = subprocess.run([cli, "--print-runtime-command"], env=env,
                              capture_output=True, text=True, timeout=10, check=True)
        python = json.loads(spec.stdout)[0]
        os.execve(python, [python, "-IB", str(Path(__file__).resolve()), "--runtime", kind, *change], env)
    repo = Path(os.environ.get("HERMES_REPO") or Path.home() / "hermes-agent")
    sys.path.insert(0, str(repo))
    import hermes_bootstrap
    if change == ["--edit"]:
        payload = json.load(sys.stdin)
        result = asyncio.run(manage_entry(kind, payload))
    else:
        result = asyncio.run(catalog(kind, change))
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if "--edit" in sys.argv:
            # Surface Hermes skill validation feedback. Tool errors can contain provider details.
            detail = str(exc) if isinstance(exc, CatalogError) else "Hermes could not complete this request."
            if "skills" in sys.argv and isinstance(getattr(exc, "detail", None), str):
                detail = exc.detail[:450]
            print(json.dumps({"error": detail}))
        else:
            print(f"Hermes catalog unavailable ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
