"""Export Prism Launcher instances to packwiz packs.

  python sync.py                      re-export every pack in packs.json
  python sync.py --zips <base-url>    also build the Prism import zips in dist/

The Prism instances are only read, never changed.
"""
import json, os, re, shutil, subprocess, sys, tomllib, urllib.parse, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INSTANCES = Path(os.environ["APPDATA"]) / "PrismLauncher" / "instances"
PACKWIZ = shutil.which("packwiz") or str(Path.home() / "go" / "bin" / "packwiz.exe")
LOADERS = {
    "net.neoforged": "neoforge",
    "net.minecraftforge": "forge",
    "net.fabricmc.fabric-loader": "fabric",
    "org.quiltmc.quilt-loader": "quilt",
}


def q(value):
    return json.dumps(value, ensure_ascii=False)  # JSON strings are valid TOML strings


def modrinth_projects(ids):
    found, ids = {}, sorted(ids)
    for i in range(0, len(ids), 50):
        query = urllib.parse.quote(json.dumps(ids[i:i + 50]))
        req = urllib.request.Request(
            f"https://api.modrinth.com/v2/projects?ids={query}",
            headers={"User-Agent": "packwiz-export-script"})
        with urllib.request.urlopen(req, timeout=60) as r:
            found.update({p["id"]: p for p in json.load(r)})
    return found


def jar_info(jar):
    """Return (mod ids, ids the mod requires on a dedicated server)."""
    ids, needs = set(), set()
    try:
        with zipfile.ZipFile(jar) as z:
            names = set(z.namelist())
            for name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                if name in names:
                    data = tomllib.loads(z.read(name).decode("utf-8-sig"))
                    ids |= {m["modId"] for m in data.get("mods", [])}
                    deps = data.get("dependencies", {})
                    for group in deps.values() if isinstance(deps, dict) else []:
                        for d in group:
                            required = d.get("type", "required").lower() == "required" and d.get("mandatory", True)
                            if required and d.get("side", "BOTH").upper() != "CLIENT":
                                needs.add(d["modId"])
                    break
            if "fabric.mod.json" in names:
                data = json.loads(z.read("fabric.mod.json").decode("utf-8-sig"), strict=False)
                ids.add(data["id"])
                needs |= set(data.get("depends", {}))
    except (zipfile.BadZipFile, tomllib.TOMLDecodeError, ValueError, KeyError) as e:
        print(f"  warning: could not read metadata of {jar.name}: {e}")
    return ids, needs


