#!/usr/bin/env python3
"""Check every template's seed files before DemoBuilder reads them.

    ./scripts/check-seed.py
"""

import glob
import os
import re
import sys

import yaml

TYPES = {"bedrock", "openai"}
PROTOCOLS = {"invoke-model", "mantle"}
CREDENTIALS = {"bedrock": "bedrock_sigv4", "openai": "bedrock_bearer"}
EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]


def check(path: str) -> list[str]:
    doc = yaml.safe_load(open(path, encoding="utf-8"))
    errors = []
    if doc.get("version") != 1:
        errors.append("version must be 1")
    providers = {}
    for p in doc.get("providers", []):
        name = p.get("name", "?")
        if name in providers:
            errors.append(f"provider {name} is listed twice")
        providers[name] = p
        if p.get("type") not in TYPES:
            errors.append(f"provider {name}: type must be one of {sorted(TYPES)}")
        if not str(p.get("base_url", "")).startswith("https://"):
            errors.append(f"provider {name}: base_url must be https")
        if not p.get("region"):
            errors.append(f"provider {name}: region is required")
        if p.get("credential") != CREDENTIALS.get(p.get("type")):
            errors.append(f"provider {name}: credential must be {CREDENTIALS.get(p.get('type'))}")
        if p.get("type") == "bedrock":
            protocol = p.get("protocol")
            if protocol not in PROTOCOLS:
                errors.append(f"provider {name}: protocol must be one of {sorted(PROTOCOLS)}")
            if protocol == "invoke-model" and not (p.get("model") and p.get("small_fast_model")):
                errors.append(f"provider {name}: invoke-model needs model and small_fast_model")
            if protocol == "mantle" and (p.get("model") or p.get("small_fast_model")):
                errors.append(f"provider {name}: mantle forwards the requested model; drop model fields")
    ids, defaults = set(), 0
    for m in doc.get("models", []):
        mid = m.get("id", "?")
        if mid in ids:
            errors.append(f"model {mid} is listed twice")
        ids.add(mid)
        if m.get("provider") not in providers:
            errors.append(f"model {mid}: unknown provider {m.get('provider')}")
        if not m.get("display_name"):
            errors.append(f"model {mid}: display_name is required")
        agents = m.get("agents")
        if agents is not None:
            defaults += 1 if agents.get("default") else 0
            if not isinstance(agents.get("context_limit"), int) or agents["context_limit"] <= 0:
                errors.append(f"model {mid}: agents.context_limit must be a positive integer")
            effort = agents.get("reasoning_effort")
            if effort is not None:
                d, x = effort.get("default"), effort.get("max")
                if d not in EFFORTS or x not in EFFORTS or EFFORTS.index(d) > EFFORTS.index(x):
                    errors.append(f"model {mid}: reasoning_effort needs default <= max from {EFFORTS}")
            provider_type = providers.get(m.get("provider"), {}).get("type")
            if (agents.get("web_search") or agents.get("responses_api")) and provider_type != "openai":
                errors.append(f"model {mid}: web_search and responses_api need an openai provider")
            if agents.get("default") and not m.get("required"):
                errors.append(f"model {mid}: the default model must be required")
        for key, value in (m.get("price") or {}).items():
            if key not in {"input", "output", "cache_read", "cache_write"} or not isinstance(value, (int, float)) or value < 0:
                errors.append(f"model {mid}: bad price {key}={value}")
    if defaults != 1:
        errors.append(f"exactly one agents model must be the default, found {defaults}")
    return errors


# Gitea Actions seed (seed/gitea-actions.yaml). Mirrors DemoBuilder's
# validation, so a bad file fails here rather than in a demo's seed.
GITEA_ACTIONS_KEYS = {"version", "runner_label", "coder_url", "gitea_api_url", "agent_personas", "workflows"}
PERSONAS = {"admin", "dev"}
LABEL = re.compile(r"^[a-z0-9][a-z0-9-]*$")
WORKFLOW_PATH = re.compile(r"^\.gitea/workflows/[A-Za-z0-9_.-]+\.ya?ml$")
SOURCE_PATH = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_./-]*\.ya?ml$")


def check_gitea_actions(path: str) -> list[str]:
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    errors = [f"unknown key {k}" for k in sorted(set(doc) - GITEA_ACTIONS_KEYS)]
    if doc.get("version") != 1:
        errors.append("version must be 1")
    label = doc.get("runner_label", "")
    if not isinstance(label, str) or not LABEL.match(label):
        errors.append("runner_label must be lowercase and hyphenated")
    for key in ("coder_url", "gitea_api_url"):
        if not str(doc.get(key, "")).startswith(("http://", "https://")):
            errors.append(f"{key} must be an http(s) URL")
    personas = doc.get("agent_personas") or []
    if not personas:
        errors.append("agent_personas must name at least one persona")
    for persona in personas:
        if persona not in PERSONAS:
            errors.append(f"agent_personas: unknown persona {persona!r}, expected one of {sorted(PERSONAS)}")
    seed_dir = os.path.dirname(path)
    # The host registers the runner label in its user data; a workflow that
    # targets any other label would queue forever.
    user_data = os.path.join(os.path.dirname(seed_dir), "user-data.sh.tftpl")
    if LABEL.match(str(label)) and f'"{label}:docker://' not in open(user_data, encoding="utf-8").read():
        errors.append(f"runner_label {label} is not a label the host's user-data.sh.tftpl registers")
    workflows = doc.get("workflows") or []
    if not workflows:
        errors.append("workflows must list at least one workflow")
    for w in workflows:
        target, source = str(w.get("path", "")), str(w.get("source", ""))
        if set(w) - {"path", "source"}:
            errors.append(f"workflow {target}: unknown keys {sorted(set(w) - {'path', 'source'})}")
        if not WORKFLOW_PATH.match(target):
            errors.append(f"workflow path {target!r} must be a .yaml file in .gitea/workflows/")
        if not SOURCE_PATH.match(source) or ".." in source.split("/"):
            errors.append(f"workflow {target}: source {source!r} must be a relative .yaml path inside seed/")
            continue
        source_path = os.path.join(seed_dir, source)
        if not os.path.isfile(source_path):
            errors.append(f"workflow {target}: source {source} does not exist")
            continue
        workflow = yaml.safe_load(open(source_path, encoding="utf-8")) or {}
        # PyYAML reads the bare key `on` as the boolean True.
        if "on" not in workflow and True not in workflow:
            errors.append(f"workflow {source}: has no on: trigger")
        jobs = workflow.get("jobs") or {}
        if not jobs:
            errors.append(f"workflow {source}: has no jobs")
        for name, job in jobs.items():
            if job.get("runs-on") != label:
                errors.append(f"workflow {source}: job {name} must run on {label}, not {job.get('runs-on')!r}")
    return errors


def main() -> int:
    failed = False
    checks = [(path, check) for path in sorted(glob.glob("*/seed/ai-gateway.yaml"))]
    checks += [(path, check_gitea_actions) for path in sorted(glob.glob("*/seed/gitea-actions.yaml"))]
    for path, checker in checks:
        errors = checker(path)
        for error in errors:
            print(f"{path}: {error}")
        failed |= bool(errors)
        if not errors:
            print(f"ok       {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
