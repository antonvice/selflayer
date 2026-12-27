"""Connect an installed Studio Desktop to Selflayer. Use --hermes to share its inference key."""

import argparse
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

STUDIO = "http://127.0.0.1:8888"
HERMES_MODEL = "darrellbest/Qwen3.5-4B-Heretic-GGUF"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def studio_request(path, value=None, token=None, method=None, timeout=15):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(
        STUDIO + path,
        data=json.dumps(value).encode() if value is not None else None,
        headers=headers,
        method=method,
    )
    with build_opener(ProxyHandler({}), NoRedirect()).open(
        req, timeout=timeout
    ) as response:
        return json.load(response)


def warm(model):
    auth = Path.home() / ".unsloth/studio/auth"
    key = (
        os.environ.get("UNSLOTH_API_KEY")
        or (auth / "whisperpunk-inference.key").read_text().strip()
    )
    rows = studio_request("/v1/models", token=key)["data"]
    local = next(
        (
            r
            for r in rows
            if r.get("id") == model and r.get("owned_by") == "unsloth-studio"
        ),
        None,
    )
    if local is None:
        raise RuntimeError("Choose an installed Studio model.")
    if not local.get("loaded"):
        token = studio_request(
            "/api/auth/desktop-login",
            {"secret": (auth / ".desktop_secret").read_text().strip()},
        )["access_token"]
        status = studio_request("/api/inference/status", token=token)
        if status.get("loaded") or status.get("active_model"):
            raise RuntimeError(
                "Studio is using a different model. Select the intended model in Studio."
            )
        result = studio_request(
            "/api/inference/load",
            {"model_path": model, "use_saved_settings": True},
            token,
            timeout=140,
        )
        if result.get("status") not in ("loaded", "already_loaded"):
            raise RuntimeError("Studio could not load the selected model.")
    return key


def write_private(path, text):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes", action="store_true")
    parser.add_argument(
        "--telegram-owner",
        action="store_true",
        help="Use this local provider for the allowlisted owner's private Hermes chat.",
    )
    parser.add_argument("--warm", metavar="MODEL")
    parser.add_argument("--credential", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--autoload-installed",
        action="store_true",
        help="Let the Studio API switch among installed models",
    )
    args = parser.parse_args()
    if args.telegram_owner and not args.hermes:
        parser.error("--telegram-owner requires --hermes")
    if args.warm:
        credential = warm(args.warm)
        if args.credential and not sys.stdout.isatty():
            print(credential)
        return
    auth = Path.home() / ".unsloth/studio/auth"
    key = auth / "whisperpunk-inference.key"
    request = studio_request
    if not key.exists():
        token = request(
            "/api/auth/desktop-login",
            {"secret": (auth / ".desktop_secret").read_text().strip()},
        )["access_token"]
        data = request(
            "/api/auth/api-keys",
            {"name": "Selflayer local inference", "access": "inference"},
            token,
        )
        write_private(key, data["key"] + "\n")
    models = request("/v1/models", None, key.read_text().strip())["data"]
    print("Studio inference credential verified.")
    if args.autoload_installed:
        token = request(
            "/api/auth/desktop-login",
            {"secret": (auth / ".desktop_secret").read_text().strip()},
        )["access_token"]
        result = request(
            "/api/settings/openai-auto-switch",
            {"enabled": True, "auto_download_model": False},
            token,
            "PUT",
        )
        if not result.get("enabled") or result.get("auto_download_model"):
            raise RuntimeError("Could not enable installed-model switching")
        print("Studio can cold-load installed models.")
    if args.hermes:
        import yaml

        config = Path.home() / ".hermes/config.yaml"
        initial = config.read_text()
        source = initial
        original = yaml.safe_load(source)
        # Edit just this mapping. Preserve comments, private values and preferences elsewhere.
        tree = yaml.compose(source)
        providers = next(v for k, v in tree.value if k.value == "providers")
        pair = next(((k, v) for k, v in providers.value if k.value == "unsloth"), None)
        model = HERMES_MODEL
        if not any(row.get("id") == model and row.get("quant") == "Q4_K_M" for row in models):
            raise RuntimeError(f"Install {model} Q4_K_M before switching Hermes.")
        helper = Path("/Applications/Selflayer.app/Contents/Resources/setup/setup_studio.py")
        settings = {
            "name": "Unsloth local",
            "api": STUDIO + "/v1",
            "key_cmd": shlex.join(
                [
                    "/usr/bin/python3",
                    str(helper if helper.is_file() else Path(__file__).resolve()),
                    "--warm",
                    model,
                    "--credential",
                ]
            ),
            "default_model": model,
        }
        if pair:
            current = original["providers"]["unsloth"].copy()
            for field in ("key_env", "api_key_env", "api_key", "url", "base_url"):
                current.pop(field, None)
            settings = {**current, **settings}
        if original["providers"].get("unsloth") != settings:
            # Block mappings end just before the next YAML key, including its indentation.
            indent = providers.start_mark.column
            start = (
                pair[0].start_mark.index - indent
                if pair
                else source.rfind("\n", 0, providers.end_mark.index) + 1
            )
            end = source.rfind("\n", 0, pair[1].end_mark.index) + 1 if pair else start
            mapping = yaml.safe_dump({"unsloth": settings}, sort_keys=False)
            update = (
                source[:start]
                + "".join(" " * indent + line for line in mapping.splitlines(True))
                + source[end:]
            )
            original["providers"]["unsloth"] = settings
            if yaml.safe_load(update) != original:
                raise RuntimeError(
                    "Could not preserve the existing Hermes configuration"
                )
            source = update
        if args.telegram_owner:
            from workflow_telegram import owner_config

            _, owner = owner_config()
            platforms = original.setdefault("platforms", {})
            telegram = platforms.setdefault("telegram", {})
            override = telegram.setdefault("channel_overrides", {}).setdefault(
                owner, {}
            )
            override.update(model=model, provider="unsloth")
            telegram["enabled"] = True
            if yaml.safe_load(source) != original:
                tree = yaml.compose(source)
                node = next((v for k, v in tree.value if k.value == "platforms"), None)
                if node is None:
                    source = (
                        source.rstrip("\n")
                        + "\n"
                        + yaml.safe_dump({"platforms": platforms}, sort_keys=False)
                    )
                else:
                    old = next(
                        ((k, v) for k, v in node.value if k.value == "telegram"), None
                    )
                    indent = node.start_mark.column
                    start = (
                        old[0].start_mark.index - indent
                        if old
                        else node.start_mark.index - indent
                    )
                    end = (
                        source.rfind("\n", 0, old[1].end_mark.index) + 1
                        if old
                        else start
                    )
                    lines = yaml.safe_dump(
                        {"telegram": telegram}, sort_keys=False
                    ).splitlines(True)
                    source = (
                        source[:start]
                        + "".join(" " * indent + line for line in lines)
                        + source[end:]
                    )
        if yaml.safe_load(source) != original:
            raise RuntimeError("Could not preserve the existing Hermes configuration")
        if source != initial:
            if config.read_text() != initial:
                raise RuntimeError(
                    "Hermes settings changed during setup. Retry with the current file."
                )
            write_private(config, source)
        print("Hermes provider unsloth uses the same local inference credential.")
        if args.telegram_owner:
            print("The private owner chat uses the local model.")


if __name__ == "__main__":
    main()