def meta_toml(m, side, option):
    out = [f"name = {q(m['name'])}", f"filename = {q(m['filename'])}", f"side = {q(side)}", "", "[download]"]
    d = m["download"]
    if d.get("url"):
        out.append(f"url = {q(d['url'])}")
    out += [f"hash-format = {q(d['hash-format'])}", f"hash = {q(d['hash'])}"]
    if d.get("mode", "url") != "url":
        out.append(f"mode = {q(d['mode'])}")
    if option:
        out += ["", "[option]", "optional = true", "default = false", f"description = {q(option)}"]
    for provider, values in m.get("update", {}).items():
        out += ["", f"[update.{provider}]"]
        out += [f"{k} = {v if isinstance(v, int) else q(v)}" for k, v in values.items()]
    return "\n".join(out) + "\n"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def export(slug, cfg):
    inst = INSTANCES / cfg["instance"]
    mc = next(p for p in (inst / "minecraft", inst / ".minecraft") if p.is_dir())
    pack = ROOT / slug
    pack.mkdir(exist_ok=True)
    print(f"{slug}  <-  {inst.name}")

    # Collect metadata for everything Prism installed from Modrinth/CurseForge.
    entries, excluded = [], set()
    for folder in ("mods", "resourcepacks", "shaderpacks"):
        index = mc / folder / ".index"
        for f in sorted((index if index.is_dir() else mc / folder).glob("*.pw.toml")):
            m = tomllib.loads(f.read_text(encoding="utf-8-sig"))
            if f.name.removesuffix(".pw.toml") in cfg.get("exclude", []):
                excluded.add(m["filename"])
                continue
            if (mc / folder / m["filename"]).exists():  # skips removed and .disabled files
                entries.append({"folder": folder, "file": f.name, "meta": m})
    known = {e["meta"]["filename"] for e in entries if e["folder"] == "mods"} | excluded
    loose = [j for j in sorted((mc / "mods").glob("*.jar")) if j.name not in known]
    allowed = set(cfg.get("custom_jars", []))
    for j in loose:
        if j.name not in allowed:
            print(f"  NOT INCLUDED: {j.name} is not from Modrinth/CurseForge; add it to custom_jars to publish it")
    custom = [j for j in loose if j.name in allowed]
    for name in allowed - {j.name for j in custom}:
        print(f"  warning: custom jar {name} is listed but not in the instance")

    # Sides. Only client-only mods are held back (from the server); nothing is ever
    # marked server-only, because content mods mislabelled that way break clients.
    projects = modrinth_projects({e["meta"]["update"]["modrinth"]["mod-id"]
                                  for e in entries if "modrinth" in e["meta"].get("update", {})})
    for e in entries:
        m, slug_ = e["meta"], e["file"].removesuffix(".pw.toml")
        project = projects.get(m.get("update", {}).get("modrinth", {}).get("mod-id"))
        if e["folder"] != "mods" or slug_ in cfg.get("client_only", []):
            e["side"] = "client"
        elif project:
            e["side"] = "client" if project["server_side"] == "unsupported" else "both"
        else:
            e["side"] = "client" if m.get("side") == "client" else "both"
        if e["folder"] == "mods":
            e["ids"], e["needs"] = jar_info(mc / "mods" / m["filename"])
    mods = [e for e in entries if e["folder"] == "mods"]
    custom_needs = set().union(*[jar_info(j)[1] for j in custom])
    changed = True
    while changed:  # a client-only mod that a server mod requires must be on the server too
        changed = False
        needed = custom_needs.union(*[e["needs"] for e in mods if e["side"] == "both"])
        for e in mods:
            if e["side"] == "client" and e["ids"] & needed:
                e["side"], changed = "both", True
                print(f"  {e['meta']['name']}: also needed on the server by another mod")

    # Rebuild the generated folders.
    for folder in ("mods", "resourcepacks", "shaderpacks", "config"):
        shutil.rmtree(pack / folder, ignore_errors=True)
    for e in entries:
        option = cfg.get("optional", {}).get(e["file"].removesuffix(".pw.toml"))
        write(pack / e["folder"] / e["file"], meta_toml(e["meta"], e["side"], option))
    for j in custom:
        shutil.copy2(j, pack / "mods" / j.name)
    configs = sorted({f for pattern in cfg.get("configs", []) for f in (mc / "config").glob(pattern)})
    for f in configs:
        target = pack / "config" / f.relative_to(mc / "config")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)

    # pack.toml, then let packwiz index and hash everything.
    components = {c["uid"]: c["version"] for c in json.loads((inst / "mmc-pack.json").read_text("utf-8"))["components"]}
    versions = {"minecraft": components["net.minecraft"]}
    versions |= {LOADERS[u]: v for u, v in components.items() if u in LOADERS}
    write(pack / "pack.toml", "\n".join([
        f"name = {q(cfg['name'])}", f"author = {q(cfg['author'])}", f"version = {q(cfg['version'])}",
        'pack-format = "packwiz:1.1.0"', "", "[index]", 'file = "index.toml"', 'hash-format = "sha256"', 'hash = ""',
        "", "[versions]"] + [f"{k} = {q(v)}" for k, v in versions.items()]) + "\n")
    index = pack / "index.toml"
    if not index.exists():
        write(index, 'hash-format = "sha256"\n')
    subprocess.run([PACKWIZ, "refresh"], cwd=pack, check=True, stdout=subprocess.DEVNULL)
    # Configs are starting values: preserve = true keeps edits made by a player or the server.
    text = re.sub(r'(?m)^preserve = true\n', "", index.read_text("utf-8"))
    text = re.sub(r'(?m)^(file = "config/.*")$', r"\1\npreserve = true", text)
    write(index, text)
    subprocess.run([PACKWIZ, "refresh"], cwd=pack, check=True, stdout=subprocess.DEVNULL)

    both = sum(e["side"] == "both" for e in mods)
    print(f"  {len(mods)} mods ({both} server+client, {len(mods) - both} client only), "
          f"{len(custom)} custom jars, {len(entries) - len(mods)} resource/shader packs, {len(configs)} configs")


def prism_zip(slug, cfg, base):
    components = json.loads((INSTANCES / cfg["instance"] / "mmc-pack.json").read_text("utf-8"))
    url = f"{base.rstrip('/')}/{slug}/pack.toml"
    instance_cfg = "\n".join([
        "[General]", "ConfigVersion=1.2", "InstanceType=OneSix", f"name={cfg['name']}", "OverrideCommands=true",
        f'PreLaunchCommand="\\"$INST_JAVA\\" -jar packwiz-installer-bootstrap.jar {url}"']) + "\n"
    out = ROOT / "dist" / f"{slug}-prism.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("instance.cfg", instance_cfg)
        z.writestr("mmc-pack.json", json.dumps(components, indent=4))
        z.write(ROOT / "tools" / "packwiz-installer-bootstrap.jar", "minecraft/packwiz-installer-bootstrap.jar")
    print(f"built {out.relative_to(ROOT)}  ->  {url}")


if __name__ == "__main__":
    packs = json.loads((ROOT / "packs.json").read_text("utf-8"))
    for slug, cfg in packs.items():
        export(slug, cfg)
    if "--zips" in sys.argv:
        for slug, cfg in packs.items():
            prism_zip(slug, cfg, sys.argv[sys.argv.index("--zips") + 1])
